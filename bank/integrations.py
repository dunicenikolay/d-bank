import csv
import io
import os
import re
from datetime import UTC, date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4
from xml.etree import ElementTree as XML

import httpx
from defusedxml.common import DefusedXmlException
from fastapi import APIRouter, Depends, Query, Request, Response
from graphql import GraphQLError, build_schema, graphql_sync
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field
from pymongo import MongoClient
from pymongo.errors import PyMongoError

from bank.common import FULL, audit, current, db, fail, lab_info, trace_id
from bank.limits import ACTION, LIMITS, check_amount, envelope, parse_operation

router = APIRouter()
User = Annotated[dict, Depends(current)]
Page = Annotated[int, Query(ge=1, le=1_000_000)]
Size = Annotated[int, Query(ge=1, le=100)]
TRANSFER_FIELDS = (
    "id",
    "trace_id",
    "sender",
    "recipient",
    "amount",
    "fee",
    "status",
    "created_at",
    "scheduled_at",
    "expires_at",
    "reason",
)
SOAP_TIMEOUT = 1.5
SOAP_ERRORS = {
    "FAULT": (502, "LIMIT_SERVICE_FAULT", "Ошибка службы лимитов"),
    "UNAVAILABLE": (503, "LIMIT_SERVICE_UNAVAILABLE", "Служба лимитов недоступна"),
    "TIMEOUT": (504, "LIMIT_SERVICE_TIMEOUT", "Служба лимитов не ответила вовремя"),
}


def _remote_limit(lab, generation, trace, amount, limit):
    base = os.getenv("SOAP_URL", "http://limits:8781").rstrip("/")
    url = base if base.endswith("/limits") else f"{base}/limits"
    operation = f"{{{LIMITS}}}CheckLimit"
    fields = {
        f"{{{LIMITS}}}{key}": value
        for key, value in {
            "trace_id": trace,
            "amount": amount,
            "limit": limit,
        }.items()
    }
    try:
        result = httpx.post(
            url,
            content=envelope(operation, fields),
            timeout=SOAP_TIMEOUT,
            headers={
                "Content-Type": "text/xml",
                "SOAPAction": f'"{ACTION}"',
                "X-Lab-Id": lab,
                "X-Lab-Generation": generation,
                "X-Trace-Id": trace,
            },
        )
        if result.status_code in (404, 503):
            return "UNAVAILABLE"
        result.raise_for_status()
        response_trace, allowed, reason = parse_operation(
            result.content,
            "CheckLimitResponse",
            ("trace_id", "allowed", "reason"),
        )
        if response_trace != trace:
            return "FAULT"
        if (allowed, reason) in (("true", "OK"), ("1", "OK")):
            return "ALLOWED"
        if (allowed, reason) in (("false", "LIMIT_DENIED"), ("0", "LIMIT_DENIED")):
            return "DENIED"
        return "FAULT"
    except httpx.TimeoutException:
        return "TIMEOUT"
    except httpx.RequestError:
        return "UNAVAILABLE"
    except (httpx.HTTPStatusError, XML.ParseError, DefusedXmlException, ValueError):
        return "FAULT"


def check_limit(lab: str, trace: str, amount: int, limit: int, *, generation=None) -> bool:
    with db() as c:
        config = lab_info(c, lab, lock=True)
        if not config or (generation is not None and config["generation"] != generation):
            fail(409, "LAB_RESET", "Учебный набор обновился")
        generation = config["generation"]
        audit(c, lab, trace, "soap.request", {"amount": amount, "limit": limit})
    if FULL:
        outcome = _remote_limit(lab, generation, trace, amount, limit)
    else:
        mode = config["soap_mode"]
        outcome = {"fault": "FAULT", "offline": "UNAVAILABLE", "delay": "TIMEOUT"}.get(mode)
        if outcome is None:
            outcome = "ALLOWED" if check_amount(mode, amount, limit) else "DENIED"
    with db() as c:
        config = lab_info(c, lab, lock=True)
        if not config or config["generation"] != generation:
            fail(409, "LAB_RESET", "Учебный набор обновился")
        audit(c, lab, trace, "soap.response", {"outcome": outcome})
    if outcome in SOAP_ERRORS:
        fail(*SOAP_ERRORS[outcome])
    return outcome == "ALLOWED"


def _transfer_snapshot(transfer):
    snapshot = {field: transfer.get(field) for field in TRANSFER_FIELDS}
    for key in ("created_at", "scheduled_at", "expires_at"):
        value = snapshot[key]
        if isinstance(value, datetime):
            snapshot[key] = value.astimezone(UTC).isoformat(timespec="microseconds")
    return snapshot


def _snapshot(transfer, owners):
    snapshot = _transfer_snapshot(transfer)
    snapshot["sender_owner"] = owners.get(snapshot["sender"])
    snapshot["recipient_owner"] = owners.get(snapshot["recipient"])
    return snapshot


INSERT_DELIVERY = """
    INSERT INTO integration_deliveries
       (id, lab_id, generation, event_id, transfer_id, snapshot, history_only,
        published, received, history_done, notifications_done)
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
"""
INSERT_PG_HISTORY = """
    INSERT INTO integration_history (lab_id, transfer_id, snapshot) VALUES (%s, %s, %s)
    ON CONFLICT (lab_id, transfer_id) DO NOTHING
"""


def _delivery_values(lab, generation, event_id, snapshot, *, history_only=False):
    return (
        uuid4().hex,
        lab,
        generation,
        event_id,
        snapshot["id"],
        Jsonb(snapshot),
        history_only,
        not FULL or history_only,
        not FULL or history_only,
        snapshot["status"] != "COMPLETED",
        history_only,
    )


def _store_delivery(c, lab, generation, event_id, snapshot):
    values = _delivery_values(lab, generation, event_id, snapshot)
    c.execute(INSERT_DELIVERY, values)
    return values[0]


def enqueue(c, lab: str, transfer: dict):
    generation = lab_info(c, lab)["generation"]
    owners = c.execute(
        "SELECT id, owner FROM accounts WHERE lab_id = %s AND id IN (%s, %s)",
        (lab, transfer["sender"], transfer["recipient"]),
    ).fetchall()
    snapshot = _snapshot(transfer, {row["id"]: row["owner"] for row in owners})
    event_id = uuid4().hex
    delivery_id = _store_delivery(c, lab, generation, event_id, snapshot)
    audit(c, lab, transfer["trace_id"], "event.queued", {"event_id": event_id, "delivery_id": delivery_id})


def seed(c, lab: str, transfers: list[dict]):
    generation = lab_info(c, lab)["generation"]
    accounts = c.execute("SELECT id, owner FROM accounts WHERE lab_id = %s", (lab,))
    owners = {account["id"]: account["owner"] for account in accounts}
    snapshots = (_snapshot(t, owners) for t in transfers if t["status"] == "COMPLETED")
    with c.cursor() as cursor:
        if FULL:
            cursor.executemany(
                INSERT_DELIVERY,
                (
                    _delivery_values(lab, generation, uuid4().hex, snapshot, history_only=True)
                    for snapshot in snapshots
                ),
            )
        else:
            cursor.executemany(
                INSERT_PG_HISTORY, ((lab, snapshot["id"], Jsonb(snapshot)) for snapshot in snapshots)
            )


def store_pg_history(c, lab, snapshot):
    c.execute(INSERT_PG_HISTORY, (lab, snapshot["id"], Jsonb(snapshot)))


def redeliver(lab: str, transfer_id: str) -> dict:
    with db() as c:
        config = lab_info(c, lab, lock=True)
        if not config:
            fail(404, "LAB_NOT_FOUND", "Учебный набор не найден")
        event = c.execute(
            """SELECT event_id, snapshot FROM integration_deliveries
               WHERE lab_id = %s AND generation = %s AND transfer_id = %s
                 AND NOT history_only
               ORDER BY id LIMIT 1""",
            (lab, config["generation"], transfer_id),
        ).fetchone()
        if not event:
            fail(404, "EVENT_NOT_FOUND", "Событие перевода не найдено")
        snapshot = event["snapshot"]
        delivery_id = _store_delivery(c, lab, config["generation"], event["event_id"], snapshot)
        result = {
            "transfer_id": transfer_id,
            "trace_id": snapshot["trace_id"],
            "event_id": event["event_id"],
            "delivery_id": delivery_id,
        }
        audit(c, lab, snapshot["trace_id"], "event.redeliver", result)
    return result


@lru_cache(maxsize=1)
def mongo_history():
    client = MongoClient(os.getenv("MONGO_URL", "mongodb://mongo:27017"), timeoutMS=2500)
    return client.dbank.history


def _lab_for_user(c, user):
    lab = lab_info(c, user["lab_id"], lock=True)
    if not lab or (user.get("generation") is not None and user["generation"] != lab["generation"]):
        fail(409, "LAB_RESET", "Учебный набор обновился")
    return lab


class HistoryFilters(BaseModel):
    q: str = ""
    status: str | None = None
    from_date: date | None = None
    to_date: date | None = None
    min_amount: int | None = Field(None, ge=0, le=2**63 - 1)
    max_amount: int | None = Field(None, ge=0, le=2**63 - 1)
    page: int = Field(1, ge=1, le=1_000_000)
    size: int = Field(20, ge=1, le=100)
    sort: Literal["newest", "oldest"] = "newest"


Filters = Annotated[HistoryFilters, Query()]


def _pg_history(c, lab, owner, filters, paginate):
    conditions = ["lab_id = %s"]
    params = [lab]
    if owner is not None:
        conditions.append("(snapshot->>'sender_owner' = %s OR snapshot->>'recipient_owner' = %s)")
        params.extend((owner, owner))
    if filters.q:
        conditions.append(
            "(strpos(lower(transfer_id), lower(%s)) > 0 OR "
            "strpos(lower(snapshot->>'recipient'), lower(%s)) > 0)"
        )
        params.extend((filters.q, filters.q))
    for value, expression, operator in (
        (filters.from_date, "left(snapshot->>'created_at', 10)", ">="),
        (filters.to_date, "left(snapshot->>'created_at', 10)", "<="),
        (filters.min_amount, "(snapshot->>'amount')::bigint", ">="),
        (filters.max_amount, "(snapshot->>'amount')::bigint", "<="),
    ):
        if value is not None:
            conditions.append(f"{expression} {operator} %s")
            params.append(value.isoformat() if isinstance(value, date) else value)
    where = " AND ".join(conditions)
    total = c.execute(f"SELECT count(*) AS total FROM integration_history WHERE {where}", params).fetchone()[
        "total"
    ]
    direction = "DESC" if filters.sort == "newest" else "ASC"
    query = f"""SELECT snapshot FROM integration_history WHERE {where}
                ORDER BY snapshot->>'created_at' {direction}, transfer_id {direction}"""
    if paginate:
        query += " LIMIT %s OFFSET %s"
        params.extend((filters.size, (filters.page - 1) * filters.size))
    return [row["snapshot"] for row in c.execute(query, params)], total


def _mongo_history(lab, generation, owner, filters, paginate):
    query = {"lab_id": lab, "generation": generation}
    if owner is not None:
        query["$or"] = [{"sender_owner": owner}, {"recipient_owner": owner}]
    if filters.q:
        match = re.compile(re.escape(filters.q), re.IGNORECASE)
        query["$and"] = [{"$or": [{"id": match}, {"recipient": match}]}]
    created = {}
    if filters.from_date:
        created["$gte"] = filters.from_date.isoformat()
    if filters.to_date:
        created["$lte"] = f"{filters.to_date.isoformat()}T23:59:59.999999+00:00"
    if created:
        query["created_at"] = created
    amounts = {}
    if filters.min_amount is not None:
        amounts["$gte"] = filters.min_amount
    if filters.max_amount is not None:
        amounts["$lte"] = filters.max_amount
    if amounts:
        query["amount"] = amounts
    collection = mongo_history()
    direction = -1 if filters.sort == "newest" else 1
    try:
        total = collection.count_documents(query)
        cursor = collection.find(query).sort([("created_at", direction), ("id", direction)])
        if paginate:
            cursor = cursor.skip((filters.page - 1) * filters.size).limit(filters.size)
        return list(cursor), total
    except PyMongoError:
        fail(503, "HISTORY_UNAVAILABLE", "Хранилище истории недоступно")


def _history(user, filters, *, paginate=True):
    if filters.from_date and filters.to_date and filters.from_date > filters.to_date:
        fail(422, "INVALID_DATE_RANGE", "Начало периода позже окончания")
    if (
        filters.min_amount is not None
        and filters.max_amount is not None
        and filters.min_amount > filters.max_amount
    ):
        fail(422, "INVALID_AMOUNT_RANGE", "Минимум больше максимума")
    if filters.status and filters.status != "COMPLETED":
        return {"items": [], "total": 0}
    owner = user["login"] if user["role"] == "client" else None
    lab = user["lab_id"]
    with db() as c:
        config = _lab_for_user(c, user)
        if FULL:
            snapshots, total = _mongo_history(lab, config["generation"], owner, filters, paginate)
        else:
            snapshots, total = _pg_history(c, lab, owner, filters, paginate)
    return {
        "items": [{field: row.get(field) for field in TRANSFER_FIELDS} for row in snapshots],
        "total": total,
    }


@router.get("/history")
def history(user: User, filters: Filters):
    return _history(user, filters)


@router.get("/history.csv", response_class=Response, responses={200: {"content": {"text/csv": {}}}})
def history_csv(user: User, filters: Filters):
    data = _history(user, filters, paginate=False)
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=TRANSFER_FIELDS)
    writer.writeheader()
    writer.writerows(data["items"])
    return Response(
        buffer.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="history.csv"'},
    )


def notification_feed(lab, *, owner=None, channel=None, page=1, size=50, generation=None):
    conditions = ["lab_id = %s"]
    params = [lab]
    if owner is not None:
        conditions.append("owner = %s")
        params.append(owner)
    if channel is not None:
        conditions.append("channel = %s")
        params.append(channel)
    where = " AND ".join(conditions)
    columns = "id, transfer_id, channel, message, created_at"
    if owner is None:
        columns += ", owner"
    with db() as c:
        if generation is not None:
            _lab_for_user(c, {"lab_id": lab, "generation": generation})
        total = c.execute(
            f"SELECT count(*) AS total FROM integration_notifications WHERE {where}", params
        ).fetchone()["total"]
        items = c.execute(
            f"""SELECT {columns} FROM integration_notifications WHERE {where}
                ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s""",
            (*params, size, (page - 1) * size),
        ).fetchall()
    return {"items": items, "total": total}


@router.get("/notifications")
def notifications(
    user: User, channel: Literal["email", "sms"] | None = None, page: Page = 1, size: Size = 50
):
    owner = user["login"] if user["role"] == "client" else None
    return notification_feed(
        user["lab_id"], owner=owner, channel=channel, page=page, size=size, generation=user.get("generation")
    )


class GraphRequest(BaseModel):
    query: Annotated[str, Field(max_length=16_384)]
    variables: dict | None = None
    operationName: str | None = None


def _resolve_transfer(root, info, id):
    user = info.context["user"]
    with db() as c:
        config = _lab_for_user(c, user)
        transfer = c.execute(
            """SELECT t.*, src.owner AS sender_owner, dst.owner AS recipient_owner
               FROM transfers AS t
               JOIN accounts AS src ON src.lab_id = t.lab_id AND src.id = t.sender
               JOIN accounts AS dst ON dst.lab_id = t.lab_id AND dst.id = t.recipient
               WHERE t.lab_id = %s AND t.id = %s""",
            (user["lab_id"], id),
        ).fetchone()
    if transfer is None:
        return None
    if user["role"] == "client" and not (
        transfer["sender_owner"] == user["login"]
        or (transfer["recipient_owner"] == user["login"] and transfer["status"] == "COMPLETED")
    ):
        return None
    snapshot = _transfer_snapshot(transfer)
    if (
        config["version"] == "events"
        and transfer["status"] == "COMPLETED"
        and transfer["sender_owner"] != transfer["recipient_owner"]
        and snapshot["amount"] % 100
    ):
        snapshot["amount"] += 1
    return snapshot


def _resolve_history(root, info, page=1, size=20):
    if (
        not isinstance(page, int)
        or not isinstance(size, int)
        or not (1 <= page <= 1_000_000 and 1 <= size <= 100)
    ):
        raise GraphQLError("Неверные параметры страницы", extensions={"code": "INVALID_PAGINATION"})
    return _history(info.context["user"], HistoryFilters(page=page, size=size))


def _resolve_accounts(root, info):
    user = info.context["user"]
    lab = user["lab_id"]
    with db() as c:
        _lab_for_user(c, user)
        return c.execute(
            """SELECT id, owner, title, balance, reserved, balance - reserved AS available,
                      status, 'RUB' AS currency
               FROM accounts WHERE lab_id = %s AND (%s OR owner = %s) ORDER BY id""",
            (lab, user["role"] != "client", user["login"]),
        ).fetchall()


def _resolve_partner(transfer, info, simulateFailure=False):
    if simulateFailure:
        raise GraphQLError("Служба лимитов недоступна", extensions={"code": "PARTNER_UNAVAILABLE"})
    return "DENIED" if transfer["reason"] in ("LIMIT_REJECTED", "SINGLE_LIMIT") else "ALLOWED"


_schema = build_schema(Path(__file__).with_name("history.graphql").read_text())
_schema.type_map["Long"].serialize = int
_schema.query_type.fields["transfer"].resolve = _resolve_transfer
_schema.query_type.fields["history"].resolve = _resolve_history
_schema.query_type.fields["accounts"].resolve = _resolve_accounts
_schema.type_map["Transfer"].fields["partnerStatus"].resolve = _resolve_partner


@router.post("/graphql")
def graphql(request: Request, body: GraphRequest, user: User):
    result = graphql_sync(
        _schema,
        body.query,
        variable_values=body.variables,
        operation_name=body.operationName,
        context_value={"user": user, "trace_id": trace_id(request)},
    )
    return result.formatted

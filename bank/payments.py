from datetime import UTC, datetime, time, timedelta
from secrets import randbelow
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints, field_validator
from redis.exceptions import RedisError

from . import integrations
from .common import (
    FULL,
    audit,
    cache,
    changed,
    current,
    db,
    fail,
    lab_info,
    now,
    trace_id,
)

router = APIRouter()

MAX_BALANCE = 2**63 - 1
CONFIRMATION_WINDOW = timedelta(minutes=5)
STATUSES = Literal[
    "PENDING_CONFIRMATION", "RESERVED", "COMPLETED", "CANCELLED", "FAILED", "EXPIRED", "REJECTED"
]
OPEN = ("PENDING_CONFIRMATION", "RESERVED")
SETTLED_OR_RESERVED = (*OPEN, "COMPLETED")
PUBLIC_FIELDS = (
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
Identifier = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128, pattern=r"^[^\x00]+$")
]
IdempotencyKey = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200, pattern=r"^[^\x00]+$")
]


class TransferInput(BaseModel):
    sender: Identifier = Field(examples=["A"])
    recipient: Identifier = Field(examples=["B", "+79000000002"])
    amount: Annotated[int, Field(strict=True, gt=0, le=999_999_999_999_999, examples=[12345])]
    scheduled_at: AwareDatetime | None = None

    @field_validator("scheduled_at", mode="before")
    @classmethod
    def timestamp_input(cls, value):
        if value is not None and not isinstance(value, (str, datetime)):
            raise ValueError("Укажите дату ISO 8601 с часовым поясом")
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        return value

    @field_validator("scheduled_at")
    @classmethod
    def utc_timestamp(cls, value):
        try:
            return value.astimezone(UTC) if value is not None else None
        except OverflowError as error:
            raise ValueError("Дата выходит за поддерживаемый диапазон") from error


class ConfirmInput(BaseModel):
    code: Annotated[str, StringConstraints(pattern=r"^[0-9]{6}$")] = Field(examples=["123456"])


class QuoteOutput(BaseModel):
    recipient: str
    name: str
    amount: int
    fee: int
    total: int


class TransferOutput(BaseModel):
    id: str
    trace_id: str
    sender: str
    recipient: str
    amount: int
    fee: int
    status: STATUSES
    created_at: datetime
    scheduled_at: datetime | None
    expires_at: datetime
    reason: str | None


class TransferPage(BaseModel):
    items: list[TransferOutput]
    total: int


class CodeOutput(BaseModel):
    code: str


def _public(row):
    return {key: row[key] for key in PUBLIC_FIELDS}


def _locked_lab(c, user):
    lab_id = user["lab_id"]
    lab = lab_info(c, lab_id, lock=True)
    if lab["generation"] != user["generation"]:
        fail(409, "LAB_RESET", "Учебная сессия была сброшена")
    customer = c.execute(
        """SELECT login, role, blocked, auth_epoch, single_limit, daily_limit
           FROM users WHERE lab_id = %s AND login = %s""",
        (lab_id, user["login"]),
    ).fetchone()
    if not customer or customer["blocked"] or customer["auth_epoch"] != user["auth_epoch"]:
        fail(401, "SESSION_CHANGED", "Авторизуйтесь заново")
    return lab, customer


def _client(customer):
    if customer["role"] != "client":
        fail(403, "TRANSFER_FORBIDDEN", "Переводы может выполнять только клиент")
    return customer


def _account(c, lab, account_id):
    return c.execute("SELECT * FROM accounts WHERE lab_id = %s AND id = %s", (lab, account_id)).fetchone()


def _quote(c, lab, customer, version, data):
    payer = _account(c, lab, data.sender)
    if payer is None or payer["owner"] != customer["login"]:
        fail(404, "SENDER_NOT_FOUND", "Счёт отправителя не найден")
    if payer["status"] != "ACTIVE":
        fail(409, "SENDER_UNAVAILABLE", "Счёт отправителя недоступен")
    if data.recipient.startswith("+"):
        destination = c.execute(
            """SELECT a.*, u.name FROM accounts a JOIN users u
                 ON u.lab_id = a.lab_id AND u.login = a.owner
               WHERE a.lab_id = %s AND u.phone = %s AND a.status = 'ACTIVE' AND a.id <> %s
               ORDER BY a.id LIMIT 1""",
            (lab, data.recipient, data.sender),
        ).fetchone()
    else:
        destination = c.execute(
            """SELECT a.*, u.name FROM accounts a JOIN users u
                 ON u.lab_id = a.lab_id AND u.login = a.owner
               WHERE a.lab_id = %s AND a.id = %s""",
            (lab, data.recipient),
        ).fetchone()
    if destination is None:
        fail(404, "RECIPIENT_NOT_FOUND", "Счёт получателя не найден")
    if destination["status"] != "ACTIVE" or destination["id"] == payer["id"]:
        fail(409, "RECIPIENT_UNAVAILABLE", "Счёт получателя недоступен для перевода")
    fee = 0
    if destination["owner"] != payer["owner"] and not (version in ("rc1", "rc5") and data.amount == 10_000):
        rounding = 0 if version == "manual" else 99
        fee = max(100, (data.amount + rounding) // 100)
    return {
        "recipient": destination["id"],
        "name": destination["name"],
        "amount": data.amount,
        "fee": fee,
        "total": data.amount + fee,
    }, payer


def quote(user, trace, data):
    lab = user["lab_id"]
    with db() as c:
        info, customer = _locked_lab(c, user)
        return _quote(c, lab, _client(customer), info["version"], data)[0]


def _replay(c, lab, login, key, data, version):
    existing = c.execute(
        "SELECT * FROM transfers WHERE lab_id = %s AND owner = %s AND idempotency_key = %s",
        (lab, login, key),
    ).fetchone()
    if existing is not None and (
        (existing["sender"], existing["request_recipient"], existing["scheduled_at"])
        != (data.sender, data.recipient, data.scheduled_at)
        or (version != "api" and existing["amount"] != data.amount)
    ):
        fail(409, "IDEMPOTENCY_CONFLICT", "Ключ уже использован для другого запроса")
    return existing


def _otp_key(lab, generation, transfer_id):
    return f"dbank:otp:{lab}:{generation}:{transfer_id}"


def _stored_code(key):
    try:
        return cache.get(key)
    except RedisError:
        fail(503, "CODE_UNAVAILABLE", "Хранилище кодов временно недоступно")


def _reason_to_reject(c, lab, customer, amount, moment, allowed, version):
    limit = customer["single_limit"]
    if amount > limit or (version == "manual" and amount == limit):
        return "SINGLE_LIMIT"
    if not allowed:
        return "LIMIT_REJECTED"
    day = datetime.combine(moment.astimezone(UTC).date(), time.min, UTC)
    used = c.execute(
        """SELECT COALESCE(SUM(amount), 0) AS total FROM transfers
           WHERE lab_id = %s AND owner = %s AND status = ANY(%s)
             AND created_at >= %s AND created_at < %s
             AND (status <> 'PENDING_CONFIRMATION' OR expires_at > %s)""",
        (lab, customer["login"], list(SETTLED_OR_RESERVED), day, day + timedelta(days=1), moment),
    ).fetchone()["total"]
    return "DAILY_LIMIT" if used + amount > customer["daily_limit"] else None


def create(user, trace, data, key):
    lab, login = user["lab_id"], user["login"]
    with db() as c:
        info, customer = _locked_lab(c, user)
        _client(customer)
        if existing := _replay(c, lab, login, key, data, info["version"]):
            return _public(existing), True
        _quote(c, lab, customer, info["version"], data)
        if data.scheduled_at is not None and data.scheduled_at <= now(c, lab):
            fail(422, "SCHEDULE_IN_PAST", "Время перевода должно быть в будущем")

    try:
        allowed = integrations.check_limit(
            lab, trace, data.amount, customer["single_limit"], generation=info["generation"]
        )
    except HTTPException:
        with db() as c:
            info, _ = _locked_lab(c, user)
            if existing := _replay(c, lab, login, key, data, info["version"]):
                return _public(existing), True
        raise

    with db() as c:
        info, customer = _locked_lab(c, user)
        _client(customer)
        version = info["version"]
        if existing := _replay(c, lab, login, key, data, version):
            return _public(existing), True
        moment = now(c, lab)
        if data.scheduled_at is not None and data.scheduled_at <= moment:
            fail(422, "SCHEDULE_IN_PAST", "Время перевода должно быть в будущем")
        price, payer = _quote(c, lab, customer, version, data)
        reason = _reason_to_reject(c, lab, customer, data.amount, moment, allowed, version)
        status = "REJECTED" if reason else "PENDING_CONFIRMATION"
        transfer_id = uuid4().hex
        if not reason:
            available = payer["balance"] - payer["reserved"]
            if available < price["total"] or (version == "api" and available == price["total"]):
                fail(409, "INSUFFICIENT_FUNDS", "На счёте недостаточно доступных средств")
            c.execute(
                "UPDATE accounts SET reserved = reserved + %s WHERE lab_id = %s AND id = %s",
                (price["total"], lab, data.sender),
            )
            try:
                # Logical expiry lives in Postgres; Redis TTL collects codes from old lab generations.
                cache.set(
                    _otp_key(lab, info["generation"], transfer_id), f"{randbelow(1_000_000):06d}", ex=86400
                )
            except RedisError:
                fail(503, "CODE_UNAVAILABLE", "Хранилище кодов временно недоступно")
        row = c.execute(
            """INSERT INTO transfers
                 (lab_id, id, trace_id, owner, sender, recipient, amount, fee, status,
                  created_at, scheduled_at, expires_at, reason, idempotency_key, request_recipient)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               RETURNING *""",
            (
                lab,
                transfer_id,
                trace,
                login,
                data.sender,
                price["recipient"],
                data.amount,
                price["fee"],
                status,
                moment,
                data.scheduled_at,
                moment + CONFIRMATION_WINDOW,
                reason,
                key,
                data.recipient,
            ),
        ).fetchone()
        audit(
            c,
            lab,
            trace,
            "transfer.created",
            {"transfer_id": transfer_id, "status": status, "reason": reason},
        )
        if reason:
            integrations.enqueue(c, lab, _public(row))
        return _public(row), False


def _owned_transfer(c, lab, customer, transfer_id):
    row = c.execute(
        "SELECT * FROM transfers WHERE lab_id = %s AND id = %s AND owner = %s",
        (lab, transfer_id, customer["login"]),
    ).fetchone()
    if row is None:
        fail(404, "TRANSFER_NOT_FOUND", "Перевод не найден")
    return row


def _set_status(c, row, trace, status, reason=None):
    lab, transfer_id = row["lab_id"], row["id"]
    row = c.execute(
        "UPDATE transfers SET status = %s, reason = %s WHERE lab_id = %s AND id = %s RETURNING *",
        (status, reason, lab, transfer_id),
    ).fetchone()
    audit(
        c,
        lab,
        trace,
        f"transfer.{status.lower()}",
        {"transfer_id": transfer_id, "transfer_trace_id": row["trace_id"], "reason": reason},
    )
    if status not in OPEN:
        integrations.enqueue(c, lab, _public(row))
    return row


def _release(c, row, debit=0, *, release_fee=True):
    released = row["amount"] + (row["fee"] if release_fee else 0)
    c.execute(
        "UPDATE accounts SET reserved = reserved - %s, balance = balance - %s WHERE lab_id = %s AND id = %s",
        (released, debit, row["lab_id"], row["sender"]),
    )


def _finish(c, info, row, trace, moment):
    lab = row["lab_id"]
    payer = _account(c, lab, row["sender"])
    destination = _account(c, lab, row["recipient"])
    owner = c.execute(
        "SELECT blocked FROM users WHERE lab_id = %s AND login = %s", (lab, row["owner"])
    ).fetchone()
    amount, fee = row["amount"], row["fee"]
    reason = None
    if not owner or owner["blocked"]:
        reason = "CUSTOMER_BLOCKED"
    elif not payer or not destination or payer["status"] != "ACTIVE" or destination["status"] != "ACTIVE":
        reason = "ACCOUNT_UNAVAILABLE"
    elif destination["balance"] > MAX_BALANCE - amount:
        reason = "DESTINATION_BALANCE_LIMIT"
    if reason:
        _release(c, row)
        return _set_status(c, row, trace, "FAILED", reason)

    _release(c, row, debit=amount + fee)
    c.execute(
        "UPDATE accounts SET balance = balance + %s WHERE lab_id = %s AND id = %s",
        (amount, lab, row["recipient"]),
    )
    entries = [("DEBIT", row["sender"], -(amount + fee))]
    if not (info["version"] in ("rc2", "rc5") and amount == 25_000):
        entries.append(("CREDIT", row["recipient"], amount))
    if fee:
        ledger_fee = fee + 1 if info["version"] == "data" and amount % 100 == 1 else fee
        entries.append(("FEE", None, ledger_fee))
    with c.cursor() as cursor:
        cursor.executemany(
            """INSERT INTO ledger_entries (lab_id, transfer_id, entry_type, account_id, delta, trace_id, created_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            [
                (lab, row["id"], entry_type, account, delta, row["trace_id"], moment)
                for entry_type, account, delta in entries
            ],
        )
    return _set_status(c, row, trace, "COMPLETED")


def _advance(c, info, row, trace, moment):
    if row["status"] == "PENDING_CONFIRMATION" and row["expires_at"] <= moment:
        _release(c, row)
        return _set_status(c, row, trace, "EXPIRED", "CONFIRMATION_EXPIRED")
    if row["status"] == "RESERVED" and row["scheduled_at"] <= moment:
        return _finish(c, info, row, trace, moment)
    return row


def confirm(user, trace, transfer_id, code):
    lab = user["lab_id"]
    wrong_code = False
    with db() as c:
        info, customer = _locked_lab(c, user)
        row = _owned_transfer(c, lab, _client(customer), transfer_id)
        moment = now(c, lab)
        row = _advance(c, info, row, trace, moment)
        if row["status"] == "PENDING_CONFIRMATION":
            expected = _stored_code(_otp_key(lab, info["generation"], transfer_id))
            if expected is None:
                fail(503, "CODE_UNAVAILABLE", "Код подтверждения недоступен")
            wrong_code = expected != code
            if wrong_code:
                audit(c, lab, trace, "transfer.confirmation_failed", {"transfer_id": transfer_id})
            elif row["scheduled_at"] is not None and row["scheduled_at"] > moment:
                return _public(_set_status(c, row, trace, "RESERVED"))
            else:
                return _public(_finish(c, info, row, trace, moment))
    if wrong_code:
        fail(422, "INVALID_CODE", "Неверный код подтверждения")
    if row["status"] not in ("COMPLETED", "RESERVED", "FAILED"):
        fail(409, "TRANSFER_NOT_CONFIRMABLE", "Подтверждение перевода недоступно")
    return _public(row)


def cancel(user, trace, transfer_id):
    lab = user["lab_id"]
    with db() as c:
        info, customer = _locked_lab(c, user)
        row = _owned_transfer(c, lab, _client(customer), transfer_id)
        row = _advance(c, info, row, trace, now(c, lab))
        if row["status"] in OPEN:
            release_fee = (
                info["version"] not in ("manual", "retest") or row["status"] != "PENDING_CONFIRMATION"
            )
            _release(c, row, release_fee=release_fee)
            return _public(_set_status(c, row, trace, "CANCELLED"))
    if row["status"] != "CANCELLED":
        fail(409, "TRANSFER_NOT_CANCELLABLE", "Отмена перевода недоступна")
    return _public(row)


def demo_code(user, trace, transfer_id):
    lab = user["lab_id"]
    with db() as c:
        info, customer = _locked_lab(c, user)
        row = _owned_transfer(c, lab, _client(customer), transfer_id)
        if row["status"] != "PENDING_CONFIRMATION" or row["expires_at"] <= now(c, lab):
            fail(409, "CODE_NOT_AVAILABLE", "Код доступен только для перевода, ожидающего подтверждения")
        code = _stored_code(_otp_key(lab, info["generation"], transfer_id))
        if code is None:
            fail(503, "CODE_UNAVAILABLE", "Код подтверждения недоступен")
        return {"code": code}


def tick(lab=None):
    with db() as c:
        lab_ids = [
            row["lab_id"]
            for row in c.execute(
                "SELECT DISTINCT lab_id FROM transfers WHERE status = ANY(%s) AND (%s::text IS NULL OR lab_id = %s)",
                (list(OPEN), lab, lab),
            ).fetchall()
        ]
    for lab_id in lab_ids:
        with db() as c:
            info = c.execute("SELECT * FROM labs WHERE id = %s FOR UPDATE", (lab_id,)).fetchone()
            if info is None:
                continue
            moment = now(c, lab_id)
            due = c.execute(
                """SELECT * FROM transfers WHERE lab_id = %s AND
                     ((status = 'PENDING_CONFIRMATION' AND expires_at <= %s)
                      OR (status = 'RESERVED' AND scheduled_at <= %s))
                   ORDER BY created_at, id""",
                (lab_id, moment, moment),
            ).fetchall()
            for row in due:
                _advance(c, info, row, row["trace_id"], moment)
        if due:
            changed(lab_id)


def _visible(c, user):
    _, customer = _locked_lab(c, user)
    condition = "t.lab_id = %s"
    args = [user["lab_id"]]
    if customer["role"] == "client":
        condition += """ AND (t.owner = %s OR (t.status = 'COMPLETED' AND EXISTS (
            SELECT 1 FROM accounts a WHERE a.lab_id = t.lab_id AND a.id = t.recipient AND a.owner = %s
        )))"""
        args.extend([user["login"], user["login"]])
    return condition, args


@router.get("/transfers", response_model=TransferPage)
def list_transfers(
    user: Annotated[dict, Depends(current)],
    status: STATUSES | None = None,
    q: Annotated[str, Query(max_length=128, pattern=r"^[^\x00]*$")] = "",
    page: Annotated[int, Query(ge=1, le=10**12)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    with db() as c:
        condition, args = _visible(c, user)
        if status:
            condition += " AND t.status = %s"
            args.append(status)
        if q:
            condition += (
                " AND (strpos(lower(t.id), lower(%s)) > 0 OR strpos(lower(t.recipient), lower(%s)) > 0)"
            )
            args.extend([q, q])
        count = c.execute(f"SELECT count(*) AS total FROM transfers t WHERE {condition}", args).fetchone()
        rows = c.execute(
            f"SELECT t.* FROM transfers t WHERE {condition} ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
            [*args, size, (page - 1) * size],
        ).fetchall()
        return {"items": [_public(row) for row in rows], "total": count["total"]}


def _run(request, user, operation, *args):
    if FULL:
        from . import ledger

        return getattr(ledger, operation.__name__)(request, *args)
    return operation(user, trace_id(request), *args)


@router.post("/transfers/quote", response_model=QuoteOutput)
def quote_api(request: Request, data: TransferInput, user: Annotated[dict, Depends(current)]):
    return _run(request, user, quote, data)


@router.post(
    "/transfers",
    status_code=201,
    response_model=TransferOutput,
    responses={200: {"model": TransferOutput, "description": "Повтор запроса с тем же ключом"}},
)
def create_api(
    request: Request,
    response: Response,
    data: TransferInput,
    user: Annotated[dict, Depends(current)],
    key: Annotated[IdempotencyKey, Header(alias="Idempotency-Key")],
):
    row, replay = _run(request, user, create, data, key)
    if replay:
        response.status_code = 200
    return row


@router.get("/transfers/{transfer_id}", response_model=TransferOutput)
def get_transfer(transfer_id: Identifier, user: Annotated[dict, Depends(current)]):
    with db() as c:
        condition, args = _visible(c, user)
        row = c.execute(
            f"SELECT t.* FROM transfers t WHERE {condition} AND t.id = %s", [*args, transfer_id]
        ).fetchone()
        if row is None:
            fail(404, "TRANSFER_NOT_FOUND", "Перевод не найден")
        return _public(row)


@router.post("/transfers/{transfer_id}/confirm", response_model=TransferOutput)
def confirm_api(
    request: Request, transfer_id: Identifier, data: ConfirmInput, user: Annotated[dict, Depends(current)]
):
    return _run(request, user, confirm, transfer_id, data.code)


@router.post("/transfers/{transfer_id}/cancel", response_model=TransferOutput)
def cancel_api(request: Request, transfer_id: Identifier, user: Annotated[dict, Depends(current)]):
    return _run(request, user, cancel, transfer_id)


@router.get("/transfers/{transfer_id}/demo-code", response_model=CodeOutput)
def demo_code_api(
    request: Request, response: Response, transfer_id: Identifier, user: Annotated[dict, Depends(current)]
):
    response.headers["Cache-Control"] = "no-store"
    return _run(request, user, demo_code, transfer_id)

import os
import secrets
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import Field, StrictBool, StrictInt

from . import integrations, payments
from .common import (
    FULL,
    audit,
    cache,
    db,
    fail,
    lab_id,
    lab_info,
    now,
    password_hash,
    trace_id,
)
from .customers import Credentials, Input, Name

LAB_KEY = os.getenv("LAB_KEY", "local-qa")
FIXTURES = [
    ("alice", "Анна Смирнова", "client", "+79000000001"),
    ("bob", "Борис Волков", "client", "+79000000002"),
    ("operator", "Мария Орлова", "operator", "+79000000003"),
    ("admin", "Илья Серов", "admin", "+79000000004"),
]
DEMO_HASH = password_hash("demo1234")


def staff(x_lab_key: Annotated[str, Header()] = ""):
    if not LAB_KEY or not secrets.compare_digest(x_lab_key.encode(), LAB_KEY.encode()):
        fail(403, "LAB_KEY_REQUIRED", "Проверьте ключ панели QA.")


router = APIRouter(prefix="/lab", tags=["Панель QA"], dependencies=[Depends(staff)])
Lab = Annotated[str, Depends(lab_id)]


class Reset(Input):
    version: Literal[
        "stable",
        "web",
        "manual",
        "retest",
        "sql",
        "rest",
        "api",
        "data",
        "events",
        "ui",
        "rc1",
        "rc2",
        "rc3",
        "rc4",
        "rc5",
    ] = "stable"
    demo: StrictBool = False


class AddCustomer(Credentials):
    name: Name
    phone: str = Field(pattern=r"^\+7[0-9]{10}$")
    balance: StrictInt = Field(ge=0, le=10**12)
    account_id: str = Field(pattern=r"^[A-Z][A-Z0-9_-]{0,31}$")


class Settings(Input):
    soap_mode: Literal["allow", "deny", "delay", "offline", "fault"] | None = None
    notify_mode: Literal["normal", "retry", "down"] | None = None
    history_paused: StrictBool | None = None


class Advance(Input):
    seconds: StrictInt = Field(gt=0, le=60 * 60 * 24 * 365)


class Repeat(Input):
    transfer_id: str = Field(min_length=1, max_length=128)


class Generate(Input):
    count: StrictInt = Field(ge=1, le=5000)


def generate(c, lab, count):
    # Это архив до начального остатка на дату учебного среза.
    ref = uuid4().hex[:10]
    ts = now(c, lab) - timedelta(days=1)
    rows = c.execute(
        """WITH sample AS (
        SELECT i,(ARRAY['A','B','A','A2','B'])[(i-1)%%5+1] AS sender,
                 (ARRAY['B','A','A2','A','A'])[(i-1)%%5+1] AS recipient,
                 (ARRAY[125000,320000,500000,150000,85000,29900,174500,92300])[(i-1)%%8+1] AS amount
        FROM generate_series(1,%s) i)
        INSERT INTO transfers(lab_id,id,trace_id,owner,sender,recipient,amount,fee,status,created_at,expires_at)
        SELECT %s,'TR-'||%s||'-'||i,'seed-'||%s||'-'||i,CASE sender WHEN 'B' THEN 'bob' ELSE 'alice' END,
               sender,recipient,amount,CASE WHEN sender='B' OR recipient='B' THEN amount/100 ELSE 0 END,
               'COMPLETED',%s::timestamptz - i*interval '150 minutes',%s::timestamptz - i*interval '150 minutes' + interval '5 minutes'
        FROM sample RETURNING *""",
        (count, lab, ref, ref, ts, ts),
    ).fetchall()
    c.execute(
        """INSERT INTO ledger_entries(lab_id,transfer_id,entry_type,account_id,delta,trace_id,created_at)
          SELECT lab_id,id,p.kind,p.acct,p.delta,trace_id,created_at FROM transfers
          CROSS JOIN LATERAL (VALUES ('DEBIT',sender,-amount-fee),('CREDIT',recipient,amount),('FEE',NULL,fee)) p(kind,acct,delta)
          WHERE lab_id=%s AND trace_id LIKE %s AND p.delta<>0""",
        (lab, "seed-" + ref + "-%"),
    )
    if lab_info(c, lab)["version"] == "sql":
        # Архивные аномалии нужны только в наборе SQL. Новые переводы проводятся штатно.
        c.execute(
            """DELETE FROM ledger_entries WHERE lab_id=%s AND entry_type='CREDIT'
               AND transfer_id=ANY(%s)""",
            (lab, [f"TR-{ref}-{i}" for i in range(7, count + 1, 97)]),
        )
        c.execute(
            """UPDATE ledger_entries SET delta=delta+1 WHERE lab_id=%s AND entry_type='DEBIT'
               AND transfer_id=ANY(%s)""",
            (lab, [f"TR-{ref}-{i}" for i in range(12, count + 1, 97)]),
        )
    integrations.seed(c, lab, rows)


def prepare(c, lab, data, trace):
    c.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (lab,))
    c.execute("SELECT id FROM labs WHERE id=%s FOR UPDATE", (lab,)).fetchone()
    c.execute("DELETE FROM labs WHERE id=%s", (lab,))
    c.execute("INSERT INTO labs(id,generation,version) VALUES (%s,%s,%s)", (lab, uuid4().hex, data.version))
    for login, name, role, phone in FIXTURES:
        c.execute(
            "INSERT INTO users(lab_id,login,name,role,phone,password_hash) VALUES(%s,%s,%s,%s,%s,%s)",
            (lab, login, name, role, phone, DEMO_HASH),
        )
    for acct, owner, title, balance in [
        ("A", "alice", "Основной счёт", 15000000),
        ("A2", "alice", "Накопительный", 3800000),
        ("A3", "alice", "На путешествие", 1275000),
        ("B", "bob", "Основной счёт", 7200000),
    ]:
        c.execute(
            "INSERT INTO accounts(lab_id,id,owner,title,balance) VALUES(%s,%s,%s,%s,%s)",
            (lab, acct, owner, title, balance),
        )
    if data.demo:
        for i, (name, recipient, amount, favorite) in enumerate(
            [
                ("Борис Волков", "B", 125000, True),
                ("Мои накопления", "A2", 500000, True),
                ("На путешествие", "A3", 230000, False),
                ("По телефону", "+79000000002", 60000, False),
            ]
        ):
            c.execute(
                """INSERT INTO templates(lab_id,id,owner,name,recipient,amount,favorite)
                VALUES (%s,%s,'alice',%s,%s,%s,%s)""",
                (lab, f"TPL-{i + 1}", name, recipient, amount, favorite),
            )
        generate(c, lab, 24)
    audit(c, lab, trace, "lab.reset", data.model_dump())


def init_database():
    with db() as c:
        c.execute("SELECT pg_advisory_xact_lock(78786543)")
        for name in ("schema.sql", "payments.sql", "integration.sql"):
            c.execute(Path(__file__).with_name(name).read_text())
        if not c.execute("SELECT id FROM labs WHERE id='demo'").fetchone():
            prepare(c, "demo", Reset(demo=True), uuid4().hex)


@router.post("/reset", summary="Создать или заменить только указанный учебный набор")
def reset(data: Reset, lab: Lab, request: Request):
    with db() as c:
        prepare(c, lab, data, trace_id(request))
    return {"lab_id": lab, "version": data.version, "demo": data.demo}


@router.get("/status")
def status(lab: Lab):
    with db() as c:
        config = lab_info(c, lab)
        counts = c.execute(
            """SELECT (SELECT count(*) FROM transfers WHERE lab_id=%s) AS transfers,
                    (SELECT count(*) FROM integration_deliveries WHERE lab_id=%s AND NOT (history_done AND notifications_done)) AS pending,
                    (SELECT count(*) FROM integration_notifications WHERE lab_id=%s) AS notifications""",
            (lab, lab, lab),
        ).fetchone()
        return {**config, **counts, "mode": "full" if FULL else "lite", "now": now(c, lab)}


@router.post("/customers", status_code=201)
def add_customer(data: AddCustomer, lab: Lab, request: Request):
    with db() as c:
        lab_info(c, lab, lock=True)
        if (
            c.execute(
                "SELECT 1 FROM users WHERE lab_id=%s AND (phone=%s OR login=%s)",
                (lab, data.phone, data.login),
            ).fetchone()
            or c.execute(
                "SELECT 1 FROM accounts WHERE lab_id=%s AND id=%s", (lab, data.account_id)
            ).fetchone()
        ):
            fail(409, "ALREADY_EXISTS", "Логин, телефон или номер счёта уже занят.")
        c.execute(
            """INSERT INTO users(lab_id,login,name,role,phone,password_hash) VALUES(%s,%s,%s,'client',%s,%s)""",
            (lab, data.login, data.name, data.phone, password_hash(data.password)),
        )
        c.execute(
            "INSERT INTO accounts(lab_id,id,owner,title,balance) VALUES (%s,%s,%s,'Основной счёт',%s)",
            (lab, data.account_id, data.login, data.balance),
        )
        audit(c, lab, trace_id(request), "lab.customer", {"login": data.login, "account": data.account_id})
    return data.model_dump(exclude={"password"})


@router.patch("/settings", summary="Настроить отказы и задержки для этого набора")
def settings(data: Settings, lab: Lab, request: Request):
    with db() as c:
        lab_info(c, lab, lock=True)
        upd = data.model_dump(exclude_none=True)
        if not upd:
            fail(422, "EMPTY_SETTINGS", "Укажите хотя бы одну настройку.")
        c.execute(
            """UPDATE labs SET soap_mode=COALESCE(%s,soap_mode),notify_mode=COALESCE(%s,notify_mode),
                  history_paused=COALESCE(%s,history_paused) WHERE id=%s""",
            (data.soap_mode, data.notify_mode, data.history_paused, lab),
        )
        audit(c, lab, trace_id(request), "lab.settings", upd)
    return status(lab)


@router.post("/advance")
def advance(data: Advance, lab: Lab, request: Request):
    with db() as c:
        cfg = lab_info(c, lab, lock=True)
        if cfg["offset_seconds"] + data.seconds > 315360000:
            fail(422, "TIME_LIMIT", "Учебные часы можно перевести не более чем на десять лет от начала.")
        c.execute("UPDATE labs SET offset_seconds=offset_seconds+%s WHERE id=%s", (data.seconds, lab))
        audit(c, lab, trace_id(request), "clock.advanced", data.model_dump())
    payments.tick(lab)
    return status(lab)


@router.post("/seed", summary="Добавить архив завершённых операций до начального остатка")
def archive(data: Generate, lab: Lab, request: Request):
    with db() as c:
        lab_info(c, lab, lock=True)
        generate(c, lab, data.count)
        audit(c, lab, trace_id(request), "lab.seed", data.model_dump())
    return {"added": data.count}


@router.post("/redeliver")
def redeliver(data: Repeat, lab: Lab):
    return integrations.redeliver(lab, data.transfer_id)


@router.get("/notifications")
def messages(lab: Lab, page: int = Query(1, ge=1), size: int = Query(50, ge=1, le=100)):
    return integrations.notification_feed(lab, page=page, size=size)


@router.get("/codes", summary="Только действующие коды подтверждения")
def codes(lab: Lab):
    with db() as c:
        cfg = lab_info(c, lab)
        rows = c.execute(
            """SELECT id,owner,expires_at FROM transfers WHERE lab_id=%s
                        AND status='PENDING_CONFIRMATION' AND expires_at>%s ORDER BY created_at DESC LIMIT 100""",
            (lab, now(c, lab)),
        ).fetchall()
    items = []
    for row in rows:
        code = cache.get(payments._otp_key(lab, cfg["generation"], row["id"]))
        if code:
            items.append({**row, "code": code})
    return {"items": items, "total": len(items)}


@router.get("/traces")
@router.get("/traces/{trace_id}")
def traces(lab: Lab, trace_id: str | None = None):
    with db() as c:
        lab_info(c, lab)
        items = c.execute(
            """SELECT id,trace_id,action,detail,created_at FROM audit_events
                  WHERE lab_id=%s AND (trace_id=COALESCE(%s,trace_id) OR detail->>'transfer_trace_id'=%s)
                  ORDER BY id DESC LIMIT 200""",
            (lab, trace_id, trace_id),
        ).fetchall()
    return {"items": items, "total": len(items)}

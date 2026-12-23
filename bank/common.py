import hashlib
import json
import os
import re
import secrets
from contextlib import contextmanager
from uuid import uuid4

import psycopg
import redis
from fastapi import HTTPException, Request
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

FULL = os.getenv("DBANK_MODE", "lite") == "full"
cache = redis.Redis.from_url(
    os.getenv("REDIS_URL", "redis://localhost:6379"),
    decode_responses=True,
    socket_timeout=3,
    socket_connect_timeout=3,
)


def db():
    return psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row, connect_timeout=5)


def fail(status, code, message):
    raise HTTPException(status, detail={"code": code, "message": message})


def lab_id(request: Request):
    value = request.headers.get("x-lab-id", "demo")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", value):
        fail(400, "INVALID_LAB", "Введите от 1 до 64 латинских букв, цифр, дефисов или подчёркиваний.")
    return value


def trace_id(request: Request):
    if not hasattr(request.state, "trace_id"):
        supplied = request.headers.get("x-trace-id", "")
        request.state.trace_id = supplied if re.fullmatch(r"[A-Za-z0-9_.-]{1,96}", supplied) else uuid4().hex
    return request.state.trace_id


def lab_info(c, lab, lock=False):
    row = c.execute("SELECT * FROM labs WHERE id=%s" + (" FOR UPDATE" if lock else ""), (lab,)).fetchone()
    if not row:
        fail(404, "LAB_NOT_FOUND", "Сначала создайте набор на странице /lab.")
    return row


def now(c, lab):
    row = c.execute(
        "SELECT clock_timestamp() + offset_seconds * interval '1 second' AS t FROM labs WHERE id=%s", (lab,)
    ).fetchone()
    if not row:
        fail(404, "LAB_NOT_FOUND", "Набор не найден.")
    return row["t"]


def audit(c, lab, trace, action, detail):
    payload = Jsonb(detail, dumps=lambda x: json.dumps(x, default=str, ensure_ascii=False))
    c.execute(
        """INSERT INTO audit_events(lab_id,trace_id,action,detail,created_at)
                 VALUES (%s,%s,%s,%s,%s)""",
        (lab, trace, action, payload, now(c, lab)),
    )


def changed(lab):
    key = "change:" + lab
    with cache.pipeline() as pipe:
        pipe.incr(key).expire(key, 86400).execute()


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    dg = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 240000)
    return salt + "$" + dg.hex()


def session_key(kind, token):
    return kind + ":" + hashlib.sha256(token.encode()).hexdigest()


def read_session(token, lab, kind="access"):
    raw = cache.get(session_key(kind, token))
    if raw:
        session = json.loads(raw)
        if session["lab"] == lab:
            with db() as c:
                row = c.execute(
                    """SELECT u.*,l.generation,l.version AS lab_version,
                    EXTRACT(EPOCH FROM clock_timestamp()) + l.offset_seconds AS ts
                    FROM users u JOIN labs l ON u.lab_id=l.id
                    WHERE u.lab_id=%s AND u.login=%s""",
                    (lab, session["login"]),
                ).fetchone()
            if (
                row
                and not row["blocked"]
                and row["generation"] == session["generation"]
                and row["auth_epoch"] == session["auth_epoch"]
                and row["ts"] < session[kind + "_until"]
            ):
                return row, session
    fail(401, "UNAUTHORIZED", "Сессия истекла или относится к другому набору. Войдите снова.")


def bearer(request):
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token or len(token) > 256:
        fail(401, "UNAUTHORIZED", "Требуется токен доступа.")
    return token


def current(request: Request):
    row, _ = read_session(bearer(request), lab_id(request))
    return {k: v for k, v in row.items() if k not in ("password_hash", "ts", "failures", "locked_until")}


@contextmanager
def locked(user):
    with db() as c:
        lab = user["lab_id"]
        config = lab_info(c, lab, lock=True)
        row = c.execute(
            "SELECT auth_epoch,blocked FROM users WHERE lab_id=%s AND login=%s", (lab, user["login"])
        ).fetchone()
        if (
            config["generation"] != user["generation"]
            or not row
            or row["blocked"]
            or row["auth_epoch"] != user["auth_epoch"]
        ):
            fail(401, "SESSION_CHANGED", "Авторизуйтесь заново.")
        yield c

import json
import secrets
from datetime import timedelta
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StringConstraints,
)

from .common import (
    audit,
    bearer,
    cache,
    current,
    db,
    fail,
    lab_id,
    lab_info,
    locked,
    now,
    password_hash,
    read_session,
    session_key,
    trace_id,
)

router = APIRouter()
User = Annotated[dict, Depends(current)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=70)]
Login = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{1,39}$")]
Amount = Annotated[StrictInt, Field(gt=0, le=10**12)]
USER_FIELDS = "login, name, role, phone, channels, blocked, single_limit, daily_limit"
ACCOUNT_FIELDS = "id,owner,title,balance,reserved,balance-reserved AS available,status,'RUB' AS currency"
TEMPLATE_FIELDS = "id,name,recipient,amount,favorite,version"


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Credentials(Input):
    login: Login
    password: str = Field(min_length=1, max_length=128)


class Refresh(Input):
    refresh_token: str = Field(min_length=1, max_length=256)


class Preferences(Input):
    channels: list[Literal["sms", "email"]] = Field(max_length=2)


class Limits(Input):
    single_limit: Amount
    daily_limit: Amount


class Account(Input):
    title: Name


class Template(Input):
    name: Name
    recipient: str = Field(pattern=r"^(?:[A-Za-z0-9_-]{1,64}|\+7[0-9]{10})$")
    amount: Amount
    favorite: StrictBool = False


class EditTemplate(Template):
    version: StrictInt = Field(gt=0)


def public(user):
    return {k: user[k] for k in USER_FIELDS.split(", ")}


def require(user, *roles):
    if user["role"] not in roles:
        fail(403, "FORBIDDEN", "Для этой операции нужна другая роль.")


def issue(row, generation, ts):
    access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(40)
    data = {
        "lab": row["lab_id"],
        "login": row["login"],
        "generation": generation,
        "auth_epoch": row["auth_epoch"],
        "access_until": ts + 900,
        "refresh_until": ts + 86400,
        "a": session_key("access", access),
        "r": session_key("refresh", refresh),
    }
    with cache.pipeline() as p:
        p.set(data["a"], json.dumps(data), ex=900).set(data["r"], json.dumps(data), ex=86400).execute()
    return {"access_token": access, "refresh_token": refresh, "expires_in": 900, "user": public(row)}


@router.post("/auth/login", summary="Войти в интернет-банк")
def login(data: Credentials, request: Request):
    lab = lab_id(request)
    with db() as c:
        config = lab_info(c, lab, lock=True)
        ts = now(c, lab)
        row = c.execute("SELECT * FROM users WHERE lab_id=%s AND login=%s", (lab, data.login)).fetchone()
        if row and row["blocked"]:
            fail(403, "BLOCKED", "Профиль заблокирован.")
        if row and row["locked_until"] and ts < row["locked_until"]:
            fail(423, "LOCKED", "Вход временно заблокирован. Повторите попытку через 15 минут.")
        if row and secrets.compare_digest(
            row["password_hash"], password_hash(data.password, row["password_hash"].split("$")[0])
        ):
            c.execute(
                "UPDATE users SET failures=0,locked_until=NULL WHERE lab_id=%s AND login=%s",
                (lab, data.login),
            )
            audit(c, lab, trace_id(request), "auth.login", {"login": data.login})
            return issue(row, config["generation"], ts.timestamp())
        locked_until = None
        if row:
            count = 1 if row["locked_until"] else row["failures"] + 1
            if count >= 5:
                locked_until = ts + timedelta(minutes=15)
            c.execute(
                "UPDATE users SET failures=%s,locked_until=%s WHERE lab_id=%s AND login=%s",
                (count, locked_until, lab, data.login),
            )
        audit(c, lab, trace_id(request), "auth.failed", {"login": data.login, "locked": bool(locked_until)})
    # Не откатываем счётчик попыток при ошибке входа.
    if locked_until:
        fail(423, "LOCKED", "Пять неудачных попыток. Вход приостановлен на 15 минут.")
    fail(401, "INVALID_CREDENTIALS", "Неверный логин или пароль.")


@router.post("/auth/refresh", summary="Обменять одноразовый токен обновления")
def refresh(data: Refresh, request: Request):
    row, session = read_session(data.refresh_token, lab_id(request), "refresh")
    if not cache.getdel(session["r"]):
        fail(401, "TOKEN_REUSED", "Этот токен уже использован.")
    cache.delete(session["a"])
    return issue(row, row["generation"], float(row["ts"]))


@router.post("/auth/logout", status_code=204)
def logout(request: Request):
    _, session = read_session(bearer(request), lab_id(request))
    cache.delete(session["a"], session["r"])
    return Response(status_code=204)


@router.get("/me")
def profile(user: User):
    return public(user)


@router.patch("/me", summary="Каналы уведомлений. Пустой список отключает отправку")
def preferences(data: Preferences, user: User, request: Request):
    if len(set(data.channels)) != len(data.channels):
        fail(422, "DUPLICATE_CHANNEL", "Канал указан дважды.")
    with locked(user) as c:
        row = c.execute(
            f"UPDATE users SET channels=%s WHERE lab_id=%s AND login=%s RETURNING {USER_FIELDS}",
            (data.channels, user["lab_id"], user["login"]),
        ).fetchone()
        audit(
            c,
            user["lab_id"],
            trace_id(request),
            "channels.changed",
            {"login": user["login"], "channels": data.channels},
        )
        return row


@router.get("/customers", summary="Поиск клиентов для оператора и администратора")
def customers(user: User, search: str = Query("", max_length=100)):
    require(user, "operator", "admin")
    with db() as c:
        rows = c.execute(
            f"""SELECT {USER_FIELDS} FROM users WHERE lab_id=%s AND role='client'
                      AND strpos(lower(name||' '||login||' '||phone), lower(%s))>0 ORDER BY login""",
            (user["lab_id"], search),
        ).fetchall()
    return {"items": rows, "total": len(rows)}


def manage_customer(login, user, request, block=None, limits=None):
    require(user, "admin")
    lab = user["lab_id"]
    with locked(user) as c:
        if limits:
            if limits.single_limit > limits.daily_limit:
                fail(422, "BAD_LIMIT", "Разовый лимит больше суточного.")
            fields = "single_limit=%s,daily_limit=%s"
            args = (limits.single_limit, limits.daily_limit)
        else:
            fields = "blocked=%s,auth_epoch=auth_epoch+1,failures=0,locked_until=NULL"
            args = (block,)
        row = c.execute(
            f"UPDATE users SET {fields} WHERE lab_id=%s AND login=%s AND role='client' RETURNING {USER_FIELDS}",
            (*args, lab, login),
        ).fetchone()
        if not row:
            fail(404, "CLIENT_NOT_FOUND", "Клиент не найден.")
        audit(
            c,
            lab,
            trace_id(request),
            "customer.changed",
            {
                "actor": user["login"],
                "login": login,
                **(limits.model_dump() if limits else {"blocked": block}),
            },
        )
        return row


@router.post("/customers/{login}/block")
def block_user(login: str, user: User, request: Request):
    return manage_customer(login, user, request, True)


@router.post("/customers/{login}/unblock")
def unblock_user(login: str, user: User, request: Request):
    return manage_customer(login, user, request, False)


@router.patch("/customers/{login}/limits")
def set_limits(login: str, data: Limits, user: User, request: Request):
    return manage_customer(login, user, request, limits=data)


@router.get("/accounts")
def accounts(user: User, owner: str | None = None):
    if user["role"] == "client":
        if owner and owner != user["login"]:
            fail(403, "FORBIDDEN", "Счёт другого владельца.")
        owner = user["login"]
    with db() as c:
        rows = c.execute(
            f"SELECT {ACCOUNT_FIELDS} FROM accounts WHERE lab_id=%s AND owner=COALESCE(%s,owner) ORDER BY id",
            (user["lab_id"], owner),
        ).fetchall()
    return {"items": rows, "total": len(rows)}


@router.get("/accounts/{account_id}")
def account(account_id: str, user: User):
    with db() as c:
        row = c.execute(
            f"SELECT {ACCOUNT_FIELDS} FROM accounts WHERE lab_id=%s AND id=%s", (user["lab_id"], account_id)
        ).fetchone()
    if not row or user["role"] == "client" and row["owner"] != user["login"]:
        fail(404, "ACCOUNT_NOT_FOUND", "Счёт не найден.")
    return row


@router.post("/accounts", status_code=201)
def open_account(data: Account, user: User, request: Request):
    require(user, "client")
    lab = user["lab_id"]
    with locked(user) as c:
        row = c.execute(
            f"""INSERT INTO accounts(lab_id,id,owner,title,balance) VALUES (%s,%s,%s,%s,0)
                      RETURNING {ACCOUNT_FIELDS}""",
            (lab, "AC-" + uuid4().hex[:12], user["login"], data.title),
        ).fetchone()
        audit(c, lab, trace_id(request), "account.opened", {"account": row["id"], "owner": user["login"]})
        return row


@router.post("/accounts/{account_id}/{action}")
def state(account_id: str, action: Literal["block", "unblock", "close"], user: User, request: Request):
    lab = user["lab_id"]
    if action == "close":
        require(user, "client")
    else:
        require(user, "admin", "operator")
    with locked(user) as c:
        row = c.execute(
            "SELECT * FROM accounts WHERE lab_id=%s AND id=%s FOR UPDATE", (lab, account_id)
        ).fetchone()
        if not row or action == "close" and row["owner"] != user["login"]:
            fail(404, "ACCOUNT_NOT_FOUND", "Счёт не найден.")
        if row["status"] != ("BLOCKED" if action == "unblock" else "ACTIVE"):
            fail(409, "INVALID_STATE", "Для счёта в этом состоянии действие недоступно.")
        if action == "close" and (row["balance"] or row["reserved"]):
            fail(409, "NONZERO_BALANCE", "Закрыть можно только пустой счёт без резерва.")
        status = {"block": "BLOCKED", "unblock": "ACTIVE", "close": "CLOSED"}[action]
        audit(
            c,
            lab,
            trace_id(request),
            "account.status",
            {"account": account_id, "actor": user["login"], "status": status},
        )
        return c.execute(
            f"UPDATE accounts SET status=%s WHERE lab_id=%s AND id=%s RETURNING {ACCOUNT_FIELDS}",
            (status, lab, account_id),
        ).fetchone()


@router.get("/templates")
def templates(
    user: User,
    q: str = Query("", max_length=100),
    favorite: bool | None = None,
    sort: Literal["name", "newest"] = "newest",
    page: int = Query(1, ge=1, le=1000000),
    size: int = Query(20, ge=1, le=100),
):
    require(user, "client")
    order = "lower(name),id" if sort == "name" else "created_at DESC,id"
    offset = (page - 1) * size
    if user["lab_version"] == "rest":
        if favorite is False:
            favorite = None
        if page > 1:
            offset -= 1
    params = (user["lab_id"], user["login"], q, favorite)
    where = "lab_id=%s AND owner=%s AND strpos(lower(name),lower(%s))>0 AND favorite=COALESCE(%s,favorite)"
    with db() as c:
        total = c.execute("SELECT count(*) AS n FROM templates WHERE " + where, params).fetchone()["n"]
        items = c.execute(
            f"SELECT {TEMPLATE_FIELDS} FROM templates WHERE {where} ORDER BY {order} LIMIT %s OFFSET %s",
            (*params, size, offset),
        ).fetchall()
    return {"items": items, "total": total}


@router.get("/templates/{template_id}")
def template(template_id: str, user: User):
    require(user, "client")
    with db() as c:
        row = c.execute(
            f"SELECT {TEMPLATE_FIELDS} FROM templates WHERE lab_id=%s AND owner=%s AND id=%s",
            (user["lab_id"], user["login"], template_id),
        ).fetchone()
    if not row:
        fail(404, "TEMPLATE_NOT_FOUND", "Шаблон не найден.")
    return row


def save_template(data, user, request, template_id=None):
    require(user, "client")
    lab, owner = user["lab_id"], user["login"]
    with locked(user) as c:
        if not c.execute(
            """SELECT 1 FROM accounts a JOIN users u ON a.lab_id=u.lab_id AND a.owner=u.login
                        WHERE a.lab_id=%s AND (a.id=%s OR u.phone=%s) AND a.status='ACTIVE' AND NOT u.blocked""",
            (lab, data.recipient, data.recipient),
        ).fetchone():
            fail(422, "BAD_RECIPIENT", "Получатель не найден или недоступен.")
        args = (data.name, data.recipient, data.amount, data.favorite, lab, owner)
        if template_id:
            row = c.execute(
                f"""UPDATE templates SET name=%s,recipient=%s,amount=%s,favorite=%s,version=version+1
                            WHERE lab_id=%s AND owner=%s AND id=%s AND version=%s RETURNING {TEMPLATE_FIELDS}""",
                (*args, template_id, data.version),
            ).fetchone()
            if not row:
                if not c.execute(
                    "SELECT 1 FROM templates WHERE lab_id=%s AND owner=%s AND id=%s",
                    (lab, owner, template_id),
                ).fetchone():
                    fail(404, "TEMPLATE_NOT_FOUND", "Шаблон не найден.")
                fail(409, "VERSION_CONFLICT", "Шаблон уже изменён. Откройте свежую версию.")
        else:
            row = c.execute(
                f"""INSERT INTO templates(name,recipient,amount,favorite,lab_id,owner,id,created_at)
                             VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING {TEMPLATE_FIELDS}""",
                (*args, "TPL-" + uuid4().hex[:12], now(c, lab)),
            ).fetchone()
        audit(
            c,
            lab,
            trace_id(request),
            "template.saved",
            {"id": row["id"], "version": row["version"], "owner": owner},
        )
        return row


@router.post("/templates", status_code=201)
def new_template(data: Template, user: User, request: Request):
    return save_template(data, user, request)


@router.put("/templates/{template_id}")
def update_template(template_id: str, data: EditTemplate, user: User, request: Request):
    return save_template(data, user, request, template_id)


@router.delete("/templates/{template_id}", status_code=204)
def delete_template(template_id: str, user: User, request: Request):
    require(user, "client")
    with locked(user) as c:
        if not c.execute(
            "DELETE FROM templates WHERE lab_id=%s AND owner=%s AND id=%s",
            (user["lab_id"], user["login"], template_id),
        ).rowcount:
            fail(404, "TEMPLATE_NOT_FOUND", "Шаблон не найден.")
        audit(c, user["lab_id"], trace_id(request), "template.deleted", {"id": template_id})
    return Response(status_code=204)

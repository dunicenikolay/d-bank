import asyncio
import json
import logging
from contextlib import asynccontextmanager, suppress
from io import BytesIO
from pathlib import Path
from time import monotonic

from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from starlette.exceptions import HTTPException

from . import customers, integrations, lab, payments, worker
from .common import (
    FULL,
    cache,
    changed,
    db,
    fail,
    lab_id,
    lab_info,
    now,
    read_session,
    trace_id,
)

logger = logging.getLogger("uvicorn.error")
BASE = Path(__file__).parent
PUBLIC = BASE.parent / "public"
pdfmetrics.registerFont(TTFont("Bank", "/usr/share/fonts/DejaVuSans.ttf"))


async def ticker():
    while True:
        try:
            await asyncio.to_thread(payments.tick)
            if not FULL:
                await asyncio.to_thread(worker.tick)
        except Exception:
            logger.exception("Ошибка фоновой обработки")
        await asyncio.sleep(1)


@asynccontextmanager
async def lifespan(app):
    cache.ping()
    lab.init_database()
    task = asyncio.create_task(ticker())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(
    title="D-Bank · учебный интернет-банк",
    version="1.0.0",
    lifespan=lifespan,
    description="Все суммы в копейках, время UTC. Войдите через /api/v1/auth/login. В Authorize вставьте access_token. Для своего набора передавайте X-Lab-Id. Служебные методы требуют отдельный X-Lab-Key.",
    docs_url=None,
    redoc_url=None,
)
app.mount("/swagger", StaticFiles(directory=BASE.parent / "swagger"), name="swagger")


@app.get("/docs", include_in_schema=False)
def swagger():
    return get_swagger_ui_html(
        openapi_url="/openapi.json",
        title="D-Bank · REST API",
        swagger_js_url="/swagger/swagger-ui-bundle.js",
        swagger_css_url="/swagger/swagger-ui.css",
        swagger_favicon_url="/mark.svg",
        swagger_ui_parameters={"validatorUrl": None, "displayRequestDuration": True},
    )


for module, tag in [
    (customers, "Клиенты и счета"),
    (payments, "Переводы"),
    (integrations, "История и доставка"),
]:
    app.include_router(module.router, prefix="/api/v1", tags=[tag])
app.include_router(lab.router)


@app.exception_handler(HTTPException)
async def error(request, exc):
    detail = (
        exc.detail if isinstance(exc.detail, dict) else {"code": "HTTP_ERROR", "message": str(exc.detail)}
    )
    return JSONResponse({"error": detail, "trace_id": trace_id(request)}, status_code=exc.status_code)


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    fields = [{"field": ".".join(map(str, e["loc"])), "type": e["type"]} for e in exc.errors()]
    return JSONResponse(
        {
            "error": {"code": "INVALID_INPUT", "message": "Проверьте параметры запроса.", "fields": fields},
            "trace_id": trace_id(request),
        },
        status_code=422,
    )


@app.middleware("http")
async def request_log(request: Request, call_next):
    started = monotonic()
    trace = trace_id(request)
    try:
        dataset = lab_id(request)
    except HTTPException as e:
        return await error(request, e)
    response = await call_next(request)
    response.headers["X-Trace-Id"] = trace
    if request.url.path.startswith(("/api/", "/lab/")):
        response.headers["Cache-Control"] = "no-store"
        if (
            request.method in ("POST", "PUT", "PATCH", "DELETE")
            and response.status_code < 400
            and not request.url.path.endswith(("/graphql", "/quote", "/login", "/refresh"))
        ):
            await asyncio.to_thread(changed, dataset)
        logger.info(
            json.dumps(
                {
                    "trace_id": trace,
                    "lab": dataset,
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "ms": round((monotonic() - started) * 1000),
                }
            )
        )
    return response


@app.get("/health", tags=["Стенд"])
def health(request: Request):
    dataset = lab_id(request)
    with db() as c:
        config = lab_info(c, dataset)
        return {
            "status": "ok",
            "version": config["version"],
            "mode": "full" if FULL else "lite",
            "now": now(c, dataset),
        }


@app.get(
    "/api/v1/transfers/{transfer_id}/receipt.pdf",
    tags=["Переводы"],
    summary="Квитанция выполненного перевода",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}},
)
def receipt(transfer_id: payments.Identifier, user: customers.User):
    t = payments.get_transfer(transfer_id, user)
    if t["status"] != "COMPLETED":
        fail(409, "RECEIPT_UNAVAILABLE", "Для квитанции нужен завершённый перевод.")
    buf = BytesIO()
    doc = Canvas(buf, pagesize=(460, 550))
    doc.setTitle("Учебная квитанция D-Bank")
    doc.setFillColorRGB(0.08, 0.27, 0.87)
    doc.setFont("Bank", 24)
    doc.drawString(32, 495, "D–Bank")
    doc.setFillColorRGB(0.06, 0.12, 0.23)
    doc.setFont("Bank", 16)
    doc.drawString(32, 450, "Квитанция о переводе")

    def money(amount):
        return f"{amount // 100:,}".replace(",", " ") + f",{amount % 100:02d} ₽"

    rows = [
        ("Номер", t["id"]),
        ("Создан, UTC", t["created_at"].strftime("%d.%m.%Y %H:%M")),
        ("Со счёта", t["sender"]),
        ("На счёт", t["recipient"]),
        ("Сумма", money(t["amount"])),
        ("Комиссия", money(t["fee"])),
        ("Всего списано", money(t["amount"] + t["fee"])),
        ("Статус", "Исполнен"),
    ]
    for i, (label, value) in enumerate(rows):
        doc.setFont("Bank", 10)
        doc.drawString(32, 406 - 36 * i, label)
        doc.drawRightString(428, 406 - 36 * i, value)
    doc.drawString(32, 64, "Учебный документ. Реальные деньги не переводились.")
    doc.save()
    return Response(
        buf.getvalue(),
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=receipt.pdf"},
    )


@app.get("/lab", include_in_schema=False)
def panel():
    return FileResponse(BASE / "lab.html")


@app.websocket("/ws")
async def socket(ws: WebSocket, lab_id: str = "demo"):
    await ws.accept()
    try:
        data = await asyncio.wait_for(ws.receive_json(), 10)
        token = data.get("token") if isinstance(data, dict) else None
        if not isinstance(token, str) or len(token) > 256:
            await ws.close(code=4401)
            return
        await asyncio.to_thread(read_session, token, lab_id)
        key = "change:" + lab_id
        sequence = await asyncio.to_thread(cache.get, key)
        await ws.send_json({"type": "ready"})
        checked = monotonic()
        while True:
            try:
                event = await asyncio.wait_for(ws.receive(), timeout=1)
                if event["type"] == "websocket.disconnect":
                    return
            except TimeoutError:
                pass
            current_seq = await asyncio.to_thread(cache.get, key)
            if current_seq != sequence or monotonic() - checked > 15:
                await asyncio.to_thread(read_session, token, lab_id)
                checked = monotonic()
                if current_seq != sequence:
                    sequence = current_seq
                    await ws.send_json({"type": "refresh"})
    except (WebSocketDisconnect, RuntimeError):
        return
    except (TimeoutError, HTTPException, ValueError):
        await ws.close(code=4401)


def schema():
    if app.openapi_schema:
        return app.openapi_schema
    spec = get_openapi(title=app.title, version=app.version, description=app.description, routes=app.routes)
    spec["components"]["securitySchemes"] = {"Bearer": {"type": "http", "scheme": "bearer"}}
    for path, group in spec["paths"].items():
        for op in group.values():
            if path.startswith("/api/") and not path.endswith(("/login", "/refresh")):
                op["security"] = [{"Bearer": []}]
            op.setdefault("parameters", []).append(
                {"name": "X-Lab-Id", "in": "header", "schema": {"type": "string", "default": "demo"}}
            )
    app.openapi_schema = spec
    return spec


app.openapi = schema
if PUBLIC.exists():
    app.mount("/", StaticFiles(directory=PUBLIC, html=True), name="web")

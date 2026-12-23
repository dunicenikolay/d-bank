import re
import time
from html import escape
from pathlib import Path
from xml.etree import ElementTree as XML

import uvicorn
from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring
from fastapi import Body, FastAPI, Request, Response

from bank.common import db

SOAP = "http://schemas.xmlsoap.org/soap/envelope/"
LIMITS = "urn:dbank:limits"
ACTION = f"{LIMITS}:CheckLimit"
MAX_AMOUNT = 2**63 - 1
DELAY_SECONDS = 3

app = FastAPI(title="D-Bank Limits", docs_url=None, redoc_url=None, openapi_url=None)


def envelope(name, fields):
    root = XML.Element(f"{{{SOAP}}}Envelope")
    body = XML.SubElement(root, f"{{{SOAP}}}Body")
    operation = XML.SubElement(body, name)
    for field, value in fields.items():
        XML.SubElement(operation, field).text = str(value)
    return XML.tostring(root, encoding="utf-8", xml_declaration=True)


def parse_operation(data, name, fields):
    root = fromstring(data)
    if root.tag != f"{{{SOAP}}}Envelope":
        raise ValueError("Invalid SOAP Envelope")
    body = root.find(f"{{{SOAP}}}Body")
    if body is None or len(body) != 1 or body[0].tag != f"{{{LIMITS}}}{name}":
        raise ValueError("Invalid SOAP operation")
    operation = body[0]
    if [node.tag for node in operation] != [f"{{{LIMITS}}}{field}" for field in fields]:
        raise ValueError("Invalid SOAP fields")
    if any(len(node) or not node.text or len(node.text) > 160 for node in operation):
        raise ValueError("Invalid SOAP values")
    return [node.text for node in operation]


def check_amount(mode, amount, limit):
    return mode != "deny" and amount <= limit


def fault(code, message, status):
    payload = envelope(f"{{{SOAP}}}Fault", {"faultcode": code, "faultstring": message})
    return Response(payload, media_type="text/xml", status_code=status)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/limits")
def wsdl(request: Request):
    if "wsdl" not in request.query_params:
        return Response(status_code=404)
    definition = Path(__file__).with_name("limits.wsdl").read_text()
    return Response(
        definition.replace(
            "http://127.0.0.1:8781/limits", escape(str(request.url.replace(query="")), quote=True)
        ),
        media_type="text/xml",
    )


@app.get("/limits.xsd")
def xsd():
    return Response(Path(__file__).with_name("limits.xsd").read_bytes(), media_type="text/xml")


@app.post("/limits")
def check(request: Request, body: bytes = Body(media_type="text/xml")):
    if request.headers.get("SOAPAction", "").strip('"') != ACTION:
        return fault("Client", "Unsupported SOAPAction", 400)
    if len(body) > 8192:
        return fault("Client", "SOAP body is too large", 413)
    try:
        trace, amount, limit = parse_operation(body, "CheckLimit", ("trace_id", "amount", "limit"))
        if any(not re.fullmatch(r"[+-]?[0-9]+", value.strip()) for value in (amount, limit)):
            raise ValueError("Invalid SOAP integer")
        amount, limit = int(amount), int(limit)
        if not (1 <= amount <= MAX_AMOUNT and 0 <= limit <= MAX_AMOUNT):
            raise ValueError("Invalid amount or limit")
    except (ValueError, XML.ParseError, DefusedXmlException):
        return fault("Client", "Invalid CheckLimit request", 400)

    with db() as c:
        lab = c.execute(
            "SELECT generation, soap_mode FROM labs WHERE id = %s",
            (request.headers.get("X-Lab-Id", "demo"),),
        ).fetchone()
    generation = request.headers.get("X-Lab-Generation")
    if not lab or (generation is not None and generation != lab["generation"]):
        return fault("Client", "Lab is unavailable", 404)

    mode = lab["soap_mode"]
    if mode == "offline":
        return fault("Server", "Limit service is unavailable", 503)
    if mode == "fault":
        return fault("Server", "Limit service failed", 500)
    if mode == "delay":
        time.sleep(DELAY_SECONDS)
    allowed = check_amount(mode, amount, limit)
    payload = envelope(
        f"{{{LIMITS}}}CheckLimitResponse",
        {
            f"{{{LIMITS}}}trace_id": trace,
            f"{{{LIMITS}}}allowed": str(allowed).lower(),
            f"{{{LIMITS}}}reason": "OK" if allowed else "LIMIT_DENIED",
        },
    )
    return Response(payload, media_type="text/xml")


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8781)

import os
from concurrent.futures import ThreadPoolExecutor

import grpc
from fastapi import HTTPException, Request
from pydantic import TypeAdapter, ValidationError
from redis.exceptions import RedisError

from . import ledger_pb2 as pb
from . import ledger_pb2_grpc as rpc
from . import payments
from .common import current, fail, trace_id

HTTP_TO_RPC = {
    400: grpc.StatusCode.INVALID_ARGUMENT,
    401: grpc.StatusCode.UNAUTHENTICATED,
    403: grpc.StatusCode.PERMISSION_DENIED,
    404: grpc.StatusCode.NOT_FOUND,
    409: grpc.StatusCode.FAILED_PRECONDITION,
    422: grpc.StatusCode.INVALID_ARGUMENT,
    502: grpc.StatusCode.INTERNAL,
    503: grpc.StatusCode.UNAVAILABLE,
    504: grpc.StatusCode.DEADLINE_EXCEEDED,
}
identifier = TypeAdapter(payments.Identifier)
idempotency_key = TypeAdapter(payments.IdempotencyKey)


def _input(message):
    return payments.TransferInput(
        sender=message.sender,
        recipient=message.recipient,
        amount=message.amount,
        scheduled_at=message.scheduled_at if message.HasField("scheduled_at") else None,
    )


def _transfer(row):
    for key in ("created_at", "scheduled_at", "expires_at"):
        if row[key] is not None:
            row[key] = row[key].isoformat()
    return pb.Transfer(**{key: value for key, value in row.items() if value is not None})


def _public(message):
    row = {key: getattr(message, key) for key in payments.PUBLIC_FIELDS}
    for key in ("scheduled_at", "reason"):
        if not message.HasField(key):
            row[key] = None
    return row


def _abort(context, status, code, message):
    context.set_trailing_metadata((("dbank-http-status", str(status)), ("dbank-code", code)))
    context.abort(HTTP_TO_RPC.get(status, grpc.StatusCode.INTERNAL), message)


class Ledger(rpc.LedgerServicer):
    @staticmethod
    def _run(context, action):
        headers = [
            (key.encode("ascii"), value.encode("ascii"))
            for key, value in context.invocation_metadata()
            if key in ("authorization", "x-lab-id", "x-trace-id")
        ]
        if len({key for key, _ in headers}) != len(headers):
            _abort(context, 400, "INVALID_METADATA", "Заголовки авторизации и набора не могут повторяться")
        request = Request({"type": "http", "headers": headers})
        try:
            return action(current(request), trace_id(request))
        except ValidationError:
            _abort(context, 422, "INVALID_INPUT", "Некорректные данные перевода")
        except HTTPException as error:
            _abort(context, error.status_code, error.detail["code"], error.detail["message"])
        except RedisError:
            _abort(context, 503, "SESSION_SERVICE_UNAVAILABLE", "Хранилище сессий временно недоступно")

    def Get(self, message, context):
        return self._run(
            context,
            lambda user, trace: _transfer(
                payments.get_transfer(identifier.validate_python(message.id), user)
            ),
        )

    def Quote(self, message, context):
        return self._run(
            context, lambda user, trace: pb.QuoteResponse(**payments.quote(user, trace, _input(message)))
        )

    def Create(self, message, context):
        def create(user, trace):
            row, replay = payments.create(
                user,
                trace,
                _input(message.transfer),
                idempotency_key.validate_python(message.idempotency_key),
            )
            return pb.CreateResponse(transfer=_transfer(row), replay=replay)

        return self._run(context, create)

    def Confirm(self, message, context):
        return self._run(
            context,
            lambda user, trace: _transfer(
                payments.confirm(
                    user,
                    trace,
                    identifier.validate_python(message.id),
                    payments.ConfirmInput(code=message.code).code,
                )
            ),
        )

    def Cancel(self, message, context):
        return self._run(
            context,
            lambda user, trace: _transfer(
                payments.cancel(user, trace, identifier.validate_python(message.id))
            ),
        )

    def DemoCode(self, message, context):
        return self._run(
            context,
            lambda user, trace: pb.DemoCodeResponse(
                **payments.demo_code(user, trace, identifier.validate_python(message.id))
            ),
        )


def serve():
    server = grpc.server(ThreadPoolExecutor(max_workers=10))
    rpc.add_LedgerServicer_to_server(Ledger(), server)
    server.add_insecure_port("[::]:50051")
    server.start()
    server.wait_for_termination()


def _invoke(request, method, message):
    metadata = (
        ("authorization", request.headers["authorization"]),
        ("x-lab-id", request.headers.get("x-lab-id", "demo")),
        ("x-trace-id", trace_id(request)),
    )
    with grpc.insecure_channel(os.getenv("LEDGER_ADDR", "ledger:50051")) as channel:
        try:
            return getattr(rpc.LedgerStub(channel), method)(message, metadata=metadata, timeout=8)
        except grpc.RpcError as error:
            details = dict(error.trailing_metadata() or ())
            if "dbank-http-status" in details and "dbank-code" in details:
                fail(int(details["dbank-http-status"]), details["dbank-code"], error.details())
            if error.code() == grpc.StatusCode.DEADLINE_EXCEEDED:
                fail(504, "LEDGER_TIMEOUT", "Сервис проводок не ответил вовремя")
            if error.code() == grpc.StatusCode.UNAVAILABLE:
                fail(503, "LEDGER_UNAVAILABLE", "Сервис проводок временно недоступен")
            fail(502, "LEDGER_FAULT", "Сервис проводок вернул ошибку")


def _request(data):
    values = data.model_dump(mode="json", exclude_none=True)
    return pb.TransferInput(**values)


def quote(request, data):
    message = _invoke(request, "Quote", _request(data))
    return {key: getattr(message, key) for key in payments.QuoteOutput.model_fields}


def create(request, data, key):
    message = _invoke(request, "Create", pb.CreateRequest(transfer=_request(data), idempotency_key=key))
    return _public(message.transfer), message.replay


def confirm(request, transfer_id, code):
    return _public(_invoke(request, "Confirm", pb.ConfirmRequest(id=transfer_id, code=code)))


def cancel(request, transfer_id):
    return _public(_invoke(request, "Cancel", pb.TransferRef(id=transfer_id)))


def demo_code(request, transfer_id):
    return {"code": _invoke(request, "DemoCode", pb.TransferRef(id=transfer_id)).code}


if __name__ == "__main__":
    serve()

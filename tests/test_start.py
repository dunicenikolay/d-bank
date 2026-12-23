import os

import httpx


def test_stand_responds():
    origin = os.getenv("DBANK_URL", "http://127.0.0.1:8780")
    status = httpx.get(f"{origin}/health", timeout=10).raise_for_status().json()
    assert status["status"] == "ok" and status["mode"] in ("lite", "full")
    assert "/api/v1/auth/login" in httpx.get(f"{origin}/openapi.json", timeout=10).json()["paths"]

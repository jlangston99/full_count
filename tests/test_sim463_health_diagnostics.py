"""SIM-463: /api/health exposes last-request + worker hints without blocking."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.main import app
from backend.runtime_diagnostics import build_health_payload, get_last_request, note_request


client = TestClient(app)


def test_health_payload_includes_diagnostics_fields():
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert "pid" in body
    assert "uptime_sec" in body
    assert "last_request" in body
    assert "interactive_sim" in body
    assert "sim_job" in body
    assert "worker_hint" in body
    assert isinstance(body["worker_hint"], str)
    assert body["interactive_sim"]["busy"] is False


def test_note_request_skips_health_and_records_other_paths():
    note_request("GET", "/api/health", 200)
    before = get_last_request()
    note_request("POST", "/api/sim/next-event", None)
    mid = get_last_request()
    assert mid is not None
    assert mid["path"] == "/api/sim/next-event"
    assert mid["status_code"] is None
    note_request("POST", "/api/sim/next-event", 200)
    after = get_last_request()
    assert after is not None
    assert after["status_code"] == 200
    # Health notes must not clobber last real request.
    note_request("GET", "/api/health", 200)
    assert get_last_request()["path"] == "/api/sim/next-event"
    # Silence unused warning if before was None on cold start.
    del before


def test_build_health_payload_worker_hint_idle():
    payload = build_health_payload()
    assert payload["status"] == "ok"
    assert "idle" in payload["worker_hint"].lower() or "no active" in payload["worker_hint"].lower()

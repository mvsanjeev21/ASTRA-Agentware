from __future__ import annotations

from fastapi.testclient import TestClient

from lifeops.api import app


def test_intake_endpoint_persists_result_and_run(initialized_env):
    client = TestClient(app)
    text = initialized_env.normal_notice.read_text(encoding="utf-8")

    created = client.post(
        "/intake",
        json={
            "source_id": "api-notice-001",
            "source_type": "text",
            "text": text,
            "filename": "renewal_notice.txt",
        },
    )
    assert created.status_code == 200
    body = created.json()
    assert body["status"] == "VERIFIED"
    assert body["run_id"].startswith("run_")

    readback = client.get(f"/intake/{body['notice_id']}")
    assert readback.status_code == 200
    assert readback.json()["facts"] == body["facts"]
    assert readback.json()["content_sha256"] == body["content_sha256"]

    runs = client.get("/runs").json()
    assert any(run["id"] == body["run_id"] for run in runs)


def test_intake_endpoint_rejects_invalid_base64(initialized_env):
    client = TestClient(app)
    response = client.post(
        "/intake",
        json={"source_id": "api-bad-001", "source_type": "eml", "content_base64": "!!!"},
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "content_base64 is invalid"


def test_intake_endpoint_rejects_unknown_notice_id(initialized_env):
    client = TestClient(app)
    assert client.get("/intake/does-not-exist").status_code == 404


def test_check_due_endpoint_is_idempotent(initialized_env):
    client = TestClient(app)
    params = {"now": "2026-12-15T00:00:00Z"}

    first = client.post("/scheduler/check-due", params=params)
    second = client.post("/scheduler/check-due", params=params)

    assert first.status_code == 200
    assert second.status_code == 200
    assert len(first.json()["created"]) == 1
    assert second.json()["created"] == []
    assert len(first.json()["runs"]) == 1


def test_health_reports_phase1_capabilities(initialized_env):
    body = TestClient(app).get("/health").json()
    assert body["phase"] == "phase4"
    assert body["schema_version"] == "phase3-v1"
    assert "safe_intake" in body["capabilities"]
    assert "autonomous_worker" in body["capabilities"]

from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient

from lifeops.db import connect
from sandbox.api import app
from sandbox.db import init_sandbox_db
from sandbox.seed import seed_catalog


def _headers(token: str) -> dict[str, str]:
    return {"X-Sandbox-Token": token}


def _draft_payload(total_minor: int = 660000) -> dict[str, object]:
    return {
        "contract_id": "contract-demo-broadband-001",
        "plan_id": "BB-100-12M",
        "catalog_version": "demo-v1",
        "total_minor": total_minor,
        "currency": "INR",
        "idempotency_key": "smoke-draft-key-001",
        "reason_code": "CHEAPER_ELIGIBLE_PLAN",
    }


def test_draft_writes_persist_and_read_back_independently(local_env):
    init_sandbox_db(local_env.sandbox_db)
    seed_catalog(local_env.sandbox_db)
    client = TestClient(app)

    assert client.get("/health").status_code == 200

    unauthorized = client.post("/drafts", json=_draft_payload())
    assert unauthorized.status_code == 403

    created = client.post(
        "/drafts",
        json=_draft_payload(),
        headers=_headers(local_env.service_token),
    )
    assert created.status_code == 201
    body = created.json()
    assert body["draft_id"].startswith("draft_")
    assert len(body["payload_sha256"]) == 64
    assert body["state"] == "PREPARED_DRAFT"

    readback = client.get(f"/drafts/{body['draft_id']}")
    assert readback.status_code == 200
    assert readback.json() == body

    with connect(local_env.sandbox_db) as connection:
        stored = connection.execute(
            "SELECT * FROM drafts WHERE draft_id = ?",
            (body["draft_id"],),
        ).fetchone()
    assert stored is not None
    assert stored["plan_id"] == "BB-100-12M"
    assert stored["payload_sha256"] == body["payload_sha256"]


def test_idempotency_reuse_and_conflict(local_env):
    init_sandbox_db(local_env.sandbox_db)
    seed_catalog(local_env.sandbox_db)
    client = TestClient(app)
    headers = _headers(local_env.service_token)

    first = client.post("/drafts", json=_draft_payload(), headers=headers)
    replay = client.post("/drafts", json=_draft_payload(), headers=headers)
    conflict = client.post(
        "/drafts",
        json=_draft_payload(total_minor=650000),
        headers=headers,
    )

    assert first.status_code == 201
    assert replay.status_code == 200
    assert replay.json()["draft_id"] == first.json()["draft_id"]
    assert conflict.status_code == 409

    by_key = client.get("/drafts/by-key/smoke-draft-key-001")
    assert by_key.status_code == 200
    assert by_key.json()["draft_id"] == first.json()["draft_id"]

    action = client.get("/actions/by-key/smoke-draft-key-001")
    assert action.status_code == 200
    assert action.json()["matches"][0]["type"] == "draft"


def test_deadline_write_persists_and_rejects_duplicate_obligation(local_env):
    init_sandbox_db(local_env.sandbox_db)
    seed_catalog(local_env.sandbox_db)
    client = TestClient(app)
    headers = _headers(local_env.service_token)

    payload = {
        "obligation_key": "obligation-demo-2026-12-15",
        "due_date": "2026-12-15",
        "source_evidence_ref": "synthetic://notice/demo/renewal-date",
        "idempotency_key": "smoke-deadline-key-001",
    }

    created = client.post("/deadlines", json=payload, headers=headers)
    assert created.status_code == 201
    deadline_id = created.json()["deadline_id"]

    readback = client.get(f"/deadlines/{deadline_id}")
    assert readback.status_code == 200
    assert readback.json()["due_date"] == "2026-12-15"

    duplicate = client.post(
        "/deadlines",
        json={**payload, "idempotency_key": "smoke-deadline-key-002"},
        headers=headers,
    )
    assert duplicate.status_code == 409


def test_catalog_reads_are_available_without_token(local_env):
    init_sandbox_db(local_env.sandbox_db)
    seed_catalog(local_env.sandbox_db)
    client = TestClient(app)

    quote = client.get("/contracts/contract-demo-broadband-001/quote")
    assert quote.status_code == 200
    assert quote.json()["total_minor"] == 960000

    plans = client.get("/plans", params={"contract_id": "contract-demo-broadband-001"})
    assert plans.status_code == 200
    plan_ids = {row["plan_id"] for row in plans.json()}
    assert "BB-100-12M" in plan_ids
    assert "BB-100-FEE" in plan_ids


def test_unknown_resources_return_404(local_env):
    init_sandbox_db(local_env.sandbox_db)
    client = TestClient(app)

    assert client.get("/drafts/does-not-exist").status_code == 404
    assert client.get("/deadlines/does-not-exist").status_code == 404
    assert client.get("/contracts/does-not-exist/quote").status_code == 404


def test_sqlite_file_is_readable_by_an_independent_connection(local_env):
    init_sandbox_db(local_env.sandbox_db)
    seed_catalog(local_env.sandbox_db)
    client = TestClient(app)

    created = client.post(
        "/drafts",
        json=_draft_payload(),
        headers=_headers(local_env.service_token),
    )
    assert created.status_code == 201

    connection = sqlite3.connect(str(local_env.sandbox_db))
    try:
        row = connection.execute(
            "SELECT plan_id, total_minor FROM drafts WHERE idempotency_key = ?",
            ("smoke-draft-key-001",),
        ).fetchone()
    finally:
        connection.close()

    assert row == ("BB-100-12M", 660000)

from __future__ import annotations

import time
from typing import Any

import httpx
from fastapi.testclient import TestClient

from lifeops.api import app
from lifeops.tools import SandboxToolDispatcher
from sandbox.api import app as sandbox_app
from sandbox.db import count_rows


def _tools_factory(settings: Any) -> SandboxToolDispatcher:
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=sandbox_app),
        base_url=settings.sandbox_base_url,
        trust_env=False,
    )
    return SandboxToolDispatcher(settings, client=client)


def _wait_for_terminal(client: TestClient, run_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 5.0
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        last = client.get(f"/runs/{run_id}").json()
        if last.get("state") in {
            "PREPARED",
            "NO_SWITCH_NEEDED",
            "NEEDS_REVIEW",
            "BLOCKED",
            "FAILED",
        }:
            return last
        time.sleep(0.05)
    return last


def test_background_worker_finishes_after_one_intake_request(initialized_env, monkeypatch):
    monkeypatch.setattr(app.state, "tools_factory", _tools_factory, raising=False)
    text = initialized_env.normal_notice.read_text(encoding="utf-8")

    with TestClient(app) as client:
        created = client.post(
            "/intake",
            json={
                "source_id": "background-api-001",
                "source_type": "text",
                "text": text,
            },
        )
        assert created.status_code == 200
        run_id = created.json()["run_id"]
        assert run_id is not None

        detail = _wait_for_terminal(client, run_id)
        assert detail["state"] == "PREPARED"
        assert detail["outcome"] == "cheaper_complete_plan"
        assert len(detail["actions"]) == 2
        assert all(item["state"] == "VERIFIED" for item in detail["actions"])

        health = client.get("/health").json()
        assert health["phase"] == "phase4"
        assert "autonomous_worker" in health["capabilities"]

    assert count_rows(initialized_env.sandbox_db, "deadlines") == 1
    assert count_rows(initialized_env.sandbox_db, "drafts") == 1


def test_run_detail_endpoint_returns_404_for_unknown_run(initialized_env):
    assert TestClient(app).get("/runs/does-not-exist").status_code == 404

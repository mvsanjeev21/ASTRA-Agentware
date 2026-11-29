from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
from fastapi.testclient import TestClient

from lifeops.api import app
from lifeops.cli import main
from lifeops.config import Settings
from lifeops.ingest import ingest_document
from lifeops.orchestrator import get_run_detail
from lifeops.tools import SandboxToolDispatcher
from lifeops.worker import run_pending_once
from sandbox.api import app as sandbox_app

_OPERATOR = {"X-Operator-Token": "test-operator-token"}


async def _run_pending(settings: Settings) -> list[str]:
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=sandbox_app),
        base_url=settings.sandbox_base_url,
        trust_env=False,
    )
    tools = SandboxToolDispatcher(settings, client=client)
    async with tools:
        return await run_pending_once(settings, tools=tools)


def _queue_and_run(settings: Settings, env: Any, source_id: str) -> str:
    result = ingest_document(
        settings,
        source_id=source_id,
        source_type="text",
        text=env.normal_notice.read_text(encoding="utf-8"),
    )
    assert result.run_id is not None
    asyncio.run(_run_pending(settings))
    return result.run_id


def test_ui_is_served_and_uses_real_backend_endpoints(initialized_env):
    client = TestClient(app)
    response = client.get("/ui")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "/runs" in response.text
    assert "/v1/dashboard/" in response.text
    assert "/v1/control/stop" in response.text
    assert "test-operator-token" not in response.text


def test_dashboard_view_mirrors_durable_state_and_redacted_events(initialized_env):
    settings = Settings.from_env()
    run_id = _queue_and_run(settings, initialized_env, "phase4-dashboard")
    detail = get_run_detail(settings, run_id)
    assert detail is not None

    client = TestClient(app)
    response = client.get(f"/v1/dashboard/{run_id}", headers=_OPERATOR)
    assert response.status_code == 200
    view = response.json()
    facts = json.loads(detail["obligation"]["facts_json"])

    assert view["run_id"] == run_id
    assert view["card"]["contract_reference"] == facts["contract_reference"]
    assert view["card"]["quoted_total_minor"] == facts["quoted_total_minor"]
    assert view["comparison"]["catalog_version"] == detail["comparison"]["catalog_version"]
    assert view["comparison"]["candidates"]
    assert any(item["label"] == "action.intent" for item in view["timeline"])
    assert view["terms"]["draft_id"]
    assert view["terms"]["total_minor"]

    unauthenticated = client.get(f"/v1/dashboard/{run_id}")
    assert unauthenticated.status_code == 401
    missing = client.get("/v1/dashboard/run_missing", headers=_OPERATOR)
    assert missing.status_code == 404


def test_demo_cli_ingest_run_status_and_reset(initialized_env, capsys):
    env = initialized_env
    assert main(["demo", "ingest", str(env.adversarial_eml), "--source-id", "phase4-demo"]) == 0
    ingest_output = capsys.readouterr().out
    assert "Intake status: NEEDS_REVIEW" in ingest_output

    assert main(["demo", "run-status"]) == 0
    status_output = capsys.readouterr().out
    assert "Stop enabled:" in status_output

    assert main(["demo", "reset"]) == 2
    assert "Refusing to reset" in capsys.readouterr().out
    assert main(["demo", "reset", "--yes"]) == 0
    assert not env.agent_db.exists()

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from lifeops.activation import ActivationDenied, activate_draft
from lifeops.approvals import approve, create_approval, get_approval
from lifeops.api import app
from lifeops.audit import emit, list_events
from lifeops.config import Settings
from lifeops.control import ControlCoordinator, read_latch, request_stop, resume
from lifeops.db import session
from lifeops.ingest import ingest_document
from lifeops.orchestrator import get_run_detail
from lifeops.recovery import recover_stale_runs
from lifeops.schemas import DraftCreate
from lifeops.tools import SandboxToolDispatcher
from lifeops.worker import run_pending_once
from sandbox.api import app as sandbox_app
from sandbox.db import count_rows


_OPERATOR = {"X-Operator-Token": "test-operator-token"}


def _queue(settings: Settings, env: Any, source_id: str) -> str:
    result = ingest_document(
        settings,
        source_id=source_id,
        source_type="text",
        text=env.normal_notice.read_text(encoding="utf-8"),
    )
    assert result.run_id is not None
    return result.run_id


async def _sandbox_tools(settings: Settings) -> SandboxToolDispatcher:
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=sandbox_app),
        base_url=settings.sandbox_base_url,
        trust_env=False,
    )
    return SandboxToolDispatcher(settings, client=client)


async def _run_pending(settings: Settings) -> list[str]:
    async with await _sandbox_tools(settings) as tools:
        return await run_pending_once(settings, tools=tools)


def _insert_run(settings: Settings, run_id: str) -> None:
    with session(settings.db_path) as connection:
        connection.execute(
            """
            INSERT OR IGNORE INTO runs(
                id, state, outcome, revision, step_count, stop_epoch,
                created_at, updated_at
            ) VALUES (?, 'QUEUED', NULL, 0, 0, 0, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
            """,
            (run_id,),
        )


def test_stop_before_dispatch_creates_no_sandbox_effects(initialized_env):
    settings = Settings.from_env()
    run_id = _queue(settings, initialized_env, "phase3-stop-before")

    request_stop(settings, reason="stop_before_dispatch")
    outcomes = asyncio.run(_run_pending(settings))
    detail = get_run_detail(settings, run_id)

    assert outcomes == []
    assert detail is not None and detail["state"] == "QUEUED"
    assert count_rows(settings.sandbox_db_path, "deadlines") == 0
    assert count_rows(settings.sandbox_db_path, "drafts") == 0
    assert any(
        event["event_type"] == "stop.requested"
        for event in list_events(settings.db_path)
    )
    assert not any(
        event["event_type"] == "action.intent" for event in list_events(settings.db_path)
    )
    ok, _, reason = resume(settings)
    assert ok is True
    assert reason == "resumed"


def test_stop_mid_delayed_write_cancels_and_reconciles(initialized_env, monkeypatch):
    monkeypatch.setenv("TEST_FAULTS", "true")
    settings = Settings.from_env()
    run_id = _queue(settings, initialized_env, "phase3-stop-mid-write")

    with TestClient(sandbox_app) as sandbox_client:
        configured = sandbox_client.post(
            "/test/faults",
            json={"write_delay_ms": 500},
            headers=_OPERATOR,
        )
        assert configured.status_code == 200

    coordinator = ControlCoordinator(settings)

    async def scenario() -> None:
        async with await _sandbox_tools(settings) as tools:
            task = asyncio.create_task(
                run_pending_once(settings, tools=tools, coordinator=coordinator)
            )
            coordinator.tasks.add(task)
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if any(
                    event["event_type"] == "action.dispatch"
                    for event in list_events(settings.db_path, run_id=run_id)
                ):
                    break
                await asyncio.sleep(0.01)
            else:
                raise AssertionError("delayed write was never admitted")

            latch, cancelled = coordinator.request_stop(reason="mid_write_stop")
            assert latch.stop_enabled is True
            assert cancelled >= 1
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(scenario())

    assert count_rows(settings.sandbox_db_path, "deadlines") == 0
    assert count_rows(settings.sandbox_db_path, "drafts") == 0
    detail = get_run_detail(settings, run_id)
    assert detail is not None and detail["state"] == "NEEDS_RECONCILIATION"
    assert any(
        event["event_type"] == "tool.unknown"
        for event in list_events(settings.db_path, run_id=run_id)
    )

    async def reconcile() -> None:
        async with await _sandbox_tools(settings) as tools:
            await recover_stale_runs(settings, tools=tools)

    asyncio.run(reconcile())
    detail = get_run_detail(settings, run_id)
    assert detail is not None and detail["state"] == "STOPPED"

    ok, _, reason = resume(settings)
    assert ok is True
    assert reason == "resumed"
    assert asyncio.run(_run_pending(settings)) == []
    assert count_rows(settings.sandbox_db_path, "deadlines") == 0
    assert count_rows(settings.sandbox_db_path, "drafts") == 0


def test_exact_approval_activation_allows_once(initialized_env):
    settings = Settings.from_env()
    run_id = _queue(settings, initialized_env, "phase3-activation")
    assert asyncio.run(_run_pending(settings)) == [f"{run_id}:cheaper_complete_plan"]
    detail = get_run_detail(settings, run_id)
    assert detail is not None
    draft_action = next(item for item in detail["actions"] if item["type"] == "prepare_switch")
    draft_id = str(draft_action["provider_ref"])

    async def read_draft() -> Any:
        async with await _sandbox_tools(settings) as tools:
            return await tools.get_draft(draft_id)

    draft = asyncio.run(read_draft())
    approval = create_approval(
        settings,
        run_id=run_id,
        draft_id=draft_id,
        draft_revision=draft.revision,
        catalog_version=draft.catalog_version,
        total_minor=draft.total_minor,
        currency="INR",
    )
    ok, action_hash, reason = approve(
        settings, approval_id=approval.id, operator_id="test-operator"
    )
    assert ok is True
    assert reason == "approved"

    async def activate_twice() -> list[Any]:
        async with await _sandbox_tools(settings) as tools:
            coordinator = ControlCoordinator(settings)
            return await asyncio.gather(
                activate_draft(
                    settings,
                    run_id=run_id,
                    draft_id=draft_id,
                    approval_ref=action_hash,
                    tools=tools,
                    coordinator=coordinator,
                ),
                activate_draft(
                    settings,
                    run_id=run_id,
                    draft_id=draft_id,
                    approval_ref=action_hash,
                    tools=tools,
                    coordinator=coordinator,
                ),
                return_exceptions=True,
            )

    results = asyncio.run(activate_twice())
    successes = [item for item in results if not isinstance(item, BaseException)]
    failures = [item for item in results if isinstance(item, BaseException)]
    assert len(successes) == 1
    assert len(failures) == 1
    assert isinstance(failures[0], ActivationDenied)
    assert failures[0].code == "approval_not_approved"
    assert count_rows(settings.sandbox_db_path, "activations") == 1
    assert get_approval(settings, approval.id).status == "CONSUMED"


def test_changed_terms_approval_is_denied(initialized_env):
    settings = Settings.from_env()
    run_id = "run-changed-terms"
    _insert_run(settings, run_id)
    payload = DraftCreate(
        contract_id="contract-demo-broadband-001",
        plan_id="BB-100-12M",
        catalog_version="demo-v1",
        total_minor=660000,
        currency="INR",
        idempotency_key="draft:changed-terms",
        reason_code="test_terms",
    )

    async def prepare() -> Any:
        async with await _sandbox_tools(settings) as tools:
            return await tools.prepare_switch(payload)

    draft = asyncio.run(prepare())
    approval = create_approval(
        settings,
        run_id=run_id,
        draft_id=draft.draft_id,
        draft_revision=draft.revision,
        catalog_version=draft.catalog_version,
        total_minor=1,
        currency="INR",
    )
    ok, action_hash, _ = approve(
        settings, approval_id=approval.id, operator_id="test-operator"
    )
    assert ok is True

    async def activate() -> BaseException:
        async with await _sandbox_tools(settings) as tools:
            with pytest.raises(ActivationDenied) as denied:
                await activate_draft(
                    settings,
                    run_id=run_id,
                    draft_id=draft.draft_id,
                    approval_ref=action_hash,
                    tools=tools,
                )
            return denied.value

    denied = asyncio.run(activate())
    assert denied.code == "approval_terms_changed"  # type: ignore[attr-defined]
    assert get_approval(settings, approval.id).status == "STALE"
    assert count_rows(settings.sandbox_db_path, "activations") == 0


def test_stop_invalidates_approved_activation(initialized_env):
    settings = Settings.from_env()
    run_id = "run-stopped-approval"
    _insert_run(settings, run_id)
    payload = DraftCreate(
        contract_id="contract-demo-broadband-001",
        plan_id="BB-100-12M",
        catalog_version="demo-v1",
        total_minor=660000,
        currency="INR",
        idempotency_key="draft:stopped-approval",
        reason_code="test_stop",
    )

    async def prepare() -> Any:
        async with await _sandbox_tools(settings) as tools:
            return await tools.prepare_switch(payload)

    draft = asyncio.run(prepare())
    approval = create_approval(
        settings,
        run_id=run_id,
        draft_id=draft.draft_id,
        draft_revision=draft.revision,
        catalog_version=draft.catalog_version,
        total_minor=draft.total_minor,
        currency="INR",
    )
    ok, action_hash, _ = approve(
        settings, approval_id=approval.id, operator_id="test-operator"
    )
    assert ok is True
    request_stop(settings, reason="before_activation")

    async def activate() -> BaseException:
        async with await _sandbox_tools(settings) as tools:
            with pytest.raises(ActivationDenied) as denied:
                await activate_draft(
                    settings,
                    run_id=run_id,
                    draft_id=draft.draft_id,
                    approval_ref=action_hash,
                    tools=tools,
                )
            return denied.value

    denied = asyncio.run(activate())
    assert denied.code == "stop_latch_active"  # type: ignore[attr-defined]
    assert count_rows(settings.sandbox_db_path, "activations") == 0


def test_phase3_api_control_events_export_require_operator(initialized_env):
    settings = Settings.from_env()
    emit(
        settings.db_path,
        run_id="run-api-audit",
        event_type="audit.api",
        payload={"detail": "contact user@example.com token=supersecretvalue"},
    )

    with TestClient(app) as client:
        assert client.get("/v1/control/status").status_code == 401
        status = client.get("/v1/control/status", headers=_OPERATOR)
        assert status.status_code == 200
        assert status.json()["stop_enabled"] is False

        stopped = client.post("/v1/control/stop", headers=_OPERATOR)
        assert stopped.status_code == 200
        assert stopped.json()["stop_enabled"] is True
        assert stopped.json()["stop_epoch"] == read_latch(settings).stop_epoch

        assert client.get("/v1/runs/run-api-audit/events").status_code == 401
        events = client.get(
            "/v1/runs/run-api-audit/events", headers=_OPERATOR
        ).json()
        assert any(event["event_type"] == "audit.api" for event in events)
        assert any(
            event["event_type"] == "stop.requested"
            for event in list_events(settings.db_path)
        )

        assert client.get("/v1/runs/run-api-audit/export").status_code == 401
        exported = client.get(
            "/v1/runs/run-api-audit/export", headers=_OPERATOR
        ).text
        assert "user@example.com" not in exported
        assert "supersecretvalue" not in exported

        resumed = client.post("/v1/control/resume", headers=_OPERATOR)
        assert resumed.status_code == 200
        assert resumed.json()["resumed"] is True


def test_api_stop_cancels_worker_and_resume_restarts_it(initialized_env, monkeypatch):
    monkeypatch.setenv("TEST_FAULTS", "true")
    settings = Settings.from_env()

    def tools_factory(current: Settings) -> SandboxToolDispatcher:
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=sandbox_app),
            base_url=current.sandbox_base_url,
            trust_env=False,
        )
        return SandboxToolDispatcher(current, client=client)

    monkeypatch.setattr(app.state, "tools_factory", tools_factory, raising=False)
    with TestClient(sandbox_app) as sandbox_client:
        assert (
            sandbox_client.post(
                "/test/faults", json={"write_delay_ms": 600}, headers=_OPERATOR
            ).status_code
            == 200
        )

    with TestClient(app) as client:
        first = client.post(
            "/intake",
            json={
                "source_id": "phase3-api-stop-first",
                "source_type": "text",
                "text": initialized_env.normal_notice.read_text(encoding="utf-8"),
            },
        )
        assert first.status_code == 200
        first_run = first.json()["run_id"]
        assert first_run is not None

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            events = client.get(
                f"/v1/runs/{first_run}/events", headers=_OPERATOR
            ).json()
            if any(event["event_type"] == "action.dispatch" for event in events):
                break
            time.sleep(0.02)
        else:
            raise AssertionError("API worker never admitted the delayed write")

        stopped = client.post("/v1/control/stop", headers=_OPERATOR)
        assert stopped.status_code == 200
        assert stopped.json()["cancelled_tasks"] >= 1

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            detail = client.get(f"/runs/{first_run}").json()
            if detail.get("state") == "NEEDS_RECONCILIATION":
                break
            time.sleep(0.02)
        else:
            raise AssertionError(f"run did not enter reconciliation: {detail}")

        assert count_rows(settings.sandbox_db_path, "deadlines") == 0
        assert count_rows(settings.sandbox_db_path, "drafts") == 0

        async def reconcile() -> None:
            async with await _sandbox_tools(settings) as tools:
                await recover_stale_runs(settings, tools=tools)

        asyncio.run(reconcile())
        assert client.get(f"/runs/{first_run}").json()["state"] == "STOPPED"

        resumed = client.post("/v1/control/resume", headers=_OPERATOR)
        assert resumed.status_code == 200
        assert resumed.json()["resumed"] is True

        second = client.post(
            "/intake",
            json={
                "source_id": "phase3-api-stop-second",
                "source_type": "text",
                "text": initialized_env.normal_notice.read_text(encoding="utf-8").replace(
                    "Hello,", "Greetings,"
                ),
            },
        )
        assert second.status_code == 200, second.text
        assert second.json()["status"] == "VERIFIED", second.json()
        second_run = second.json()["run_id"]
        assert second_run is not None
        assert second_run != first_run

        deadline = time.monotonic() + 8.0
        detail: dict[str, Any] = {}
        while time.monotonic() < deadline:
            detail = client.get(f"/runs/{second_run}").json()
            if detail.get("state") in {"PREPARED", "FAILED", "BLOCKED", "NEEDS_REVIEW"}:
                break
            time.sleep(0.05)
        # The recovered idempotency key belongs to the cancelled run, so a replay
        # fails closed instead of issuing a second sandbox write.
        assert detail.get("state") == "NEEDS_REVIEW"
        assert detail.get("outcome") == "action_intent_conflict"
        assert count_rows(settings.sandbox_db_path, "deadlines") == 0
        assert count_rows(settings.sandbox_db_path, "drafts") == 0


def test_sandbox_fault_controls_require_operator(initialized_env, monkeypatch):
    monkeypatch.setenv("TEST_FAULTS", "true")
    client = TestClient(sandbox_app)

    assert client.get("/test/faults").status_code == 401
    assert client.get("/test/faults", headers=_OPERATOR).status_code == 200
    assert (
        client.post("/test/faults", json={"write_delay_ms": 10}).status_code == 401
    )
    configured = client.post(
        "/test/faults", json={"write_delay_ms": 10}, headers=_OPERATOR
    )
    assert configured.status_code == 200
    assert configured.json()["write_delay_ms"] == 10

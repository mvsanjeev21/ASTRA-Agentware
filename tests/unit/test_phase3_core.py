from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from lifeops.approvals import (
    action_hash_for_terms,
    approve,
    create_approval,
    get_approval,
    validate_for_activation,
)
from lifeops.audit import emit, export_jsonl, list_events, safe_payload
from lifeops.config import Settings
from lifeops.control import (
    AdmissionDenied,
    ControlCoordinator,
    TaskRegistry,
    assert_admission,
    control_state,
    read_latch,
    request_stop,
    resume,
)
from lifeops.db import session
from lifeops.recovery import has_stale_runs, recover_stale_runs
from lifeops.tools import SandboxToolError


TERMS = {
    "run_id": "run-phase3",
    "draft_id": "draft-phase3",
    "draft_revision": 1,
    "catalog_version": "demo-v1",
    "total_minor": 660000,
    "currency": "INR",
}


def _insert_run(settings: Settings, *, state: str = "QUEUED", lease: str | None = None) -> None:
    with session(settings.db_path) as connection:
        connection.execute(
            """
            INSERT OR IGNORE INTO runs(
                id, state, outcome, revision, step_count, lease, lease_expires_at,
                stop_epoch, created_at, updated_at
            ) VALUES (?, ?, NULL, 0, 0, ?, NULL, 0, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
            """,
            (TERMS["run_id"], state, lease),
        )


def _approval(settings: Settings, *, clock: Any | None = None) -> Any:
    return create_approval(settings, **TERMS, clock=clock)


def test_stop_epoch_invalidates_approvals_and_blocks_admission(initialized_env):
    settings = Settings.from_env()
    _insert_run(settings)
    approval = _approval(settings)
    before = read_latch(settings).stop_epoch

    latch = request_stop(settings, reason="unit_stop")
    after = read_latch(settings)

    assert latch.stop_enabled is True
    assert after.stop_epoch == before + 1
    assert get_approval(settings, approval.id).status == "STALE"
    with pytest.raises(AdmissionDenied) as denied:
        assert_admission(settings, before)
    assert denied.value.reason_code == "stop_latch_active"
    assert any(
        event["event_type"] == "stop.requested"
        for event in list_events(settings.db_path)
    )

    ok, resumed, reason = resume(settings)
    assert ok is True
    assert reason == "resumed"
    assert resumed.stop_enabled is False


def test_resume_is_denied_while_work_is_pending(initialized_env):
    settings = Settings.from_env()
    _insert_run(settings, state="EXECUTING", lease="lease-1")
    request_stop(settings)

    ok, latch, reason = resume(settings)

    assert ok is False
    assert reason == "unsafe_to_resume"
    assert latch.stop_enabled is True
    assert control_state(settings).can_resume is False


def test_task_registry_cancels_live_tasks():
    registry = TaskRegistry()

    async def wait_forever() -> None:
        await asyncio.Event().wait()

    async def scenario() -> None:
        task = asyncio.create_task(wait_forever())
        registry.add(task)
        assert registry.count() == 1
        assert registry.cancel_all() == 1
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(scenario())


def test_coordinator_tracks_in_flight_admission(initialized_env):
    settings = Settings.from_env()
    coordinator = ControlCoordinator(settings)
    coordinator.check_admission(read_latch(settings).stop_epoch)
    assert coordinator.in_flight == 1
    coordinator.finish_dispatch()
    assert coordinator.in_flight == 0


def test_audit_allowlists_and_redacts_before_export(initialized_env):
    settings = Settings.from_env()
    emit(
        settings.db_path,
        run_id="run-phase3",
        event_type="audit.test",
        payload={
            "detail": "contact user@example.com token=supersecretvalue",
            "authorization": "Bearer abcdefghijkl",
            "token": "do-not-store",
            "run_id": "run-phase3",
        },
    )

    safe = safe_payload(
        {
            "detail": "contact user@example.com token=supersecretvalue",
            "token": "do-not-store",
        }
    )
    assert "token" not in safe
    assert "[redacted-email]" in safe["detail"]
    assert "[redacted-secret]" in safe["detail"]

    exported = export_jsonl(settings.db_path, "run-phase3")
    assert "run-phase3" in exported
    assert "user@example.com" not in exported
    assert "supersecretvalue" not in exported
    assert "Bearer abcdefghijkl" not in exported


def test_approval_expires_and_consumption_is_single_use(initialized_env):
    settings = Settings.from_env()
    _insert_run(settings)
    fixed = datetime(2026, 1, 1, tzinfo=timezone.utc)
    approval = create_approval(settings, **TERMS, clock=lambda: fixed)
    expected = action_hash_for_terms(**TERMS, stop_epoch=approval.stop_epoch)
    assert approval.action_hash == expected

    ok, action_hash, reason = approve(
        settings, approval_id=approval.id, operator_id="operator", clock=lambda: fixed
    )
    assert ok is True
    assert action_hash == expected
    assert reason == "approved"

    consumed, reason = validate_for_activation(
        settings,
        approval_ref=expected,
        run_id=TERMS["run_id"],
        action_id="act-1",
        clock=lambda: fixed + timedelta(seconds=1),
    )
    again, second_reason = validate_for_activation(
        settings,
        approval_ref=expected,
        run_id=TERMS["run_id"],
        action_id="act-2",
        clock=lambda: fixed + timedelta(seconds=1),
    )
    assert consumed is True
    assert reason == "consumed"
    assert again is False
    assert second_reason == "approval_not_approved"


def test_approval_denied_after_expiry(initialized_env):
    settings = Settings.from_env()
    _insert_run(settings)
    fixed = datetime(2026, 1, 1, tzinfo=timezone.utc)
    approval = create_approval(settings, **TERMS, clock=lambda: fixed)
    approve(
        settings, approval_id=approval.id, operator_id="operator", clock=lambda: fixed
    )

    ok, reason = validate_for_activation(
        settings,
        approval_ref=approval.action_hash,
        run_id=TERMS["run_id"],
        action_id="act-late",
        clock=lambda: fixed + timedelta(minutes=6),
    )

    assert ok is False
    assert reason == "approval_expired"
    assert get_approval(settings, approval.id).status == "EXPIRED"


async def test_startup_recovery_marks_unknown_without_repeated_effects(initialized_env):
    settings = Settings.from_env()
    _insert_run(settings, state="EXECUTING", lease="lease-1")
    with session(settings.db_path) as connection:
        connection.execute(
            """
            INSERT INTO actions(
                id, run_id, type, canonical_args_hash, idempotency_key,
                state, attempts, provider_ref, result_json, created_at
            ) VALUES (?, ?, ?, ?, ?, 'DISPATCHED', 1, NULL, NULL, '2026-01-01T00:00:00Z')
            """,
            (
                "act-recover",
                TERMS["run_id"],
                "create_deadline",
                "a" * 64,
                "deadline:recover",
            ),
        )

    class ReadOnlyTools:
        def __init__(self) -> None:
            self.writes = 0

        async def get_action_by_key(self, key: str) -> dict[str, Any]:
            raise SandboxToolError("not_found", "action not found", 404)

    tools = ReadOnlyTools()
    assert has_stale_runs(settings) is True
    summaries = await recover_stale_runs(settings, tools=tools)

    assert summaries == [f"{TERMS['run_id']}:recovered_no_new_effects"]
    assert tools.writes == 0
    assert has_stale_runs(settings) is False
    with session(settings.db_path) as connection:
        run = connection.execute(
            "SELECT state, outcome FROM runs WHERE id = ?", (TERMS["run_id"],)
        ).fetchone()
        action = connection.execute(
            "SELECT state FROM actions WHERE id = ?", ("act-recover",)
        ).fetchone()
    assert run["state"] == "STOPPED"
    assert run["outcome"] == "recovered_no_new_effects"
    assert action["state"] == "FAILED"

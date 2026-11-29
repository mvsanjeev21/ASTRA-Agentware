from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any

from lifeops.audit import insert_event
from lifeops.config import Settings
from lifeops.control import PENDING_STATES
from lifeops.db import session
from lifeops.schemas import ActionType
from lifeops.timeutil import utc_now_iso
from lifeops.tools import SandboxToolError


WRITE_TYPES = frozenset(
    {
        ActionType.CREATE_DEADLINE.value,
        ActionType.PREPARE_SWITCH.value,
        ActionType.ACTIVATE_DRAFT.value,
    }
)
UNRESOLVED_STATES = frozenset({"PLANNED", "DISPATCHED", "UNKNOWN", "FAILED", "CONFLICT", "MISMATCH"})


@dataclass(frozen=True)
class ReconciliationResult:
    action_id: str
    status: str
    resource_id: str | None
    reason_code: str


def _json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def mark_action_unknown(
    settings: Settings,
    *,
    run_id: str,
    action_id: str,
    reason_code: str,
    correlation_id: str | None = None,
) -> None:
    now = utc_now_iso()
    with session(settings.db_path) as connection:
        connection.execute(
            """
            UPDATE actions SET state = 'UNKNOWN', result_json = ?
            WHERE id = ? AND state NOT IN ('VERIFIED', 'QUARANTINED')
            """,
            (
                _json({"resource_id": None, "verification": "unknown", "error_code": reason_code}),
                action_id,
            ),
        )
        insert_event(
            connection,
            run_id=run_id,
            action_id=action_id,
            event_type="action.unknown",
            payload={"result_status": "unknown", "error_code": reason_code},
            correlation_id=correlation_id,
            timestamp=now,
        )


async def reconcile_action(
    settings: Settings,
    *,
    run_id: str,
    action: dict[str, Any],
    tools: Any,
    correlation_id: str | None = None,
) -> ReconciliationResult:
    """Reconcile one possibly committed effect using read-only sandbox lookups."""

    action_id = str(action["id"])
    action_type = str(action["type"])
    key = str(action["idempotency_key"])
    digest = str(action["canonical_args_hash"])
    provider_ref = action["provider_ref"]

    try:
        by_key = await tools.get_action_by_key(key)
    except SandboxToolError as exc:
        if exc.status_code == 404:
            return _finish(
                settings,
                run_id=run_id,
                action_id=action_id,
                action_type=action_type,
                status="no_effect",
                resource_id=None,
                reason_code="no_sandbox_resource",
                correlation_id=correlation_id,
            )
        return _finish(
            settings,
            run_id=run_id,
            action_id=action_id,
            action_type=action_type,
            status="unknown",
            resource_id=str(provider_ref) if provider_ref else None,
            reason_code=f"lookup_{exc.code}",
            correlation_id=correlation_id,
        )

    matches = by_key.get("matches", []) if isinstance(by_key, dict) else []
    if len(matches) != 1:
        return _finish(
            settings,
            run_id=run_id,
            action_id=action_id,
            action_type=action_type,
            status="unknown",
            resource_id=str(provider_ref) if provider_ref else None,
            reason_code="ambiguous_action_key",
            correlation_id=correlation_id,
        )

    resource_id = str(matches[0].get("resource_id") or "")
    if not resource_id or (provider_ref and str(provider_ref) != resource_id):
        return _finish(
            settings,
            run_id=run_id,
            action_id=action_id,
            action_type=action_type,
            status="unknown",
            resource_id=resource_id or None,
            reason_code="provider_ref_mismatch",
            correlation_id=correlation_id,
        )

    try:
        if action_type == ActionType.CREATE_DEADLINE.value:
            record = await tools.get_deadline(resource_id)
        elif action_type == ActionType.PREPARE_SWITCH.value:
            record = await tools.get_draft(resource_id)
        elif action_type == ActionType.ACTIVATE_DRAFT.value:
            record = await tools.get_activation_by_key(key)
        else:
            return _finish(
                settings,
                run_id=run_id,
                action_id=action_id,
                action_type=action_type,
                status="unknown",
                resource_id=resource_id,
                reason_code="unsupported_recovery_action",
                correlation_id=correlation_id,
            )
    except SandboxToolError as exc:
        status = "unknown" if exc.status_code != 404 else "no_effect"
        return _finish(
            settings,
            run_id=run_id,
            action_id=action_id,
            action_type=action_type,
            status=status,
            resource_id=resource_id,
            reason_code=f"readback_{exc.code}",
            correlation_id=correlation_id,
        )

    verified = getattr(record, "payload_sha256", None) == digest
    return _finish(
        settings,
        run_id=run_id,
        action_id=action_id,
        action_type=action_type,
        status="verified" if verified else "mismatch",
        resource_id=resource_id,
        reason_code="reconciled" if verified else "readback_mismatch",
        correlation_id=correlation_id,
    )


def _finish(
    settings: Settings,
    *,
    run_id: str,
    action_id: str,
    action_type: str,
    status: str,
    resource_id: str | None,
    reason_code: str,
    correlation_id: str | None,
) -> ReconciliationResult:
    state = {
        "verified": "VERIFIED",
        "no_effect": "FAILED",
        "mismatch": "QUARANTINED",
        "unknown": "UNKNOWN",
    }.get(status, "UNKNOWN")
    with session(settings.db_path) as connection:
        connection.execute(
            """
            UPDATE actions
            SET state = ?, provider_ref = COALESCE(?, provider_ref), result_json = ?
            WHERE id = ?
            """,
            (
                state,
                resource_id,
                _json(
                    {
                        "resource_id": resource_id,
                        "verification": status,
                        "recovery_reason": reason_code,
                    }
                ),
                action_id,
            ),
        )
        insert_event(
            connection,
            run_id=run_id,
            action_id=action_id,
            event_type="action.reconciled",
            payload={
                "action_type": action_type,
                "result_status": status,
                "resource_id": resource_id,
                "recovery_action": "read_only_lookup",
                "policy_reason": reason_code,
            },
            correlation_id=correlation_id,
        )
    return ReconciliationResult(action_id, status, resource_id, reason_code)


async def reconcile_run(
    settings: Settings,
    *,
    run_id: str,
    tools: Any,
    correlation_id: str | None = None,
) -> list[ReconciliationResult]:
    with session(settings.db_path) as connection:
        rows = connection.execute(
            "SELECT * FROM actions WHERE run_id = ? ORDER BY created_at, rowid", (run_id,)
        ).fetchall()
    results: list[ReconciliationResult] = []
    for row in rows:
        if str(row["type"]) not in WRITE_TYPES or str(row["state"]) not in UNRESOLVED_STATES:
            continue
        results.append(
            await reconcile_action(
                settings,
                run_id=run_id,
                action=dict(row),
                tools=tools,
                correlation_id=correlation_id,
            )
        )
    summary = {
        "results": [
            {
                "action_id": item.action_id,
                "status": item.status,
                "resource_id": item.resource_id,
                "reason_code": item.reason_code,
            }
            for item in results
        ],
        "updated_at": utc_now_iso(),
    }
    with session(settings.db_path) as connection:
        connection.execute(
            "UPDATE runs SET reconciliation_json = ?, updated_at = ? WHERE id = ?",
            (_json(summary), utc_now_iso(), run_id),
        )
        insert_event(
            connection,
            run_id=run_id,
            event_type="run.reconciled",
            payload={
                "outcome": "unknown" if any(item.status == "unknown" for item in results) else "verified",
                "recovery_action": "startup_recovery",
                "detail": f"actions={len(results)}",
            },
            correlation_id=correlation_id,
        )
    return results


def _write_recovery_state(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    state: str,
    outcome: str,
    timestamp: str,
) -> None:
    row = connection.execute(
        "SELECT revision, checkpoint_json FROM runs WHERE id = ?", (run_id,)
    ).fetchone()
    if row is None:
        return
    checkpoint = json.loads(row["checkpoint_json"] or "{}")
    checkpoint.setdefault("history", [])
    checkpoint.setdefault("tool_calls", 0)
    checkpoint.setdefault("actions", [])
    checkpoint["history"].append(
        {"state": state, "at": timestamp, "detail": outcome}
    )
    connection.execute(
        """
        UPDATE runs SET state = ?, outcome = ?, revision = revision + 1,
            step_count = step_count + 1, lease = NULL, lease_expires_at = NULL,
            checkpoint_json = ?, updated_at = ?
        WHERE id = ? AND state = 'NEEDS_RECONCILIATION'
        """,
        (state, outcome, _json(checkpoint), timestamp, run_id),
    )


def has_stale_runs(settings: Settings) -> bool:
    if not settings.db_path.exists():
        return False
    with session(settings.db_path) as connection:
        placeholders = ", ".join("?" for _ in PENDING_STATES)
        row = connection.execute(
            f"""
            SELECT 1 AS found FROM runs
            WHERE state IN ({placeholders}) AND lease IS NOT NULL
            LIMIT 1
            """,
            tuple(PENDING_STATES),
        ).fetchone()
    return row is not None


async def recover_stale_runs(
    settings: Settings,
    *,
    tools: Any,
    correlation_id: str | None = None,
) -> list[str]:
    """Reconcile interrupted runs read-only. Never re-dispatches a write."""

    with session(settings.db_path) as connection:
        placeholders = ", ".join("?" for _ in PENDING_STATES)
        rows = connection.execute(
            f"""
            SELECT id, state, revision, checkpoint_json, step_count
            FROM runs
            WHERE state IN ({placeholders}) AND lease IS NOT NULL
            ORDER BY created_at, id
            """,
            tuple(PENDING_STATES),
        ).fetchall()
        now = utc_now_iso()
        for row in rows:
            checkpoint = json.loads(row["checkpoint_json"] or "{}")
            checkpoint.setdefault("history", [])
            checkpoint.setdefault("tool_calls", 0)
            checkpoint.setdefault("actions", [])
            checkpoint["history"].append(
                {"state": "NEEDS_RECONCILIATION", "at": now, "detail": "startup_recovery"}
            )
            cursor = connection.execute(
                """
                UPDATE runs SET state = 'NEEDS_RECONCILIATION', outcome = 'recovery_started',
                    revision = revision + 1, step_count = step_count + 1,
                    checkpoint_json = ?, updated_at = ?
                WHERE id = ? AND revision = ?
                """,
                (_json(checkpoint), now, row["id"], row["revision"]),
            )
            if cursor.rowcount:
                insert_event(
                    connection,
                    run_id=str(row["id"]),
                    event_type="run.recovery_started",
                    payload={"state_after": "NEEDS_RECONCILIATION", "recovery_action": "startup_recovery"},
                    correlation_id=correlation_id,
                    timestamp=now,
                )

    summaries: list[str] = []
    for row in rows:
        run_id = str(row["id"])
        results = await reconcile_run(settings, run_id=run_id, tools=tools, correlation_id=correlation_id)
        unresolved = any(item.status == "unknown" or item.status == "mismatch" for item in results)
        final_state = "NEEDS_RECONCILIATION" if unresolved else "STOPPED"
        final_outcome = "reconciliation_required" if unresolved else "recovered_no_new_effects"
        now = utc_now_iso()
        with session(settings.db_path) as connection:
            _write_recovery_state(
                connection,
                run_id=run_id,
                state=final_state,
                outcome=final_outcome,
                timestamp=now,
            )
            insert_event(
                connection,
                run_id=run_id,
                event_type="run.recovery_finished",
                payload={
                    "state_after": final_state,
                    "outcome": final_outcome,
                    "recovery_action": "startup_recovery",
                },
                correlation_id=correlation_id,
                timestamp=now,
            )
        summaries.append(f"{run_id}:{final_outcome}")
    return summaries

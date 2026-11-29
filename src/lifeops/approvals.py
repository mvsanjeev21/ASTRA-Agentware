from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Callable

from lifeops.audit import insert_event
from lifeops.config import Settings
from lifeops.control import read_latch
from lifeops.db import session
from lifeops.schemas import ApprovalRecord, canonical_dict_sha256
from lifeops.timeutil import utc_now_iso


Clock = Callable[[], datetime]


def _iso(current: datetime) -> str:
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def action_hash_for_terms(
    *,
    run_id: str,
    draft_id: str,
    draft_revision: int,
    catalog_version: str,
    total_minor: int,
    currency: str,
    stop_epoch: int,
) -> str:
    return canonical_dict_sha256(
        {
            "run_id": run_id,
            "draft_id": draft_id,
            "draft_revision": draft_revision,
            "catalog_version": catalog_version,
            "total_minor": total_minor,
            "currency": currency,
            "stop_epoch": stop_epoch,
        }
    )


def create_approval(
    settings: Settings,
    *,
    run_id: str,
    draft_id: str,
    draft_revision: int,
    catalog_version: str,
    total_minor: int,
    currency: str,
    correlation_id: str | None = None,
    clock: Clock | None = None,
) -> ApprovalRecord:
    now = (clock or (lambda: datetime.now(timezone.utc)))()
    latch = read_latch(settings)
    if latch.stop_enabled:
        raise ValueError("stop_latch_active")
    digest = action_hash_for_terms(
        run_id=run_id,
        draft_id=draft_id,
        draft_revision=draft_revision,
        catalog_version=catalog_version,
        total_minor=total_minor,
        currency=currency,
        stop_epoch=latch.stop_epoch,
    )
    approval_id = "apr_" + digest[:32]
    expiry = _iso(now + timedelta(seconds=settings.approval_ttl_seconds))
    with session(settings.db_path) as connection:
        existing = connection.execute(
            "SELECT * FROM approvals WHERE id = ?", (approval_id,)
        ).fetchone()
        refreshable = existing is None or str(existing["status"]) in {
            "STALE",
            "EXPIRED",
            "DECLINED",
        }
        if refreshable:
            terms = json.dumps(
                {
                    "run_id": run_id,
                    "draft_id": draft_id,
                    "draft_revision": draft_revision,
                    "catalog_version": catalog_version,
                    "total_minor": total_minor,
                    "currency": currency,
                    "stop_epoch": latch.stop_epoch,
                },
                sort_keys=True,
                separators=(",", ":"),
            )
            if existing is None:
                connection.execute(
                    """
                    INSERT INTO approvals(
                        id, action_hash, run_id, stop_epoch, expiry_at, status,
                        operator_id, terms_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'PENDING_APPROVAL', NULL, ?, ?)
                    """,
                    (
                        approval_id,
                        digest,
                        run_id,
                        latch.stop_epoch,
                        expiry,
                        terms,
                        _iso(now),
                    ),
                )
            else:
                connection.execute(
                    """
                    UPDATE approvals
                    SET action_hash = ?, run_id = ?, stop_epoch = ?, expiry_at = ?,
                        status = 'PENDING_APPROVAL', operator_id = NULL,
                        terms_json = ?, consumed_action_id = NULL, created_at = ?
                    WHERE id = ?
                    """,
                    (
                        digest,
                        run_id,
                        latch.stop_epoch,
                        expiry,
                        terms,
                        _iso(now),
                        approval_id,
                    ),
                )
        row = connection.execute(
            "SELECT * FROM approvals WHERE id = ?", (approval_id,)
        ).fetchone()
        insert_event(
            connection,
            run_id=run_id,
            event_type="approval.created",
            payload={
                "approval_ref": digest,
                "expiry_at": expiry,
                "approval_state": "PENDING_APPROVAL",
                "stop_epoch": latch.stop_epoch,
            },
            correlation_id=correlation_id,
            timestamp=_iso(now),
        )
    return ApprovalRecord.model_validate(dict(row))


def get_approval(settings: Settings, approval_id: str) -> ApprovalRecord | None:
    with session(settings.db_path) as connection:
        row = connection.execute(
            """
            SELECT * FROM approvals
            WHERE id = ? OR action_hash = ?
            ORDER BY CASE WHEN id = ? THEN 0 ELSE 1 END
            LIMIT 1
            """,
            (approval_id, approval_id, approval_id),
        ).fetchone()
    return ApprovalRecord.model_validate(dict(row)) if row is not None else None


def approve(
    settings: Settings,
    *,
    approval_id: str,
    operator_id: str,
    correlation_id: str | None = None,
    clock: Clock | None = None,
) -> tuple[bool, str, str]:
    """Approve exact terms or atomically invalidate a stale/expired request."""

    now_dt = (clock or (lambda: datetime.now(timezone.utc)))()
    now = _iso(now_dt)
    latch = read_latch(settings)
    with session(settings.db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT * FROM approvals WHERE id = ?", (approval_id,)
        ).fetchone()
        if row is None:
            return False, "", "approval_not_found"
        if str(row["status"]) != "PENDING_APPROVAL":
            return False, "", "approval_not_pending"
        reason = ""
        if latch.stop_enabled:
            reason = "stop_latch_active"
        elif int(row["stop_epoch"]) != latch.stop_epoch:
            reason = "stop_epoch_changed"
        elif _parse(str(row["expiry_at"])) <= now_dt:
            reason = "approval_expired"
        if reason:
            connection.execute(
                "UPDATE approvals SET status = 'STALE' WHERE id = ? AND status = 'PENDING_APPROVAL'",
                (approval_id,),
            )
            insert_event(
                connection,
                run_id=str(row["run_id"]),
                event_type="approval.denied",
                payload={
                    "approval_ref": str(row["action_hash"]),
                    "approval_state": "STALE",
                    "error_code": reason,
                },
                correlation_id=correlation_id,
                timestamp=now,
            )
            return False, "", reason
        cursor = connection.execute(
            """
            UPDATE approvals SET status = 'APPROVED', operator_id = ?
            WHERE id = ? AND status = 'PENDING_APPROVAL' AND stop_epoch = ?
            """,
            (operator_id[:128], approval_id, latch.stop_epoch),
        )
        if cursor.rowcount != 1:
            return False, "", "approval_race"
        insert_event(
            connection,
            run_id=str(row["run_id"]),
            event_type="approval.approved",
            payload={
                "approval_ref": str(row["action_hash"]),
                "approval_state": "APPROVED",
                "stop_epoch": latch.stop_epoch,
                "decision": "allowlisted_action",
            },
            correlation_id=correlation_id,
            timestamp=now,
        )
    return True, str(row["action_hash"]), "approved"


def invalidate_approval(
    settings: Settings,
    *,
    approval_id: str,
    reason: str,
    status: str = "STALE",
    correlation_id: str | None = None,
) -> None:
    now = utc_now_iso()
    with session(settings.db_path) as connection:
        row = connection.execute(
            "SELECT run_id, action_hash FROM approvals WHERE id = ?", (approval_id,)
        ).fetchone()
        if row is None:
            return
        connection.execute(
            "UPDATE approvals SET status = ? WHERE id = ? AND status NOT IN ('CONSUMED')",
            (status, approval_id),
        )
        insert_event(
            connection,
            run_id=str(row["run_id"]),
            event_type="approval.denied",
            payload={
                "approval_ref": str(row["action_hash"]),
                "approval_state": status,
                "error_code": reason[:128],
            },
            correlation_id=correlation_id,
            timestamp=now,
        )


def decline(
    settings: Settings,
    *,
    approval_id: str,
    correlation_id: str | None = None,
) -> tuple[bool, str]:
    with session(settings.db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT * FROM approvals WHERE id = ?", (approval_id,)
        ).fetchone()
        if row is None:
            return False, "approval_not_found"
        if str(row["status"]) != "PENDING_APPROVAL":
            return False, "approval_not_pending"
        connection.execute(
            "UPDATE approvals SET status = 'DECLINED' WHERE id = ? AND status = 'PENDING_APPROVAL'",
            (approval_id,),
        )
        insert_event(
            connection,
            run_id=str(row["run_id"]),
            event_type="approval.declined",
            payload={
                "approval_ref": str(row["action_hash"]),
                "approval_state": "DECLINED",
            },
            correlation_id=correlation_id,
        )
    return True, "declined"


def validate_for_activation(
    settings: Settings,
    *,
    approval_ref: str,
    run_id: str,
    action_id: str,
    correlation_id: str | None = None,
    clock: Clock | None = None,
) -> tuple[bool, str]:
    """Atomically consume an approved, current, exact approval for one action."""

    now_dt = (clock or (lambda: datetime.now(timezone.utc)))()
    latch = read_latch(settings)
    with session(settings.db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT * FROM approvals WHERE action_hash = ?", (approval_ref,)
        ).fetchone()
        if row is None:
            return False, "approval_not_found"
        if str(row["run_id"]) != run_id:
            return False, "approval_run_mismatch"
        if str(row["status"]) != "APPROVED":
            return False, "approval_not_approved"
        if latch.stop_enabled:
            return False, "stop_latch_active"
        if int(row["stop_epoch"]) != latch.stop_epoch:
            return False, "stop_epoch_changed"
        if _parse(str(row["expiry_at"])) <= now_dt:
            connection.execute(
                "UPDATE approvals SET status = 'EXPIRED' WHERE id = ? AND status = 'APPROVED'",
                (row["id"],),
            )
            return False, "approval_expired"
        cursor = connection.execute(
            """
            UPDATE approvals SET status = 'CONSUMED', consumed_action_id = ?
            WHERE id = ? AND status = 'APPROVED'
            """,
            (action_id, row["id"]),
        )
        if cursor.rowcount != 1:
            return False, "approval_race"
        insert_event(
            connection,
            run_id=run_id,
            action_id=action_id,
            event_type="approval.consumed",
            payload={
                "approval_ref": approval_ref,
                "approval_state": "CONSUMED",
                "decision": "allowlisted_action",
            },
            correlation_id=correlation_id,
        )
    return True, "consumed"

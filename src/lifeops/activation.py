from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass
from typing import Any

from lifeops.approvals import (
    action_hash_for_terms,
    get_approval,
    invalidate_approval,
    validate_for_activation,
)
from lifeops.audit import emit, insert_event
from lifeops.config import Settings
from lifeops.control import AdmissionDenied, ControlCoordinator, read_latch
from lifeops.db import session
from lifeops.policy import PolicyContext, authorize
from lifeops.schemas import (
    ActionProposal,
    ActionType,
    ActivationCreate,
    ActivationRecord,
    ApprovalRecord,
    DraftRecord,
    canonical_sha256,
)
from lifeops.timeutil import utc_now_iso
from lifeops.tools import SandboxToolDispatcher


class ActivationDenied(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ActivationResult:
    action_id: str
    activation_id: str
    state: str
    outcome: str


def _terms(approval: ApprovalRecord) -> dict[str, Any]:
    if not approval.terms_json:
        return {}
    try:
        value = json.loads(approval.terms_json)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _action_id(run_id: str, approval_ref: str) -> str:
    seed = f"{run_id}:{ActionType.ACTIVATE_DRAFT.value}:{approval_ref}"
    return "act_" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:32]


def _idempotency_key(approval_ref: str, draft_id: str) -> str:
    return f"activation:{approval_ref[:32]}:{draft_id}"


def _policy_context(*, run_id: str, approval_ref: str | None = None) -> PolicyContext:
    return PolicyContext(
        run_id=run_id,
        verified=True,
        sandbox_origin_allowed=True,
        steps_remaining=1,
        tool_calls_remaining=2,
        resource_scope="activation",
        approval_valid=bool(approval_ref),
        approval_ref=approval_ref,
    )


def _check_policy(
    settings: Settings,
    *,
    run_id: str,
    action_type: ActionType,
    reason_code: str,
    payload_sha256: str,
    approval_ref: str | None,
    evidence_refs: tuple[str, ...],
    correlation_id: str | None,
) -> None:
    proposal = ActionProposal(
        run_id=run_id,
        action_type=action_type.value,
        reason_code=reason_code,
        payload_sha256=payload_sha256,
        evidence_refs=evidence_refs,
    )
    decision = authorize(proposal, _policy_context(run_id=run_id, approval_ref=approval_ref))
    emit(
        settings.db_path,
        run_id=run_id,
        event_type="policy.decision",
        payload={
            "action_type": action_type.value,
            "payload_sha256": payload_sha256,
            "decision": "allow" if decision.allowed else "deny",
            "policy_reason": decision.reason_code,
        },
        correlation_id=correlation_id,
    )
    if not decision.allowed:
        raise ActivationDenied(decision.reason_code)


def _record_intent(
    settings: Settings,
    *,
    run_id: str,
    action_id: str,
    idempotency_key: str,
    digest: str,
    approval_ref: str,
    correlation_id: str | None,
) -> None:
    now = utc_now_iso()
    with session(settings.db_path) as connection:
        existing = connection.execute(
            "SELECT * FROM actions WHERE idempotency_key = ?", (idempotency_key,)
        ).fetchone()
        if existing is None:
            connection.execute(
                """
                INSERT INTO actions(
                    id, run_id, type, canonical_args_hash, idempotency_key,
                    state, attempts, provider_ref, result_json, created_at
                ) VALUES (?, ?, ?, ?, ?, 'PLANNED', 0, NULL, NULL, ?)
                """,
                (
                    action_id,
                    run_id,
                    ActionType.ACTIVATE_DRAFT.value,
                    digest,
                    idempotency_key,
                    now,
                ),
            )
        elif (
            str(existing["run_id"]) != run_id
            or str(existing["canonical_args_hash"]) != digest
        ):
            raise ActivationDenied("action_intent_conflict")
        insert_event(
            connection,
            run_id=run_id,
            action_id=action_id,
            event_type="action.intent",
            payload={
                "action_type": ActionType.ACTIVATE_DRAFT.value,
                "payload_sha256": digest,
                "idempotency_key": idempotency_key,
                "approval_ref": approval_ref,
                "decision": "allow",
                "policy_reason": "approved_activation",
            },
            correlation_id=correlation_id,
        )


def _mark_action(
    settings: Settings,
    *,
    action_id: str,
    state: str,
    result: dict[str, Any],
) -> None:
    with session(settings.db_path) as connection:
        connection.execute(
            """
            UPDATE actions SET state = ?, result_json = ? WHERE id = ?
            """,
            (
                state,
                json.dumps(result, sort_keys=True, separators=(",", ":")),
                action_id,
            ),
        )


async def activate_draft(
    settings: Settings,
    *,
    run_id: str,
    draft_id: str,
    approval_ref: str,
    tools: SandboxToolDispatcher,
    coordinator: ControlCoordinator | None = None,
    correlation_id: str | None = None,
) -> ActivationResult:
    """Consume one exact approval and perform a single sandbox-only activation."""

    coordinator = coordinator or ControlCoordinator(settings)
    if read_latch(settings).stop_enabled:
        raise ActivationDenied("stop_latch_active")
    approval = get_approval(settings, approval_ref)
    if approval is None:
        raise ActivationDenied("approval_not_found")
    if str(approval.run_id) != run_id:
        raise ActivationDenied("approval_run_mismatch")
    if str(approval.status) != "APPROVED":
        raise ActivationDenied("approval_not_approved")

    draft: DraftRecord = await tools.get_draft(draft_id)
    terms = _terms(approval)
    expected_hash = action_hash_for_terms(
        run_id=run_id,
        draft_id=draft_id,
        draft_revision=int(draft.revision),
        catalog_version=draft.catalog_version,
        total_minor=draft.total_minor,
        currency=draft.currency,
        stop_epoch=int(approval.stop_epoch),
    )
    expected_terms = {
        "run_id": run_id,
        "draft_id": draft_id,
        "draft_revision": int(draft.revision),
        "catalog_version": draft.catalog_version,
        "total_minor": draft.total_minor,
        "currency": draft.currency,
        "stop_epoch": int(approval.stop_epoch),
    }
    if (
        approval.action_hash != approval_ref
        or expected_hash != approval_ref
        or terms != expected_terms
    ):
        invalidate_approval(
            settings,
            approval_id=approval.id,
            reason="approval_terms_changed",
            correlation_id=correlation_id,
        )
        raise ActivationDenied("approval_terms_changed")

    zero_digest = "0" * 64
    _check_policy(
        settings,
        run_id=run_id,
        action_type=ActionType.GET_DRAFT,
        reason_code="activation_precondition",
        payload_sha256=zero_digest,
        approval_ref=None,
        evidence_refs=(approval_ref,),
        correlation_id=correlation_id,
    )

    action_id = _action_id(run_id, approval_ref)
    idempotency_key = _idempotency_key(approval_ref, draft_id)
    payload = ActivationCreate(
        draft_id=draft_id,
        draft_revision=int(draft.revision),
        approval_ref=approval_ref,
        idempotency_key=idempotency_key,
        catalog_version=draft.catalog_version,
        total_minor=draft.total_minor,
        currency="INR",
    )
    digest = canonical_sha256(payload)
    _check_policy(
        settings,
        run_id=run_id,
        action_type=ActionType.ACTIVATE_DRAFT,
        reason_code="approved_sandbox_activation",
        payload_sha256=digest,
        approval_ref=approval_ref,
        evidence_refs=(approval_ref,),
        correlation_id=correlation_id,
    )

    consumed, reason = validate_for_activation(
        settings,
        approval_ref=approval_ref,
        run_id=run_id,
        action_id=action_id,
        correlation_id=correlation_id,
    )
    if not consumed:
        raise ActivationDenied(reason)

    _record_intent(
        settings,
        run_id=run_id,
        action_id=action_id,
        idempotency_key=idempotency_key,
        digest=digest,
        approval_ref=approval_ref,
        correlation_id=correlation_id,
    )

    try:
        coordinator.check_admission(int(approval.stop_epoch))
    except AdmissionDenied as exc:
        invalidate_approval(
            settings,
            approval_id=approval.id,
            reason=exc.reason_code,
            correlation_id=correlation_id,
        )
        _mark_action(
            settings,
            action_id=action_id,
            state="FAILED",
            result={"error_code": exc.reason_code},
        )
        raise ActivationDenied(exc.reason_code) from exc
    try:
        emit(
            settings.db_path,
            run_id=run_id,
            action_id=action_id,
            event_type="action.dispatch",
            payload={
                "action_type": ActionType.ACTIVATE_DRAFT.value,
                "action_id": action_id,
                "idempotency_key": idempotency_key,
                "approval_ref": approval_ref,
                "payload_sha256": digest,
                "decision": "allow",
            },
            correlation_id=correlation_id,
        )
        created = await tools.activate_draft(payload)
    except asyncio.CancelledError:
        _mark_action(
            settings,
            action_id=action_id,
            state="UNKNOWN",
            result={"error_code": "cancelled_before_commit"},
        )
        emit(
            settings.db_path,
            run_id=run_id,
            action_id=action_id,
            event_type="action.unknown",
            payload={
                "result_status": "unknown",
                "error_code": "cancelled_before_commit",
            },
            correlation_id=correlation_id,
        )
        raise
    except Exception as exc:
        _mark_action(
            settings,
            action_id=action_id,
            state="FAILED",
            result={"error_code": type(exc).__name__},
        )
        emit(
            settings.db_path,
            run_id=run_id,
            action_id=action_id,
            event_type="action.result",
            payload={"result_status": "error", "error_code": type(exc).__name__},
            correlation_id=correlation_id,
        )
        raise
    finally:
        coordinator.finish_dispatch()

    stored: ActivationRecord = await tools.get_activation_by_key(idempotency_key)
    verified = (
        stored.payload_sha256 == digest
        and stored.approval_ref == approval_ref
        and stored.activation_id == created.activation_id
    )
    _mark_action(
        settings,
        action_id=action_id,
        state="VERIFIED" if verified else "MISMATCH",
        result={
            "resource_id": stored.activation_id,
            "verification": "verified" if verified else "mismatch",
        },
    )
    emit(
        settings.db_path,
        run_id=run_id,
        action_id=action_id,
        event_type="action.result",
        payload={
            "action_type": ActionType.ACTIVATE_DRAFT.value,
            "result_status": "verified" if verified else "mismatch",
            "resource_id": stored.activation_id,
            "approval_ref": approval_ref,
        },
        correlation_id=correlation_id,
    )
    if not verified:
        raise ActivationDenied("activation_readback_mismatch")
    return ActivationResult(action_id, stored.activation_id, stored.state, "verified")

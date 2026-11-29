from __future__ import annotations

from dataclasses import dataclass

from lifeops.schemas import ActionProposal, ActionType


READ_ACTIONS = frozenset(
    {
        ActionType.GET_QUOTE.value,
        ActionType.LIST_PLANS.value,
        ActionType.GET_DEADLINE.value,
        ActionType.GET_DRAFT.value,
        ActionType.GET_ACTIVATION.value,
        ActionType.GET_ACTION_BY_KEY.value,
    }
)

WRITE_ACTIONS = frozenset(
    {
        ActionType.CREATE_DEADLINE.value,
        ActionType.PREPARE_SWITCH.value,
    }
)

APPROVAL_ACTIONS = frozenset({ActionType.ACTIVATE_DRAFT.value})

ALWAYS_DENIED = frozenset(
    {
        "send",
        "send_email",
        "pay",
        "delete",
        "real_switch",
        "shell",
        "raw_sql",
        "http_get",
        "browse_web",
    }
)


@dataclass(frozen=True)
class PolicyContext:
    run_id: str
    verified: bool
    sandbox_origin_allowed: bool
    steps_remaining: int
    tool_calls_remaining: int
    resource_scope: str | None = None
    approval_valid: bool = False
    approval_ref: str | None = None


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    reason_code: str


def authorize(action: ActionProposal, context: PolicyContext) -> PolicyDecision:
    """Phase 3 allowlist. Everything not explicitly registered is denied."""

    if action.action_type in ALWAYS_DENIED:
        return PolicyDecision(False, "forbidden_action")
    registered = READ_ACTIONS | WRITE_ACTIONS | APPROVAL_ACTIONS
    if action.action_type not in registered:
        return PolicyDecision(False, "unknown_action")
    if action.run_id != context.run_id:
        return PolicyDecision(False, "run_scope_mismatch")
    if not context.verified:
        return PolicyDecision(False, "unverified_facts")
    if context.steps_remaining <= 0:
        return PolicyDecision(False, "step_budget_exhausted")
    if context.tool_calls_remaining <= 0:
        return PolicyDecision(False, "tool_budget_exhausted")
    if action.action_type in APPROVAL_ACTIONS:
        if not context.approval_valid or not context.approval_ref:
            return PolicyDecision(False, "approval_required")
        if context.approval_ref not in action.evidence_refs:
            return PolicyDecision(False, "approval_not_bound_to_action")
    if action.action_type in WRITE_ACTIONS | APPROVAL_ACTIONS:
        if not context.sandbox_origin_allowed:
            return PolicyDecision(False, "sandbox_origin_not_allowed")
        if context.resource_scope is None:
            return PolicyDecision(False, "resource_scope_missing")
    return PolicyDecision(True, "allowlisted_action")

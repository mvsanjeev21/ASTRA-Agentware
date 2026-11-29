from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Iterable
from urllib.parse import urlparse

from lifeops.audit import emit, insert_event
from lifeops.config import Settings
from lifeops.control import AdmissionDenied, ControlCoordinator, read_latch
from lifeops.db import session
from lifeops.policy import PolicyContext, authorize
from lifeops.ranking import Candidate, Ranking, compare_plans
from lifeops.recovery import mark_action_unknown
from lifeops.schemas import (
    ActionProposal,
    ActionType,
    DeadlineCreate,
    DeadlineRecord,
    DraftCreate,
    DraftRecord,
    NoticeFacts,
    canonical_sha256,
    canonical_dict_sha256,
)
from lifeops.timeutil import utc_now_iso
from lifeops.tools import ALLOWED_SANDBOX_HOSTS, SandboxToolDispatcher, SandboxToolError


Clock = Callable[[], datetime]

ACTIVE_STATES = frozenset(
    {
        "PARSING",
        "VALIDATING",
        "RESEARCHING",
        "PLANNING",
        "POLICY_CHECK",
        "EXECUTING",
        "VERIFYING",
        "STOP_REQUESTED",
    }
)

TERMINAL_STATES = frozenset(
    {
        "PREPARED",
        "NO_SWITCH_NEEDED",
        "NEEDS_REVIEW",
        "BLOCKED",
        "FAILED",
        "STOPPED",
        "NEEDS_RECONCILIATION",
    }
)

SUCCESS_STATES = frozenset({"PREPARED", "NO_SWITCH_NEEDED"})

LEASE_RELEASING_STATES = frozenset(
    {
        "PREPARED",
        "NO_SWITCH_NEEDED",
        "NEEDS_REVIEW",
        "BLOCKED",
        "FAILED",
        "STOPPED",
    }
)

_TRANSITIONS: dict[str, frozenset[str]] = {
    "QUEUED": frozenset({"PARSING"}),
    "PARSING": frozenset({"VALIDATING"}),
    "VALIDATING": frozenset({"RESEARCHING"}),
    "RESEARCHING": frozenset({"PLANNING"}),
    "PLANNING": frozenset({"POLICY_CHECK"}),
    "POLICY_CHECK": frozenset({"EXECUTING"}),
    "EXECUTING": frozenset({"VERIFYING"}),
    "VERIFYING": frozenset(SUCCESS_STATES),
}
_TRANSITIONS["STOP_REQUESTED"] = frozenset()
for _active in ACTIVE_STATES:
    _TRANSITIONS[_active] = _TRANSITIONS[_active] | frozenset(
        {"NEEDS_REVIEW", "BLOCKED", "FAILED", "STOPPED", "NEEDS_RECONCILIATION"}
    )
_TRANSITIONS["STOP_REQUESTED"] = frozenset({"STOPPED", "NEEDS_RECONCILIATION"})


class HaltRun(Exception):
    def __init__(self, state: str, outcome: str) -> None:
        super().__init__(outcome)
        self.state = state
        self.outcome = outcome


@dataclass(frozen=True)
class Intent:
    action_id: str
    state: str
    provider_ref: str | None
    attempts: int


def _timestamp(clock: Clock) -> str:
    current = clock()
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _json_dumps(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _checkpoint(history: Iterable[dict[str, Any]] = ()) -> dict[str, Any]:
    return {"history": list(history), "tool_calls": 0, "actions": []}


def claim_next_run(settings: Settings, *, clock: Clock | None = None) -> dict[str, Any] | None:
    """Atomically claim one QUEUED run and move it to PARSING."""

    latch = read_latch(settings)
    if latch.stop_enabled:
        return None
    current = (clock or (lambda: datetime.now(timezone.utc)))()
    now = _timestamp(lambda: current)
    expires = _timestamp(
        lambda: current + timedelta(seconds=max(1, settings.run_timeout_seconds))
    )
    lease = uuid.uuid4().hex
    checkpoint = _checkpoint([{"state": "PARSING", "at": now, "detail": "claimed"}])
    with session(settings.db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            """
            SELECT * FROM runs
            WHERE state = 'QUEUED' AND lease IS NULL
            ORDER BY created_at ASC, id ASC
            LIMIT 1
            """
        ).fetchone()
        if row is None:
            return None
        cursor = connection.execute(
            """
            UPDATE runs
            SET state = 'PARSING', outcome = NULL, revision = revision + 1,
                step_count = step_count + 1, checkpoint_json = ?, updated_at = ?,
                lease = ?, lease_expires_at = ?, stop_epoch = ?
            WHERE id = ? AND state = 'QUEUED' AND revision = ?
            """,
            (
                _json_dumps(checkpoint),
                now,
                lease,
                expires,
                latch.stop_epoch,
                row["id"],
                row["revision"],
            ),
        )
        if cursor.rowcount != 1:
            return None
        insert_event(
            connection,
            run_id=str(row["id"]),
            event_type="run.claimed",
            payload={
                "state_before": str(row["state"]),
                "state_after": "PARSING",
                "stop_epoch": latch.stop_epoch,
                "detail": "leased",
            },
        )
        claimed = dict(row)
    claimed["state"] = "PARSING"
    claimed["revision"] = int(row["revision"]) + 1
    claimed["step_count"] = int(row["step_count"]) + 1
    claimed["lease"] = lease
    claimed["lease_expires_at"] = expires
    claimed["stop_epoch"] = latch.stop_epoch
    claimed["checkpoint_json"] = _json_dumps(checkpoint)
    return claimed


def _write_stage(
    settings: Settings,
    *,
    run_id: str,
    current_revision: int,
    next_state: str,
    outcome: str | None,
    checkpoint: dict[str, Any],
    timestamp: str,
) -> tuple[int, int, dict[str, Any]]:
    state_before = ""
    with session(settings.db_path) as connection:
        row = connection.execute(
            "SELECT state, revision, step_count FROM runs WHERE id = ?", (run_id,)
        ).fetchone()
        if row is None:
            raise RuntimeError(f"run not found: {run_id}")
        state_before = str(row["state"])
        if next_state not in _TRANSITIONS.get(state_before, frozenset()):
            insert_event(
                connection,
                run_id=run_id,
                event_type="run.transition_denied",
                payload={
                    "state_before": state_before,
                    "state_after": next_state,
                    "error_code": "illegal_transition",
                },
            )
            raise RuntimeError(
                f"illegal transition {state_before} -> {next_state} for run {run_id}"
            )
        terminal = next_state in LEASE_RELEASING_STATES
        expiry = None if terminal else _timestamp(
            lambda: _parse_timestamp(timestamp)
            + timedelta(seconds=max(1, settings.run_timeout_seconds))
        )
        cursor = connection.execute(
            """
            UPDATE runs
            SET state = ?, outcome = ?, revision = revision + 1,
                step_count = step_count + 1, checkpoint_json = ?, updated_at = ?,
                lease_expires_at = ?, lease = CASE WHEN ? THEN NULL ELSE lease END
            WHERE id = ? AND revision = ?
            """,
            (
                next_state,
                outcome,
                _json_dumps(checkpoint),
                timestamp,
                expiry,
                1 if terminal else 0,
                run_id,
                current_revision,
            ),
        )
        if cursor.rowcount != 1:
            raise RuntimeError(f"revision conflict for run {run_id}")
        insert_event(
            connection,
            run_id=run_id,
            event_type="run.state",
            payload={
                "state_before": state_before,
                "state_after": next_state,
                "outcome": outcome,
                "detail": checkpoint.get("history", [{}])[-1].get("detail"),
            },
        )
        step_count = int(row["step_count"]) + 1
    return current_revision + 1, step_count, checkpoint


def _load_obligation(settings: Settings, obligation_id: str | None) -> dict[str, Any] | None:
    if not obligation_id:
        return None
    with session(settings.db_path) as connection:
        row = connection.execute(
            """
            SELECT o.id, o.contract_id, o.due_date, o.facts_json, o.evidence_json,
                   o.fingerprint, c.requirements_json, c.current_plan_id, c.provider_id
            FROM obligations o
            JOIN contracts c ON c.id = o.contract_id
            WHERE o.id = ?
            """,
            (obligation_id,),
        ).fetchone()
    return dict(row) if row is not None else None


def _persist_comparison(
    settings: Settings,
    *,
    run_id: str,
    quote: Any,
    ranking: Ranking,
    facts: NoticeFacts,
    timestamp: str,
) -> None:
    costs = ranking.as_dict()
    costs.update(
        {
            "previous_total_minor": None,
            "renewal_total_minor": quote.total_minor,
            "min_savings_minor": settings.min_savings_minor,
            "horizon_months": quote.term_months if hasattr(quote, "term_months") else 12,
        }
    )
    facts_summary = {
        "contract_id": quote.contract_id,
        "provider_id": facts.provider_id,
        "contract_reference": facts.contract_reference,
        "quoted_total_minor": facts.quoted_total_minor,
        "renewal_date": facts.renewal_date.isoformat() if facts.renewal_date else None,
        "catalog_version": quote.catalog_version,
    }
    evidence_refs = [quote.evidence_ref]
    if ranking.selected is not None:
        evidence_refs.append(ranking.selected.evidence_ref)
    with session(settings.db_path) as connection:
        connection.execute(
            """
            INSERT INTO comparisons(
                id, run_id, catalog_version, facts_json, costs_json,
                rejection_reasons_json, evidence_refs_json, computed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                catalog_version = excluded.catalog_version,
                facts_json = excluded.facts_json,
                costs_json = excluded.costs_json,
                rejection_reasons_json = excluded.rejection_reasons_json,
                evidence_refs_json = excluded.evidence_refs_json,
                computed_at = excluded.computed_at
            """,
            (
                f"cmp_{run_id}",
                run_id,
                quote.catalog_version,
                _json_dumps(facts_summary),
                _json_dumps(costs),
                _json_dumps([item.as_dict() for item in ranking.rejections]),
                _json_dumps(evidence_refs),
                timestamp,
            ),
        )


def _resource_id(record: Any) -> str | None:
    for name in ("deadline_id", "draft_id"):
        value = getattr(record, name, None)
        if value:
            return str(value)
    return None


class RunExecutor:
    def __init__(
        self,
        settings: Settings,
        run: dict[str, Any],
        tools: SandboxToolDispatcher,
        *,
        clock: Clock | None = None,
        coordinator: ControlCoordinator | None = None,
        correlation_id: str | None = None,
    ) -> None:
        self._settings = settings
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._tools = tools
        self._coordinator = coordinator or ControlCoordinator(settings)
        self._correlation_id = correlation_id
        self._stop_epoch = int(run.get("stop_epoch") or 0)
        self._run_id = str(run["id"])
        self._obligation_id = run.get("obligation_id")
        self._state = str(run["state"])
        self._revision = int(run["revision"])
        self._step_count = int(run["step_count"])
        checkpoint_raw = run.get("checkpoint_json") or "{}"
        self._checkpoint = json.loads(checkpoint_raw) if checkpoint_raw else _checkpoint()
        self._checkpoint.setdefault("history", [])
        self._checkpoint.setdefault("tool_calls", 0)
        self._checkpoint.setdefault("actions", [])
        self._tool_calls = int(self._checkpoint["tool_calls"])

    @property
    def state(self) -> str:
        return self._state

    @property
    def run_id(self) -> str:
        return self._run_id

    def _context(self, *, resource_scope: str | None = None) -> PolicyContext:
        parsed = urlparse(self._settings.sandbox_base_url)
        origin_ok = parsed.scheme == "http" and parsed.hostname in ALLOWED_SANDBOX_HOSTS
        return PolicyContext(
            run_id=self._run_id,
            verified=True,
            sandbox_origin_allowed=origin_ok,
            steps_remaining=self._settings.max_steps - self._step_count,
            tool_calls_remaining=self._settings.max_tool_calls - self._tool_calls,
            resource_scope=resource_scope,
        )

    def _authorize(
        self,
        action_type: str,
        payload_sha256: str,
        reason_code: str,
        *,
        evidence_refs: tuple[str, ...] = (),
        resource_scope: str | None = None,
    ) -> None:
        proposal = ActionProposal(
            run_id=self._run_id,
            action_type=action_type,
            reason_code=reason_code,
            payload_sha256=payload_sha256,
            evidence_refs=evidence_refs,
        )
        decision = authorize(proposal, self._context(resource_scope=resource_scope))
        emit(
            self._settings.db_path,
            run_id=self._run_id,
            event_type="policy.decision",
            payload={
                "action_type": action_type,
                "payload_sha256": payload_sha256,
                "decision": "allow" if decision.allowed else "deny",
                "policy_reason": decision.reason_code,
            },
            correlation_id=self._correlation_id,
        )
        if not decision.allowed:
            raise HaltRun("BLOCKED", decision.reason_code)

    def _admit(self) -> None:
        self._coordinator.check_admission(self._stop_epoch)

    async def _dispatch(
        self,
        call: Callable[[], Awaitable[Any]],
        *,
        event_type: str,
        payload: dict[str, Any],
        on_cancel: Callable[[], None] | None = None,
    ) -> Any:
        try:
            self._admit()
        except AdmissionDenied as exc:
            emit(
                self._settings.db_path,
                run_id=self._run_id,
                event_type="tool.admission_denied",
                payload={
                    "event_type": event_type,
                    "decision": "deny",
                    "error_code": exc.reason_code,
                },
                correlation_id=self._correlation_id,
            )
            raise HaltRun("STOPPED", exc.reason_code) from exc
        emit(
            self._settings.db_path,
            run_id=self._run_id,
            event_type=event_type,
            payload={**payload, "decision": "allow"},
            correlation_id=self._correlation_id,
        )
        try:
            return await call()
        except asyncio.CancelledError:
            if on_cancel is not None:
                on_cancel()
            emit(
                self._settings.db_path,
                run_id=self._run_id,
                event_type="tool.unknown",
                payload={
                    "event_type": event_type,
                    "result_status": "unknown",
                    "error_code": "cancelled_before_result",
                },
                correlation_id=self._correlation_id,
            )
            raise
        finally:
            self._coordinator.finish_dispatch()

    def stage(
        self,
        next_state: str,
        outcome: str | None = None,
        detail: str | None = None,
    ) -> None:
        if next_state not in TERMINAL_STATES and self._step_count >= self._settings.max_steps:
            raise HaltRun("FAILED", "step_budget_exhausted")
        checkpoint = dict(self._checkpoint)
        checkpoint["tool_calls"] = self._tool_calls
        history = list(checkpoint.get("history", []))
        history.append(
            {
                "state": next_state,
                "at": _timestamp(self._clock),
                "detail": detail or outcome or "stage",
            }
        )
        checkpoint["history"] = history
        self._revision, self._step_count, self._checkpoint = _write_stage(
            self._settings,
            run_id=self._run_id,
            current_revision=self._revision,
            next_state=next_state,
            outcome=outcome,
            checkpoint=checkpoint,
            timestamp=_timestamp(self._clock),
        )
        self._state = next_state

    async def tool(
        self,
        action_type: ActionType,
        payload: dict[str, Any],
        call: Callable[[], Awaitable[Any]],
        *,
        reason_code: str,
        evidence_refs: tuple[str, ...] = (),
        resource_scope: str | None = None,
    ) -> Any:
        digest = canonical_dict_sha256(payload)
        self._authorize(
            action_type.value,
            digest,
            reason_code,
            evidence_refs=evidence_refs,
            resource_scope=resource_scope,
        )
        if self._tool_calls >= self._settings.max_tool_calls:
            raise HaltRun("FAILED", "tool_budget_exhausted")
        try:
            result = await self._dispatch(
                call,
                event_type="tool.admitted",
                payload={
                    "tool": action_type.value,
                    "action_type": action_type.value,
                    "payload_sha256": digest,
                    "reason_code": reason_code,
                },
            )
        except SandboxToolError as exc:
            emit(
                self._settings.db_path,
                run_id=self._run_id,
                event_type="tool.result",
                payload={
                    "tool": action_type.value,
                    "result_status": "error",
                    "error_code": f"sandbox_{exc.code}",
                },
                correlation_id=self._correlation_id,
            )
            raise HaltRun("FAILED", f"sandbox_{exc.code}") from exc
        emit(
            self._settings.db_path,
            run_id=self._run_id,
            event_type="tool.result",
            payload={
                "tool": action_type.value,
                "result_status": "ok",
                "payload_sha256": digest,
            },
            correlation_id=self._correlation_id,
        )
        self._tool_calls += 1
        return result

    def _record_intent(
        self,
        *,
        action_type: ActionType,
        payload: Any,
        idempotency_key: str,
        reason_code: str,
        evidence_refs: tuple[str, ...],
    ) -> Intent:
        digest = canonical_sha256(payload)
        try:
            self._admit()
        except AdmissionDenied as exc:
            raise HaltRun("STOPPED", exc.reason_code) from exc
        else:
            self._coordinator.finish_dispatch()
        self._authorize(
            action_type.value,
            digest,
            reason_code,
            evidence_refs=evidence_refs,
            resource_scope=idempotency_key,
        )
        action_id = "act_" + hashlib.sha256(
            f"{self._run_id}:{action_type.value}:{idempotency_key}".encode("utf-8")
        ).hexdigest()[:32]
        now = _timestamp(self._clock)
        checkpoint = dict(self._checkpoint)
        actions = list(checkpoint.get("actions", []))
        with session(self._settings.db_path) as connection:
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
                        self._run_id,
                        action_type.value,
                        digest,
                        idempotency_key,
                        now,
                    ),
                )
                existing_state = "PLANNED"
                attempts = 0
                provider_ref = None
            else:
                if (
                    str(existing["run_id"]) != self._run_id
                    or str(existing["canonical_args_hash"]) != digest
                ):
                    raise HaltRun("NEEDS_REVIEW", "action_intent_conflict")
                action_id = str(existing["id"])
                existing_state = str(existing["state"])
                attempts = int(existing["attempts"])
                provider_ref = existing["provider_ref"]

            insert_event(
                connection,
                run_id=self._run_id,
                action_id=action_id,
                event_type="action.intent",
                payload={
                    "action_type": action_type.value,
                    "payload_sha256": digest,
                    "idempotency_key": idempotency_key,
                    "decision": "allow" if existing_state == "PLANNED" else "reuse",
                    "policy_reason": reason_code,
                    "attempts": attempts,
                },
                correlation_id=self._correlation_id,
            )
            actions.append(
                {
                    "action_id": action_id,
                    "type": action_type.value,
                    "idempotency_key": idempotency_key,
                    "at": now,
                }
            )
            checkpoint["actions"] = actions
            checkpoint["tool_calls"] = self._tool_calls
            cursor = connection.execute(
                """
                UPDATE runs
                SET revision = revision + 1, step_count = step_count + 1,
                    checkpoint_json = ?, updated_at = ?
                WHERE id = ? AND revision = ?
                """,
                (
                    _json_dumps(checkpoint),
                    now,
                    self._run_id,
                    self._revision,
                ),
            )
            if cursor.rowcount != 1:
                raise RuntimeError(f"revision conflict for run {self._run_id}")
            self._step_count += 1
        self._revision += 1
        self._checkpoint = checkpoint
        return Intent(action_id, existing_state, provider_ref, attempts)

    def _mark_action(
        self,
        action_id: str,
        state: str,
        *,
        provider_ref: str | None = None,
        result: dict[str, Any] | None = None,
        increment_attempts: bool = False,
    ) -> None:
        with session(self._settings.db_path) as connection:
            row = connection.execute(
                "SELECT attempts FROM actions WHERE id = ?", (action_id,)
            ).fetchone()
            if row is None:
                return
            attempts = int(row["attempts"]) + (1 if increment_attempts else 0)
            connection.execute(
                """
                UPDATE actions
                SET state = ?, attempts = ?, provider_ref = COALESCE(?, provider_ref),
                    result_json = COALESCE(?, result_json)
                WHERE id = ?
                """,
                (
                    state,
                    attempts,
                    provider_ref,
                    _json_dumps(result) if result is not None else None,
                    action_id,
                ),
            )

    async def _write_action(
        self,
        *,
        action_type: ActionType,
        payload: Any,
        idempotency_key: str,
        reason_code: str,
        evidence_refs: tuple[str, ...],
        dispatch: Callable[[], Awaitable[Any]],
        read_action: ActionType,
        read_key: str,
        read: Callable[[str], Awaitable[Any]],
        matches_expected: Callable[[Any, Any], bool],
    ) -> Any:
        intent = self._record_intent(
            action_type=action_type,
            payload=payload,
            idempotency_key=idempotency_key,
            reason_code=reason_code,
            evidence_refs=evidence_refs,
        )
        digest = canonical_sha256(payload)
        if intent.state == "VERIFIED" and intent.provider_ref:
            resource_id = intent.provider_ref
        else:
            self._authorize(
                action_type.value,
                digest,
                reason_code,
                evidence_refs=evidence_refs,
                resource_scope=idempotency_key,
            )
            if self._tool_calls >= self._settings.max_tool_calls:
                raise HaltRun("FAILED", "tool_budget_exhausted")
            try:
                created = await self._dispatch(
                    dispatch,
                    event_type="action.dispatch",
                    payload={
                        "tool": action_type.value,
                        "action_type": action_type.value,
                        "action_id": intent.action_id,
                        "idempotency_key": idempotency_key,
                        "payload_sha256": digest,
                    },
                    on_cancel=lambda: mark_action_unknown(
                        self._settings,
                        run_id=self._run_id,
                        action_id=intent.action_id,
                        reason_code="cancelled_before_commit",
                        correlation_id=self._correlation_id,
                    ),
                )
            except SandboxToolError as exc:
                if exc.status_code == 409:
                    self._mark_action(intent.action_id, "CONFLICT")
                    emit(
                        self._settings.db_path,
                        run_id=self._run_id,
                        action_id=intent.action_id,
                        event_type="action.result",
                        payload={
                            "result_status": "conflict",
                            "error_code": f"sandbox_{exc.code}",
                        },
                        correlation_id=self._correlation_id,
                    )
                    raise HaltRun("NEEDS_REVIEW", "action_idempotency_conflict") from exc
                self._mark_action(intent.action_id, "FAILED")
                emit(
                    self._settings.db_path,
                    run_id=self._run_id,
                    action_id=intent.action_id,
                    event_type="action.result",
                    payload={
                        "result_status": "error",
                        "error_code": f"sandbox_{exc.code}",
                    },
                    correlation_id=self._correlation_id,
                )
                raise HaltRun("FAILED", f"sandbox_{exc.code}") from exc
            emit(
                self._settings.db_path,
                run_id=self._run_id,
                action_id=intent.action_id,
                event_type="action.result",
                payload={
                    "result_status": "dispatched",
                    "idempotency_key": idempotency_key,
                },
                correlation_id=self._correlation_id,
            )
            self._tool_calls += 1
            resource_id = _resource_id(created)
            if not resource_id:
                self._mark_action(intent.action_id, "FAILED")
                raise HaltRun("FAILED", "missing_sandbox_resource_id")
            self._mark_action(
                intent.action_id,
                "DISPATCHED",
                provider_ref=resource_id,
                result={"resource_id": resource_id},
                increment_attempts=True,
            )
            by_key = await self.tool(
                ActionType.GET_ACTION_BY_KEY,
                {"idempotency_key": idempotency_key},
                lambda: self._tools.get_action_by_key(idempotency_key),
                reason_code=reason_code,
                evidence_refs=evidence_refs,
                resource_scope=idempotency_key,
            )
            matches = by_key.get("matches", []) if isinstance(by_key, dict) else []
            if len(matches) != 1 or matches[0].get("resource_id") != resource_id:
                self._mark_action(intent.action_id, "MISMATCH")
                raise HaltRun("NEEDS_REVIEW", "action_key_ambiguous")

        stored = await self.tool(
            read_action,
            {read_key: resource_id},
            lambda: read(str(resource_id)),
            reason_code=reason_code,
            evidence_refs=evidence_refs,
            resource_scope=idempotency_key,
        )
        if stored.payload_sha256 != digest or not matches_expected(stored, payload):
            self._mark_action(
                intent.action_id,
                "MISMATCH",
                result={"resource_id": resource_id, "verification": "mismatch"},
            )
            raise HaltRun("NEEDS_REVIEW", f"{action_type.value}_readback_mismatch")
        self._mark_action(
            intent.action_id,
            "VERIFIED",
            provider_ref=resource_id,
            result={"resource_id": resource_id, "verification": "verified"},
        )
        return stored

    async def create_deadline(
        self,
        *,
        fingerprint: str,
        due_date: str,
        evidence_refs: tuple[str, ...],
    ) -> DeadlineRecord:
        idempotency_key = f"deadline:{fingerprint}"
        payload = DeadlineCreate(
            obligation_key=fingerprint,
            due_date=date.fromisoformat(due_date),
            source_evidence_ref=f"obligation:{fingerprint}:renewal_date",
            idempotency_key=idempotency_key,
        )
        expected = await self._write_action(
            action_type=ActionType.CREATE_DEADLINE,
            payload=payload,
            idempotency_key=idempotency_key,
            reason_code="verified_renewal_deadline",
            evidence_refs=evidence_refs,
            dispatch=lambda: self._tools.create_deadline(payload),
            read_action=ActionType.GET_DEADLINE,
            read_key="deadline_id",
            read=self._tools.get_deadline,
            matches_expected=lambda stored, proposed: (
                stored.obligation_key == proposed.obligation_key
                and stored.due_date == proposed.due_date.isoformat()
                and stored.source_evidence_ref == proposed.source_evidence_ref
            ),
        )
        return expected

    async def prepare_switch(
        self,
        *,
        fingerprint: str,
        contract_id: str,
        selected: Candidate,
        evidence_refs: tuple[str, ...],
    ) -> DraftRecord:
        idempotency_key = f"draft:{fingerprint}:{selected.plan_id}:{selected.catalog_version}"
        payload = DraftCreate(
            contract_id=contract_id,
            plan_id=selected.plan_id,
            catalog_version=selected.catalog_version,
            total_minor=selected.total_minor,
            currency="INR",
            idempotency_key=idempotency_key,
            reason_code="cheaper_complete_plan",
        )
        expected = await self._write_action(
            action_type=ActionType.PREPARE_SWITCH,
            payload=payload,
            idempotency_key=idempotency_key,
            reason_code="cheaper_complete_plan",
            evidence_refs=evidence_refs,
            dispatch=lambda: self._tools.prepare_switch(payload),
            read_action=ActionType.GET_DRAFT,
            read_key="draft_id",
            read=self._tools.get_draft,
            matches_expected=lambda stored, proposed: (
                stored.contract_id == proposed.contract_id
                and stored.plan_id == proposed.plan_id
                and stored.catalog_version == proposed.catalog_version
                and stored.total_minor == proposed.total_minor
                and stored.currency == proposed.currency
            ),
        )
        return expected

    async def run(self) -> str:
        obligation = _load_obligation(self._settings, self._obligation_id)
        if obligation is None:
            raise HaltRun("NEEDS_REVIEW", "missing_verified_obligation")

        try:
            facts = NoticeFacts.model_validate_json(obligation["facts_json"])
            requirements = json.loads(obligation["requirements_json"])
        except (ValueError, TypeError) as exc:
            raise HaltRun("NEEDS_REVIEW", "invalid_obligation_facts") from exc
        contract_id = str(obligation["contract_id"])
        fingerprint = str(obligation["fingerprint"])
        due_date = str(obligation["due_date"])
        evidence_refs = (
            f"obligation:{fingerprint}:renewal_date",
            f"contract:{contract_id}",
        )
        self.stage("VALIDATING", detail="obligation_loaded")
        self.stage("RESEARCHING", detail="catalog_request_started")

        quote = await self.tool(
            ActionType.GET_QUOTE,
            {"contract_id": contract_id},
            lambda: self._tools.get_quote(contract_id),
            reason_code="trusted_quote",
            evidence_refs=evidence_refs,
            resource_scope=contract_id,
        )
        plans = await self.tool(
            ActionType.LIST_PLANS,
            {"contract_id": contract_id},
            lambda: self._tools.list_plans(contract_id),
            reason_code="scoped_catalog",
            evidence_refs=evidence_refs,
            resource_scope=contract_id,
        )
        if str(quote.contract_id) != contract_id:
            raise HaltRun("NEEDS_REVIEW", "quote_scope_mismatch")
        if not plans:
            raise HaltRun("NEEDS_REVIEW", "no_catalog_plans")
        self.stage("PLANNING", detail="catalog_loaded")

        today = self._clock().date() if self._clock().tzinfo else self._clock().replace(
            tzinfo=timezone.utc
        ).date()
        ranking = compare_plans(
            quote=quote,
            current_plan_id=str(obligation["current_plan_id"]),
            plans=plans,
            requirements=requirements,
            renewal_total_minor=quote.total_minor,
            min_savings_minor=self._settings.min_savings_minor,
            renewal_date=date.fromisoformat(due_date),
            today=today,
        )
        _persist_comparison(
            self._settings,
            run_id=self._run_id,
            quote=quote,
            ranking=ranking,
            facts=facts,
            timestamp=_timestamp(self._clock),
        )
        if ranking.outcome == "NEEDS_REVIEW":
            raise HaltRun("NEEDS_REVIEW", ranking.reason_code)
        self.stage("POLICY_CHECK", ranking.reason_code, detail="writes_allowlisted")

        self.stage("EXECUTING", detail="action_intents_started")
        await self.create_deadline(
            fingerprint=fingerprint,
            due_date=due_date,
            evidence_refs=evidence_refs,
        )

        selected = ranking.selected
        if selected is not None:
            await self.prepare_switch(
                fingerprint=fingerprint,
                contract_id=contract_id,
                selected=selected,
                evidence_refs=evidence_refs + (selected.evidence_ref,),
            )

        self.stage("VERIFYING", detail="independent_readback_complete")
        outcome_state = "PREPARED" if selected is not None else "NO_SWITCH_NEEDED"
        self.stage(outcome_state, ranking.reason_code, detail="terminal")
        return ranking.reason_code

    async def fail(self, state: str, outcome: str) -> str:
        if self._state in TERMINAL_STATES:
            return str(outcome)
        try:
            self.stage(state, outcome, detail="terminal_failure")
        except RuntimeError:
            with session(self._settings.db_path) as connection:
                connection.execute(
                    """
                    UPDATE runs SET state = ?, outcome = ?, updated_at = ?
                    WHERE id = ? AND state NOT IN ('PREPARED','NO_SWITCH_NEEDED')
                    """,
                    (state, outcome, utc_now_iso(), self._run_id),
                )
            self._state = state
        return outcome


async def execute_claimed_run(
    settings: Settings,
    run: dict[str, Any],
    tools: SandboxToolDispatcher,
    *,
    clock: Clock | None = None,
    coordinator: ControlCoordinator | None = None,
    correlation_id: str | None = None,
) -> str:
    executor = RunExecutor(
        settings,
        run,
        tools,
        clock=clock,
        coordinator=coordinator,
        correlation_id=correlation_id,
    )
    try:
        return await asyncio.wait_for(
            executor.run(), timeout=settings.run_timeout_seconds
        )
    except asyncio.TimeoutError:
        return await executor.fail("FAILED", "run_timeout")
    except asyncio.CancelledError:
        with session(settings.db_path) as connection:
            uncertain = int(
                connection.execute(
                    """
                    SELECT COUNT(*) AS n FROM actions
                    WHERE run_id = ? AND state IN ('PLANNED', 'DISPATCHED', 'UNKNOWN')
                    """,
                    (executor.run_id,),
                ).fetchone()["n"]
            )
        state = "NEEDS_RECONCILIATION" if uncertain else "STOPPED"
        await executor.fail(state, "cancelled_by_stop")
        raise
    except HaltRun as halt:
        return await executor.fail(halt.state, halt.outcome)
    except Exception as exc:  # keep the worker alive and record an explicit failure
        return await executor.fail("FAILED", f"unexpected_{type(exc).__name__}")


def get_run_detail(settings: Settings, run_id: str) -> dict[str, Any] | None:
    with session(settings.db_path) as connection:
        run = connection.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if run is None:
            return None
        comparison = connection.execute(
            "SELECT * FROM comparisons WHERE run_id = ? ORDER BY computed_at DESC LIMIT 1",
            (run_id,),
        ).fetchone()
        actions = connection.execute(
            "SELECT * FROM actions WHERE run_id = ? ORDER BY created_at, rowid", (run_id,)
        ).fetchall()
        obligation = None
        if run["obligation_id"]:
            obligation = connection.execute(
                "SELECT * FROM obligations WHERE id = ?", (run["obligation_id"],)
            ).fetchone()
    detail = dict(run)
    detail["checkpoint"] = json.loads(run["checkpoint_json"] or "{}")
    detail["obligation"] = dict(obligation) if obligation is not None else None
    detail["comparison"] = dict(comparison) if comparison is not None else None
    detail["actions"] = [dict(item) for item in actions]
    return detail

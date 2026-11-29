from __future__ import annotations

import asyncio
from datetime import date
from typing import Any

from lifeops.config import Settings
from lifeops.db import session
from lifeops.ingest import ingest_document
from lifeops.orchestrator import get_run_detail
from lifeops.schemas import (
    DeadlineCreate,
    DeadlineRecord,
    DraftCreate,
    DraftRecord,
    PlanRecord,
    QuoteRecord,
    canonical_sha256,
)
from lifeops.worker import run_pending_once


class FakeTools:
    def __init__(self, *, recurring_minor: int = 660000, draft_mismatch: bool = False) -> None:
        self.quote = QuoteRecord(
            contract_id="contract-demo-broadband-001",
            provider_id="demo-broadband",
            catalog_version="demo-v1",
            current_plan_id="BB-OLD",
            total_minor=960000,
            currency="INR",
            renewal_date=date(2026, 12, 15),
            evidence_ref="synthetic://quote/contract-demo-broadband-001/demo-v1",
        )
        self.plans = (
            PlanRecord(
                plan_id="BB-100-12M",
                provider_id="demo-broadband",
                catalog_version="demo-v1",
                eligible=True,
                speed_mbps=100,
                term_months=12,
                recurring_minor=recurring_minor,
                billing_period_months=12,
                introductory_period_months=None,
                post_intro_recurring_minor=None,
                installation_minor=0,
                exit_fee_minor=0,
                taxes_minor=0,
                other_fees_minor=0,
                fee_completeness="complete",
                valid_until=date(2026, 12, 31),
                evidence_ref="synthetic://catalog/demo-v1/BB-100-12M",
            ),
        )
        self.draft_mismatch = draft_mismatch
        self.calls: list[str] = []
        self.deadlines: dict[str, DeadlineRecord] = {}
        self.drafts: dict[str, DraftRecord] = {}
        self.resources: dict[str, str] = {}

    async def get_quote(self, contract_id: str) -> QuoteRecord:
        self.calls.append("get_quote")
        assert contract_id == self.quote.contract_id
        return self.quote

    async def list_plans(self, contract_id: str) -> tuple[PlanRecord, ...]:
        self.calls.append("list_plans")
        assert contract_id == self.quote.contract_id
        return self.plans

    async def create_deadline(self, payload: DeadlineCreate) -> DeadlineRecord:
        self.calls.append("create_deadline")
        deadline_id = f"deadline_{payload.idempotency_key}"
        record = DeadlineRecord(
            deadline_id=deadline_id,
            obligation_key=payload.obligation_key,
            due_date=payload.due_date.isoformat(),
            source_evidence_ref=payload.source_evidence_ref,
            idempotency_key=payload.idempotency_key,
            payload_sha256=canonical_sha256(payload),
            created_at="2026-11-28T00:00:00Z",
        )
        self.deadlines[deadline_id] = record
        self.resources[payload.idempotency_key] = deadline_id
        return record

    async def get_deadline(self, deadline_id: str) -> DeadlineRecord:
        self.calls.append("get_deadline")
        return self.deadlines[deadline_id]

    async def prepare_switch(self, payload: DraftCreate) -> DraftRecord:
        self.calls.append("prepare_switch")
        draft_id = f"draft_{payload.idempotency_key}"
        record = DraftRecord(
            draft_id=draft_id,
            contract_id=payload.contract_id,
            plan_id=payload.plan_id,
            catalog_version=payload.catalog_version,
            total_minor=payload.total_minor,
            currency=payload.currency,
            idempotency_key=payload.idempotency_key,
            payload_sha256=canonical_sha256(payload),
            reason_code=payload.reason_code,
            state="PREPARED_DRAFT",
            revision=1,
            created_at="2026-11-28T00:00:00Z",
        )
        self.drafts[draft_id] = record
        self.resources[payload.idempotency_key] = draft_id
        return record

    async def get_draft(self, draft_id: str) -> DraftRecord:
        self.calls.append("get_draft")
        stored = self.drafts[draft_id]
        if self.draft_mismatch:
            return stored.model_copy(update={"total_minor": stored.total_minor + 1})
        return stored

    async def get_action_by_key(self, idempotency_key: str) -> dict[str, Any]:
        self.calls.append("get_action_by_key")
        resource_id = self.resources[idempotency_key]
        return {
            "idempotency_key": idempotency_key,
            "matches": [{"type": "resource", "resource_id": resource_id}],
        }


def _queue_notice(settings: Settings, initialized_env: Any) -> str:
    text = initialized_env.normal_notice.read_text(encoding="utf-8")
    result = ingest_document(
        settings,
        source_id="unit-orchestrator-001",
        source_type="text",
        text=text,
    )
    assert result.run_id is not None
    return result.run_id


def test_prepared_creates_two_verified_action_intents(initialized_env):
    settings = Settings.from_env()
    run_id = _queue_notice(settings, initialized_env)
    tools = FakeTools()

    outcomes = asyncio.run(run_pending_once(settings, tools=tools))
    detail = get_run_detail(settings, run_id)

    assert outcomes == [f"{run_id}:cheaper_complete_plan"]
    assert detail is not None
    assert detail["state"] == "PREPARED"
    assert detail["outcome"] == "cheaper_complete_plan"
    assert detail["comparison"] is not None
    assert [item["type"] for item in detail["actions"]] == [
        "create_deadline",
        "prepare_switch",
    ]
    assert all(item["state"] == "VERIFIED" for item in detail["actions"])
    history = [entry["state"] for entry in detail["checkpoint"]["history"]]
    assert history[:2] == ["PARSING", "VALIDATING"]
    assert "RESEARCHING" in history
    assert history[-1] == "PREPARED"
    assert tools.calls.count("create_deadline") == 1
    assert tools.calls.count("prepare_switch") == 1


def test_no_savings_creates_only_a_deadline(initialized_env):
    settings = Settings.from_env()
    run_id = _queue_notice(settings, initialized_env)
    tools = FakeTools(recurring_minor=960000)

    outcomes = asyncio.run(run_pending_once(settings, tools=tools))
    detail = get_run_detail(settings, run_id)

    assert outcomes == [f"{run_id}:no_savings_above_threshold"]
    assert detail is not None
    assert detail["state"] == "NO_SWITCH_NEEDED"
    assert [item["type"] for item in detail["actions"]] == ["create_deadline"]
    assert tools.calls.count("prepare_switch") == 0


def test_readback_mismatch_never_reaches_prepared(initialized_env):
    settings = Settings.from_env()
    run_id = _queue_notice(settings, initialized_env)
    tools = FakeTools(draft_mismatch=True)

    outcomes = asyncio.run(run_pending_once(settings, tools=tools))
    detail = get_run_detail(settings, run_id)

    assert outcomes == [f"{run_id}:prepare_switch_readback_mismatch"]
    assert detail is not None
    assert detail["state"] == "NEEDS_REVIEW"
    assert detail["actions"][0]["state"] == "VERIFIED"
    assert detail["actions"][1]["state"] == "MISMATCH"


def test_replaying_a_finished_run_reuses_action_intents(initialized_env):
    settings = Settings.from_env()
    run_id = _queue_notice(settings, initialized_env)
    tools = FakeTools()

    asyncio.run(run_pending_once(settings, tools=tools))
    first_calls = list(tools.calls)

    with session(settings.db_path) as connection:
        connection.execute(
            """
            UPDATE runs
            SET state = 'QUEUED', outcome = NULL, revision = 0,
                step_count = 0, checkpoint_json = NULL
            WHERE id = ?
            """,
            (run_id,),
        )

    outcomes = asyncio.run(run_pending_once(settings, tools=tools))
    assert outcomes == [f"{run_id}:cheaper_complete_plan"]
    assert tools.calls.count("create_deadline") == first_calls.count("create_deadline") == 1
    assert tools.calls.count("prepare_switch") == first_calls.count("prepare_switch") == 1
    assert tools.calls.count("get_deadline") == first_calls.count("get_deadline") + 1
    assert tools.calls.count("get_draft") == first_calls.count("get_draft") + 1


def test_step_budget_exhaustion_fails_before_writes(initialized_env, monkeypatch):
    monkeypatch.setenv("MAX_STEPS", "1")
    settings = Settings.from_env()
    run_id = _queue_notice(settings, initialized_env)
    tools = FakeTools()

    outcomes = asyncio.run(run_pending_once(settings, tools=tools))
    detail = get_run_detail(settings, run_id)

    assert outcomes == [f"{run_id}:step_budget_exhausted"]
    assert detail is not None
    assert detail["state"] == "FAILED"
    assert detail["actions"] == []
    assert tools.calls == []

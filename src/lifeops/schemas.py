from __future__ import annotations

import hashlib
import json
from datetime import date
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DraftCreate(StrictModel):
    contract_id: str = Field(min_length=1, max_length=128)
    plan_id: str = Field(min_length=1, max_length=128)
    catalog_version: str = Field(min_length=1, max_length=64)
    total_minor: int = Field(gt=0)
    currency: Literal["INR"] = "INR"
    idempotency_key: str = Field(
        min_length=8,
        max_length=128,
        pattern=r"^[A-Za-z0-9._:-]+$",
    )
    reason_code: str | None = Field(default=None, max_length=128)


class DeadlineCreate(StrictModel):
    obligation_key: str = Field(min_length=1, max_length=128)
    due_date: date
    source_evidence_ref: str = Field(min_length=1, max_length=256)
    idempotency_key: str = Field(
        min_length=8,
        max_length=128,
        pattern=r"^[A-Za-z0-9._:-]+$",
    )


class DraftRecord(StrictModel):
    draft_id: str
    contract_id: str
    plan_id: str
    catalog_version: str
    total_minor: int
    currency: str
    idempotency_key: str
    payload_sha256: str
    reason_code: str | None
    state: str
    revision: int
    created_at: str


class DeadlineRecord(StrictModel):
    deadline_id: str
    obligation_key: str
    due_date: str
    source_evidence_ref: str
    idempotency_key: str
    payload_sha256: str
    created_at: str


class PlanRecord(StrictModel):
    plan_id: str
    provider_id: str
    catalog_version: str
    eligible: bool
    speed_mbps: int
    term_months: int
    recurring_minor: int
    billing_period_months: int
    introductory_period_months: int | None
    post_intro_recurring_minor: int | None
    installation_minor: int
    exit_fee_minor: int
    taxes_minor: int
    other_fees_minor: int
    fee_completeness: Literal["complete", "incomplete", "unknown"]
    valid_until: date
    evidence_ref: str


class QuoteRecord(StrictModel):
    contract_id: str
    provider_id: str
    catalog_version: str
    current_plan_id: str
    total_minor: int
    currency: Literal["INR"]
    renewal_date: date
    evidence_ref: str


def canonical_bytes(model: BaseModel) -> bytes:
    data: dict[str, Any] = model.model_dump(mode="json")
    return json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def canonical_sha256(model: BaseModel) -> str:
    return hashlib.sha256(canonical_bytes(model)).hexdigest()


def canonical_dict_bytes(data: dict[str, Any]) -> bytes:
    return json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def canonical_dict_sha256(data: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_dict_bytes(data)).hexdigest()


class ActionType(str, Enum):
    GET_QUOTE = "get_quote"
    LIST_PLANS = "list_plans"
    CREATE_DEADLINE = "create_deadline"
    GET_DEADLINE = "get_deadline"
    PREPARE_SWITCH = "prepare_switch"
    ACTIVATE_DRAFT = "activate_draft"
    GET_DRAFT = "get_draft"
    GET_ACTIVATION = "get_activation"
    GET_ACTION_BY_KEY = "get_action_by_key"


class ActionProposal(StrictModel):
    run_id: str = Field(min_length=1, max_length=128)
    action_type: str = Field(min_length=1, max_length=64)
    reason_code: str = Field(min_length=1, max_length=128)
    payload_sha256: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    evidence_refs: tuple[str, ...] = Field(default_factory=tuple)


class ActivationCreate(StrictModel):
    draft_id: str = Field(min_length=1, max_length=128)
    draft_revision: int = Field(gt=0)
    approval_ref: str = Field(min_length=1, max_length=128)
    idempotency_key: str = Field(
        min_length=8,
        max_length=128,
        pattern=r"^[A-Za-z0-9._:-]+$",
    )
    catalog_version: str = Field(min_length=1, max_length=64)
    total_minor: int = Field(gt=0)
    currency: Literal["INR"] = "INR"


class ActivationRecord(StrictModel):
    activation_id: str
    draft_id: str
    draft_revision: int
    approval_ref: str
    idempotency_key: str
    payload_sha256: str
    state: str
    created_at: str


class ApprovalCreateRequest(StrictModel):
    run_id: str = Field(min_length=1, max_length=128)
    draft_id: str = Field(min_length=1, max_length=128)
    draft_revision: int = Field(gt=0)
    catalog_version: str = Field(min_length=1, max_length=64)
    total_minor: int = Field(gt=0)
    currency: Literal["INR"] = "INR"


class ActivationRequest(StrictModel):
    run_id: str = Field(min_length=1, max_length=128)
    draft_id: str = Field(min_length=1, max_length=128)
    approval_ref: str = Field(min_length=1, max_length=128)


class ApprovalRecord(StrictModel):
    id: str
    run_id: str
    action_hash: str
    stop_epoch: int
    expiry_at: str
    status: str
    operator_id: str | None
    consumed_action_id: str | None
    terms_json: str | None
    created_at: str


class EvidenceItem(StrictModel):
    field_name: str = Field(min_length=1, max_length=64)
    document_id: str = Field(min_length=1, max_length=128)
    excerpt: str = Field(min_length=1, max_length=400)
    locator: str | None = Field(default=None, max_length=128)


class NoticeFacts(StrictModel):
    schema_version: Literal["notice-facts-v1"] = "notice-facts-v1"
    kind: Literal["renewal", "other", "unknown"]
    provider_id: str | None = Field(default=None, max_length=128)
    contract_reference: str | None = Field(default=None, max_length=128)
    quoted_total_minor: int | None = Field(default=None, ge=0)
    currency: Literal["INR"] | None = None
    renewal_date: date | None = None
    source_evidence: list[EvidenceItem] = Field(default_factory=list)
    conflicts: list[str] = Field(default_factory=list)


class IntakeRequest(StrictModel):
    source_id: str = Field(min_length=1, max_length=128)
    source_type: Literal["text", "eml", "pdf"]
    text: str | None = None
    content_base64: str | None = None
    filename: str | None = Field(default=None, max_length=256)

    @model_validator(mode="after")
    def has_content(self) -> "IntakeRequest":
        if self.text is None and self.content_base64 is None:
            raise ValueError("provide text or content_base64")
        return self


class IntakeResult(StrictModel):
    notice_id: str
    source_id: str
    source_type: str
    content_sha256: str
    status: Literal["VERIFIED", "NEEDS_REVIEW", "REJECTED"]
    duplicate: bool
    run_id: str | None
    adapter: Literal["keyless", "hosted-model", "none"]
    facts: NoticeFacts
    conflicts: list[str]
    missing_fields: list[str]


def empty_notice_facts(kind: Literal["renewal", "other", "unknown"] = "unknown") -> NoticeFacts:
    return NoticeFacts(kind=kind)


def row_to_dict(row: Any) -> dict[str, Any]:
    return dict(row)

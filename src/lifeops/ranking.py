from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable

from lifeops.schemas import PlanRecord, QuoteRecord


@dataclass(frozen=True)
class Candidate:
    plan_id: str
    catalog_version: str
    total_minor: int
    savings_minor: int
    speed_mbps: int
    evidence_ref: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "catalog_version": self.catalog_version,
            "total_minor": self.total_minor,
            "savings_minor": self.savings_minor,
            "speed_mbps": self.speed_mbps,
            "evidence_ref": self.evidence_ref,
        }


@dataclass(frozen=True)
class Rejection:
    plan_id: str
    reason_code: str
    uncertain: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "reason_code": self.reason_code,
            "uncertain": self.uncertain,
        }


@dataclass(frozen=True)
class Ranking:
    outcome: str
    reason_code: str
    selected: Candidate | None
    candidates: tuple[Candidate, ...]
    rejections: tuple[Rejection, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome,
            "reason_code": self.reason_code,
            "selected": self.selected.as_dict() if self.selected else None,
            "candidates": [item.as_dict() for item in self.candidates],
            "rejections": [item.as_dict() for item in self.rejections],
        }


def plan_total_minor(plan: PlanRecord, *, horizon_months: int) -> int | None:
    """Return the comparable total in paise, or None for unsupported pricing."""

    if horizon_months <= 0:
        return None
    if plan.introductory_period_months is None:
        if plan.billing_period_months <= 0:
            return None
        if horizon_months % plan.billing_period_months != 0:
            return None
        periods = horizon_months // plan.billing_period_months
        recurring_total = plan.recurring_minor * periods
    else:
        if plan.billing_period_months != 1:
            return None
        intro = plan.introductory_period_months
        if intro < 0 or intro > horizon_months:
            return None
        if plan.post_intro_recurring_minor is None:
            return None
        recurring_total = (
            plan.recurring_minor * intro
            + plan.post_intro_recurring_minor * (horizon_months - intro)
        )
    total = (
        recurring_total
        + plan.installation_minor
        + plan.exit_fee_minor
        + plan.taxes_minor
        + plan.other_fees_minor
    )
    return total if total > 0 else None


def _review(reason_code: str, rejections: list[Rejection]) -> Ranking:
    return Ranking(
        outcome="NEEDS_REVIEW",
        reason_code=reason_code,
        selected=None,
        candidates=(),
        rejections=tuple(rejections),
    )


def compare_plans(
    *,
    quote: QuoteRecord,
    current_plan_id: str,
    plans: Iterable[PlanRecord],
    requirements: dict[str, Any],
    renewal_total_minor: int,
    min_savings_minor: int,
    renewal_date: date,
    today: date,
) -> Ranking:
    """Rank only complete, eligible plans over a comparable 12-month horizon."""

    rejections: list[Rejection] = []
    candidates: list[Candidate] = []

    horizon = requirements.get("term_months")
    min_speed = requirements.get("min_speed_mbps")
    currency = requirements.get("currency")
    if not isinstance(horizon, int) or horizon <= 0:
        return _review("invalid_term_requirement", rejections)
    if not isinstance(min_speed, int) or min_speed <= 0:
        return _review("invalid_speed_requirement", rejections)
    if currency != "INR" or quote.currency != "INR":
        return _review("unsupported_currency", rejections)
    if renewal_total_minor <= 0:
        return _review("unverified_renewal_total", rejections)

    required_valid_until = max(renewal_date, today)

    for plan in plans:
        if plan.plan_id == current_plan_id:
            rejections.append(Rejection(plan.plan_id, "current_plan", False))
            continue
        if plan.provider_id != quote.provider_id:
            rejections.append(Rejection(plan.plan_id, "provider_mismatch", False))
            continue
        if plan.catalog_version != quote.catalog_version:
            rejections.append(Rejection(plan.plan_id, "catalog_version_mismatch", True))
            continue
        if not plan.eligible:
            rejections.append(Rejection(plan.plan_id, "ineligible", False))
            continue
        if plan.speed_mbps < min_speed:
            rejections.append(Rejection(plan.plan_id, "speed_below_minimum", False))
            continue
        if plan.term_months != horizon:
            rejections.append(Rejection(plan.plan_id, "term_mismatch", False))
            continue
        if plan.valid_until < required_valid_until:
            rejections.append(Rejection(plan.plan_id, "offer_expired_before_renewal", True))
            continue
        if plan.fee_completeness != "complete":
            rejections.append(Rejection(plan.plan_id, "incomplete_fee_evidence", True))
            continue

        total = plan_total_minor(plan, horizon_months=horizon)
        if total is None:
            rejections.append(Rejection(plan.plan_id, "unsupported_pricing_pattern", True))
            continue
        candidates.append(
            Candidate(
                plan_id=plan.plan_id,
                catalog_version=plan.catalog_version,
                total_minor=total,
                savings_minor=renewal_total_minor - total,
                speed_mbps=plan.speed_mbps,
                evidence_ref=plan.evidence_ref,
            )
        )

    candidates.sort(key=lambda item: (item.total_minor, -item.speed_mbps, item.plan_id))
    if not candidates:
        if any(item.uncertain for item in rejections):
            return _review("incomplete_comparison_evidence", rejections)
        return Ranking(
            outcome="NO_SWITCH_NEEDED",
            reason_code="no_eligible_alternative",
            selected=None,
            candidates=(),
            rejections=tuple(rejections),
        )

    best = candidates[0]
    if best.savings_minor < min_savings_minor:
        return Ranking(
            outcome="NO_SWITCH_NEEDED",
            reason_code="no_savings_above_threshold",
            selected=None,
            candidates=tuple(candidates),
            rejections=tuple(rejections),
        )
    return Ranking(
        outcome="PREPARED",
        reason_code="cheaper_complete_plan",
        selected=best,
        candidates=tuple(candidates),
        rejections=tuple(rejections),
    )

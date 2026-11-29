from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from lifeops.db import session
from lifeops.schemas import NoticeFacts


REQUIRED_FIELDS = (
    "provider_id",
    "contract_reference",
    "quoted_total_minor",
    "renewal_date",
)


@dataclass(frozen=True)
class Verification:
    verified: bool
    contract_id: str | None = None
    conflicts: tuple[str, ...] = field(default_factory=tuple)
    missing_fields: tuple[str, ...] = field(default_factory=tuple)


def validate_evidence(facts: NoticeFacts, source_text: str) -> tuple[list[str], list[str]]:
    conflicts = list(facts.conflicts)
    missing: list[str] = []

    for field_name in REQUIRED_FIELDS:
        if getattr(facts, field_name) is None:
            missing.append(field_name)
    if facts.currency is None:
        missing.append("currency")

    evidence_fields = {item.field_name for item in facts.source_evidence}
    for field_name in REQUIRED_FIELDS:
        if getattr(facts, field_name) is not None and field_name not in evidence_fields:
            missing.append(f"evidence:{field_name}")

    for item in facts.source_evidence:
        if not item.excerpt.strip():
            conflicts.append(f"empty_evidence:{item.field_name}")
        elif item.excerpt not in source_text:
            conflicts.append(f"evidence_not_in_source:{item.field_name}")
        if len(item.excerpt) > 400:
            conflicts.append(f"evidence_too_long:{item.field_name}")

    return sorted(set(conflicts)), sorted(set(missing))


def load_known_contract(
    agent_db: Path,
    *,
    contract_reference: str | None,
    provider_id: str | None,
) -> dict[str, Any] | None:
    with session(agent_db) as connection:
        if contract_reference:
            row = connection.execute(
                "SELECT * FROM contracts WHERE contract_reference = ?",
                (contract_reference,),
            ).fetchone()
        elif provider_id:
            rows = connection.execute(
                "SELECT * FROM contracts WHERE provider_id = ?",
                (provider_id,),
            ).fetchall()
            row = rows[0] if len(rows) == 1 else None
        else:
            row = None
    return dict(row) if row is not None else None


def load_trusted_quote(sandbox_db: Path, contract_id: str) -> dict[str, Any] | None:
    with session(sandbox_db) as connection:
        row = connection.execute(
            "SELECT * FROM quotes WHERE contract_id = ?",
            (contract_id,),
        ).fetchone()
    return dict(row) if row is not None else None


def verify_facts(
    facts: NoticeFacts,
    *,
    agent_db: Path,
    sandbox_db: Path,
    source_text: str,
) -> Verification:
    conflicts, missing = validate_evidence(facts, source_text)
    if facts.kind != "renewal":
        conflicts.append("not_renewal_notice")

    contract = load_known_contract(
        agent_db,
        contract_reference=facts.contract_reference,
        provider_id=facts.provider_id,
    )
    if contract is None:
        missing.append("known_contract")
        return Verification(
            verified=False,
            conflicts=tuple(sorted(set(conflicts))),
            missing_fields=tuple(sorted(set(missing))),
        )

    contract_id = str(contract["id"])
    if facts.provider_id and facts.provider_id != contract["provider_id"]:
        conflicts.append("provider_mismatch")
    if facts.contract_reference and facts.contract_reference != contract["contract_reference"]:
        conflicts.append("contract_reference_mismatch")

    quote = load_trusted_quote(sandbox_db, contract_id)
    if quote is None:
        missing.append("trusted_quote")
        return Verification(
            verified=False,
            contract_id=contract_id,
            conflicts=tuple(sorted(set(conflicts))),
            missing_fields=tuple(sorted(set(missing))),
        )

    if facts.currency and facts.currency != quote["currency"]:
        conflicts.append("currency_mismatch")
    if facts.quoted_total_minor is not None and facts.quoted_total_minor != quote["total_minor"]:
        conflicts.append("quote_amount_mismatch")
    if facts.renewal_date is not None:
        fact_date = facts.renewal_date.isoformat()
        if fact_date not in {quote["renewal_date"], contract["renewal_date"]}:
            conflicts.append("renewal_date_mismatch")

    verified = not conflicts and not missing
    return Verification(
        verified=verified,
        contract_id=contract_id,
        conflicts=tuple(sorted(set(conflicts))),
        missing_fields=tuple(sorted(set(missing))),
    )



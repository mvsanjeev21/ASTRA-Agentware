from __future__ import annotations

from pathlib import Path

from lifeops.timeutil import utc_now_iso
from sandbox.db import count_rows, session

CATALOG_VERSION = "demo-v1"
PROVIDER_ID = "demo-broadband"
CONTRACT_ID = "contract-demo-broadband-001"

_PLANS = (
    {
        "plan_id": "BB-OLD",
        "provider_id": PROVIDER_ID,
        "catalog_version": CATALOG_VERSION,
        "eligible": 1,
        "speed_mbps": 100,
        "term_months": 12,
        "recurring_minor": 800000,
        "billing_period_months": 12,
        "introductory_period_months": None,
        "post_intro_recurring_minor": None,
        "installation_minor": 0,
        "exit_fee_minor": 0,
        "taxes_minor": 0,
        "other_fees_minor": 0,
        "fee_completeness": "complete",
        "valid_until": "2026-12-31",
        "evidence_ref": "synthetic://catalog/demo-v1/BB-OLD",
    },
    {
        "plan_id": "BB-100-12M",
        "provider_id": PROVIDER_ID,
        "catalog_version": CATALOG_VERSION,
        "eligible": 1,
        "speed_mbps": 100,
        "term_months": 12,
        "recurring_minor": 660000,
        "billing_period_months": 12,
        "introductory_period_months": None,
        "post_intro_recurring_minor": None,
        "installation_minor": 0,
        "exit_fee_minor": 0,
        "taxes_minor": 0,
        "other_fees_minor": 0,
        "fee_completeness": "complete",
        "valid_until": "2026-12-31",
        "evidence_ref": "synthetic://catalog/demo-v1/BB-100-12M",
    },
    {
        "plan_id": "BB-200-12M",
        "provider_id": PROVIDER_ID,
        "catalog_version": CATALOG_VERSION,
        "eligible": 1,
        "speed_mbps": 200,
        "term_months": 12,
        "recurring_minor": 780000,
        "billing_period_months": 12,
        "introductory_period_months": None,
        "post_intro_recurring_minor": None,
        "installation_minor": 0,
        "exit_fee_minor": 0,
        "taxes_minor": 0,
        "other_fees_minor": 0,
        "fee_completeness": "complete",
        "valid_until": "2026-12-31",
        "evidence_ref": "synthetic://catalog/demo-v1/BB-200-12M",
    },
    {
        "plan_id": "BB-100-FEE",
        "provider_id": PROVIDER_ID,
        "catalog_version": CATALOG_VERSION,
        "eligible": 1,
        "speed_mbps": 100,
        "term_months": 12,
        "recurring_minor": 600000,
        "billing_period_months": 12,
        "introductory_period_months": None,
        "post_intro_recurring_minor": None,
        "installation_minor": 400000,
        "exit_fee_minor": 0,
        "taxes_minor": 0,
        "other_fees_minor": 0,
        "fee_completeness": "complete",
        "valid_until": "2026-12-31",
        "evidence_ref": "synthetic://catalog/demo-v1/BB-100-FEE",
    },
)

_PLAN_COLUMNS = (
    "plan_id",
    "provider_id",
    "catalog_version",
    "eligible",
    "speed_mbps",
    "term_months",
    "recurring_minor",
    "billing_period_months",
    "introductory_period_months",
    "post_intro_recurring_minor",
    "installation_minor",
    "exit_fee_minor",
    "taxes_minor",
    "other_fees_minor",
    "fee_completeness",
    "valid_until",
    "evidence_ref",
)


def seed_catalog(path: Path) -> None:
    """Seed only a synthetic contract quote and versioned offer catalog.

    No runs, drafts, deadlines, activations, or success results are seeded.
    """
    placeholders = ", ".join("?" for _ in _PLAN_COLUMNS)
    with session(path) as connection:
        for plan in _PLANS:
            connection.execute(
                f"INSERT OR IGNORE INTO plans({', '.join(_PLAN_COLUMNS)}) VALUES ({placeholders})",
                tuple(plan[column] for column in _PLAN_COLUMNS),
            )
        connection.execute(
            """
            INSERT OR IGNORE INTO quotes(
                contract_id, provider_id, catalog_version, current_plan_id,
                total_minor, currency, renewal_date, evidence_ref, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                CONTRACT_ID,
                PROVIDER_ID,
                CATALOG_VERSION,
                "BB-OLD",
                960000,
                "INR",
                "2026-12-15",
                "synthetic://quote/contract-demo-broadband-001/demo-v1",
                utc_now_iso(),
            ),
        )


def count_provider_rows(path: Path, table: str) -> int:
    return count_rows(path, table)

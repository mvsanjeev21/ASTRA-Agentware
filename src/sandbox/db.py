from __future__ import annotations

from pathlib import Path

from lifeops.db import session
from lifeops.timeutil import utc_now_iso


SCHEMA_VERSION = "phase3-v1"

_SANDBOX_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS plans (
    plan_id TEXT NOT NULL,
    provider_id TEXT NOT NULL,
    catalog_version TEXT NOT NULL,
    eligible INTEGER NOT NULL CHECK (eligible IN (0, 1)),
    speed_mbps INTEGER NOT NULL CHECK (speed_mbps > 0),
    term_months INTEGER NOT NULL CHECK (term_months > 0),
    recurring_minor INTEGER NOT NULL CHECK (recurring_minor >= 0),
    billing_period_months INTEGER NOT NULL CHECK (billing_period_months > 0),
    introductory_period_months INTEGER,
    post_intro_recurring_minor INTEGER,
    installation_minor INTEGER NOT NULL DEFAULT 0 CHECK (installation_minor >= 0),
    exit_fee_minor INTEGER NOT NULL DEFAULT 0 CHECK (exit_fee_minor >= 0),
    taxes_minor INTEGER NOT NULL DEFAULT 0 CHECK (taxes_minor >= 0),
    other_fees_minor INTEGER NOT NULL DEFAULT 0 CHECK (other_fees_minor >= 0),
    fee_completeness TEXT NOT NULL CHECK (fee_completeness IN ('complete', 'incomplete', 'unknown')),
    valid_until TEXT NOT NULL,
    evidence_ref TEXT NOT NULL,
    PRIMARY KEY (provider_id, plan_id, catalog_version)
);

CREATE TABLE IF NOT EXISTS quotes (
    contract_id TEXT PRIMARY KEY,
    provider_id TEXT NOT NULL,
    catalog_version TEXT NOT NULL,
    current_plan_id TEXT NOT NULL,
    total_minor INTEGER NOT NULL CHECK (total_minor > 0),
    currency TEXT NOT NULL CHECK (currency = 'INR'),
    renewal_date TEXT NOT NULL,
    evidence_ref TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS drafts (
    draft_id TEXT PRIMARY KEY,
    contract_id TEXT NOT NULL,
    plan_id TEXT NOT NULL,
    catalog_version TEXT NOT NULL,
    total_minor INTEGER NOT NULL CHECK (total_minor > 0),
    currency TEXT NOT NULL CHECK (currency = 'INR'),
    idempotency_key TEXT NOT NULL UNIQUE,
    payload_sha256 TEXT NOT NULL,
    reason_code TEXT,
    state TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS deadlines (
    deadline_id TEXT PRIMARY KEY,
    obligation_key TEXT NOT NULL UNIQUE,
    due_date TEXT NOT NULL,
    source_evidence_ref TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    payload_sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS activations (
    activation_id TEXT PRIMARY KEY,
    draft_id TEXT NOT NULL,
    draft_revision INTEGER NOT NULL,
    approval_ref TEXT NOT NULL UNIQUE,
    idempotency_key TEXT NOT NULL UNIQUE,
    payload_sha256 TEXT NOT NULL,
    state TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS test_faults (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

_COUNTABLE_TABLES = {"plans", "quotes", "drafts", "deadlines", "activations"}


def init_sandbox_db(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with session(path) as connection:
        connection.executescript(_SANDBOX_SCHEMA)
        connection.execute(
            """
            INSERT INTO meta(key, value) VALUES ('schema_version', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (SCHEMA_VERSION,),
        )


def count_rows(path: Path, table: str) -> int:
    if table not in _COUNTABLE_TABLES:
        raise ValueError(f"unknown table: {table}")
    with session(path) as connection:
        row = connection.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()
        return int(row["n"])


def touch_updated_at() -> str:
    return utc_now_iso()

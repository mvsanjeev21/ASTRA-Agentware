from __future__ import annotations

import json
from pathlib import Path

from lifeops.db import session
from lifeops.timeutil import utc_now_iso


SCHEMA_VERSION = "phase3-v1"

DEMO_CONTRACT = {
    "id": "contract-demo-broadband-001",
    "contract_reference": "DEMO-BB-2026-001",
    "synthetic_household_id": "household-synthetic-001",
    "provider_id": "demo-broadband",
    "previous_total_minor": 720000,
    "current_plan_id": "BB-OLD",
    "renewal_date": "2026-12-15",
    "requirements_json": json.dumps(
        {"min_speed_mbps": 100, "term_months": 12, "currency": "INR"},
        sort_keys=True,
        separators=(",", ":"),
    ),
}

_AGENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notices (
    id TEXT PRIMARY KEY,
    source_namespace TEXT NOT NULL,
    source_id TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    received_at TEXT NOT NULL,
    source_type TEXT NOT NULL,
    raw_ref TEXT,
    UNIQUE (source_namespace, source_id)
);

CREATE TABLE IF NOT EXISTS contracts (
    id TEXT PRIMARY KEY,
    contract_reference TEXT NOT NULL UNIQUE,
    synthetic_household_id TEXT NOT NULL,
    provider_id TEXT NOT NULL,
    previous_total_minor INTEGER NOT NULL CHECK (previous_total_minor >= 0),
    current_plan_id TEXT NOT NULL,
    renewal_date TEXT NOT NULL,
    requirements_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS obligations (
    id TEXT PRIMARY KEY,
    contract_id TEXT NOT NULL REFERENCES contracts(id),
    notice_id TEXT REFERENCES notices(id),
    due_date TEXT NOT NULL,
    facts_json TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    fingerprint TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    obligation_id TEXT REFERENCES obligations(id),
    state TEXT NOT NULL,
    outcome TEXT,
    revision INTEGER NOT NULL DEFAULT 0,
    step_count INTEGER NOT NULL DEFAULT 0,
    deadline_at TEXT,
    stop_epoch INTEGER NOT NULL DEFAULT 0,
    lease TEXT,
    lease_expires_at TEXT,
    reconciliation_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS comparisons (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id),
    catalog_version TEXT NOT NULL,
    facts_json TEXT NOT NULL,
    costs_json TEXT NOT NULL,
    rejection_reasons_json TEXT NOT NULL,
    evidence_refs_json TEXT NOT NULL,
    computed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS actions (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id),
    type TEXT NOT NULL,
    canonical_args_hash TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    state TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    provider_ref TEXT,
    result_json TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY,
    action_hash TEXT NOT NULL,
    run_id TEXT NOT NULL REFERENCES runs(id),
    stop_epoch INTEGER NOT NULL,
    expiry_at TEXT NOT NULL,
    status TEXT NOT NULL,
    operator_id TEXT,
    consumed_action_id TEXT,
    terms_json TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    action_id TEXT,
    timestamp TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    correlation_id TEXT
);

CREATE INDEX IF NOT EXISTS ix_audit_events_run_id ON audit_events(run_id, id);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

_PHASE1_SCHEMA = """
CREATE TABLE IF NOT EXISTS intake_results (
    id TEXT PRIMARY KEY,
    notice_id TEXT NOT NULL REFERENCES notices(id),
    source_id TEXT NOT NULL,
    source_namespace TEXT NOT NULL,
    source_type TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('VERIFIED', 'NEEDS_REVIEW', 'REJECTED')),
    duplicate INTEGER NOT NULL CHECK (duplicate IN (0, 1)),
    run_id TEXT REFERENCES runs(id),
    adapter TEXT NOT NULL,
    facts_json TEXT NOT NULL,
    conflicts_json TEXT NOT NULL,
    missing_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (source_namespace, source_id, content_sha256)
);
"""

_COUNTABLE_TABLES = {
    "notices",
    "contracts",
    "obligations",
    "runs",
    "comparisons",
    "actions",
    "approvals",
    "audit_events",
    "settings",
    "intake_results",
}


def _ensure_column(connection, table: str, column: str, declaration: str) -> None:
    columns = {
        row["name"] for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
    }
    if column not in columns:
        connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")


def init_agent_db(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    now = utc_now_iso()
    with session(path) as connection:
        connection.executescript(_AGENT_SCHEMA)
        _ensure_column(connection, "runs", "trigger_key", "TEXT")
        _ensure_column(
            connection,
            "runs",
            "trigger_type",
            "TEXT NOT NULL DEFAULT 'notice'",
        )
        _ensure_column(connection, "runs", "checkpoint_json", "TEXT")
        _ensure_column(connection, "runs", "lease_expires_at", "TEXT")
        _ensure_column(connection, "runs", "reconciliation_json", "TEXT")
        _ensure_column(connection, "approvals", "consumed_action_id", "TEXT")
        _ensure_column(connection, "approvals", "terms_json", "TEXT")
        connection.executescript(_PHASE1_SCHEMA)
        connection.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS ux_runs_trigger_key
            ON runs(trigger_key) WHERE trigger_key IS NOT NULL
            """
        )
        connection.execute(
            """
            INSERT INTO meta(key, value) VALUES ('schema_version', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (SCHEMA_VERSION,),
        )
        for key, value in (
            ("stop_enabled", "false"),
            ("stop_epoch", "0"),
            ("timezone", "Asia/Kolkata"),
            ("model_mode", "keyless"),
        ):
            connection.execute(
                "INSERT OR IGNORE INTO settings(key, value, updated_at) VALUES (?, ?, ?)",
                (key, value, now),
            )


def seed_contract(path: Path) -> None:
    with session(path) as connection:
        connection.execute(
            """
            INSERT OR IGNORE INTO contracts(
                id, contract_reference, synthetic_household_id, provider_id,
                previous_total_minor, current_plan_id, renewal_date,
                requirements_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                DEMO_CONTRACT["id"],
                DEMO_CONTRACT["contract_reference"],
                DEMO_CONTRACT["synthetic_household_id"],
                DEMO_CONTRACT["provider_id"],
                DEMO_CONTRACT["previous_total_minor"],
                DEMO_CONTRACT["current_plan_id"],
                DEMO_CONTRACT["renewal_date"],
                DEMO_CONTRACT["requirements_json"],
                utc_now_iso(),
            ),
        )


def count_rows(path: Path, table: str) -> int:
    if table not in _COUNTABLE_TABLES:
        raise ValueError(f"unknown table: {table}")
    with session(path) as connection:
        row = connection.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()
        return int(row["n"])

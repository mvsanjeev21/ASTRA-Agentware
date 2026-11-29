from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from lifeops.db import session
from lifeops.timeutil import utc_now_iso


ALLOWED_KEYS = frozenset(
    {
        "action_id",
        "action_type",
        "approval_ref",
        "approval_state",
        "attempts",
        "catalog_version",
        "correlation_id",
        "decision",
        "detail",
        "effect",
        "error_code",
        "evidence_refs",
        "event_type",
        "expiry_at",
        "id",
        "idempotency_key",
        "latency_ms",
        "outcome",
        "payload_sha256",
        "plan_id",
        "policy_reason",
        "provider_ref",
        "payload",
        "reason_code",
        "recovery_action",
        "resource_id",
        "result_status",
        "run_id",
        "state_after",
        "state_before",
        "stop_epoch",
        "stop_enabled",
        "timestamp",
        "tool",
        "total_minor",
        "verification",
        "verified_at",
    }
)

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_SECRET_RE = re.compile(
    r"(?i)(bearer\s+[A-Za-z0-9._~+/-]{8,}|(?:token|secret|password|api[_-]?key)\s*[:=]\s*[^\s,;]+)"
)


def _redact(value: Any) -> Any:
    if isinstance(value, str):
        value = _EMAIL_RE.sub("[redacted-email]", value)
        return _SECRET_RE.sub("[redacted-secret]", value)
    if isinstance(value, Mapping):
        return {str(key): _redact(item) for key, item in value.items() if str(key) in ALLOWED_KEYS}
    if isinstance(value, (list, tuple)):
        return [_redact(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return None


def safe_payload(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    """Allowlist and redact fields before they can reach durable audit storage."""

    return _redact(payload or {})  # type: ignore[return-value]


def _json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def insert_event(
    connection: sqlite3.Connection,
    *,
    run_id: str | None,
    event_type: str,
    payload: Mapping[str, Any] | None = None,
    action_id: str | None = None,
    correlation_id: str | None = None,
    timestamp: str | None = None,
) -> int:
    cursor = connection.execute(
        """
        INSERT INTO audit_events(
            run_id, action_id, timestamp, event_type, payload_json, correlation_id
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            action_id,
            timestamp or utc_now_iso(),
            event_type,
            _json(safe_payload(payload)),
            correlation_id,
        ),
    )
    return int(cursor.lastrowid or 0)


def emit(
    path: Path,
    *,
    run_id: str | None,
    event_type: str,
    payload: Mapping[str, Any] | None = None,
    action_id: str | None = None,
    correlation_id: str | None = None,
    timestamp: str | None = None,
) -> int:
    with session(path) as connection:
        return insert_event(
            connection,
            run_id=run_id,
            event_type=event_type,
            payload=payload,
            action_id=action_id,
            correlation_id=correlation_id,
            timestamp=timestamp,
        )


def list_events(
    path: Path,
    *,
    run_id: str | None = None,
    after: int = 0,
    limit: int = 200,
) -> list[dict[str, Any]]:
    bounded = max(1, min(int(limit), 500))
    query = "SELECT * FROM audit_events WHERE id > ?"
    params: list[Any] = [int(after)]
    if run_id is not None:
        query += " AND run_id = ?"
        params.append(run_id)
    query += " ORDER BY id ASC LIMIT ?"
    params.append(bounded)
    with session(path) as connection:
        rows = connection.execute(query, params).fetchall()
    return [
        {
            "id": int(row["id"]),
            "run_id": row["run_id"],
            "action_id": row["action_id"],
            "timestamp": row["timestamp"],
            "event_type": row["event_type"],
            "payload": json.loads(row["payload_json"]),
            "correlation_id": row["correlation_id"],
        }
        for row in rows
    ]


def export_jsonl(path: Path, run_id: str, *, limit: int = 5000) -> str:
    events: Iterable[dict[str, Any]] = list_events(path, run_id=run_id, limit=limit)
    lines = [_json(safe_payload(event)) for event in events]
    return "\n".join(lines) + ("\n" if lines else "")


def utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

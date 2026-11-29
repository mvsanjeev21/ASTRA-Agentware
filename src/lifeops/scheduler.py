from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from typing import Callable, Iterable

from lifeops.config import Settings
from lifeops.control import read_latch
from lifeops.db import session
from lifeops.timeutil import utc_now_iso


Clock = Callable[[], datetime]


def _stable_run_id(trigger_key: str) -> str:
    value = uuid.uuid5(uuid.NAMESPACE_URL, f"lifeops:run:{trigger_key}")
    return f"run_{value.hex}"


def check_due(settings: Settings, *, now: datetime | None = None, clock: Clock | None = None) -> list[str]:
    """Create durable QUEUED runs for due renewal windows without executing them."""
    if read_latch(settings).stop_enabled:
        return []
    current = (clock or (lambda: now or datetime.now(timezone.utc)))()
    today = current.date() if current.tzinfo else current.replace(tzinfo=timezone.utc).date()
    created: list[str] = []
    timestamp = utc_now_iso()

    with session(settings.db_path) as connection:
        contracts = connection.execute(
            "SELECT id, renewal_date FROM contracts ORDER BY id"
        ).fetchall()
        for contract in contracts:
            due_date = date.fromisoformat(str(contract["renewal_date"]))
            if due_date > today:
                continue
            trigger_key = f"due:{contract['id']}:{due_date.isoformat()}"
            run_id = _stable_run_id(trigger_key)
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO runs(
                    id, obligation_id, state, outcome, revision, step_count,
                    deadline_at, stop_epoch, created_at, updated_at,
                    trigger_key, trigger_type
                ) VALUES (?, NULL, 'QUEUED', NULL, 0, 0, ?, 0, ?, ?, ?, 'due')
                """,
                (run_id, due_date.isoformat(), timestamp, timestamp, trigger_key),
            )
            if cursor.rowcount:
                created.append(run_id)
    return created


def list_runs(settings: Settings) -> Iterable[dict[str, object]]:
    with session(settings.db_path) as connection:
        rows = connection.execute(
            """
            SELECT id, obligation_id, state, outcome, trigger_key, trigger_type,
                   created_at, updated_at
            FROM runs ORDER BY created_at DESC, id DESC
            """
        ).fetchall()
    return [dict(row) for row in rows]

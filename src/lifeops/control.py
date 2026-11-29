from __future__ import annotations

import asyncio
import sqlite3
import threading
from dataclasses import dataclass, field
from typing import Any

from lifeops.audit import insert_event
from lifeops.config import Settings
from lifeops.db import session
from lifeops.timeutil import utc_now_iso


ACTIVE_STATES = frozenset(
    {
        "PARSING",
        "VALIDATING",
        "RESEARCHING",
        "PLANNING",
        "POLICY_CHECK",
        "EXECUTING",
        "VERIFYING",
    }
)
PENDING_STATES = frozenset(ACTIVE_STATES | {"STOP_REQUESTED", "NEEDS_RECONCILIATION"})
UNCERTAIN_ACTION_STATES = frozenset({"PLANNED", "DISPATCHED", "UNKNOWN"})


class AdmissionDenied(RuntimeError):
    def __init__(self, reason_code: str) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code


@dataclass(frozen=True)
class Latch:
    stop_enabled: bool
    stop_epoch: int


@dataclass(frozen=True)
class ControlState:
    stop_enabled: bool
    stop_epoch: int
    active_runs: int
    uncertain_actions: int
    cancellable_tasks: int
    can_resume: bool


class TaskRegistry:
    """In-memory registry of cancellable run tasks for one backend process."""

    def __init__(self) -> None:
        self._tasks: set[asyncio.Task[Any]] = set()

    def add(self, task: asyncio.Task[Any]) -> None:
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def discard(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)

    def count(self) -> int:
        return sum(1 for task in self._tasks if not task.done())

    def cancel_all(self) -> int:
        cancelled = 0
        for task in tuple(self._tasks):
            if not task.done():
                task.cancel()
                cancelled += 1
        return cancelled


@dataclass
class ControlCoordinator:
    """Single-process admission coordinator shared by API, worker and tools."""

    settings: Settings
    tasks: TaskRegistry = field(default_factory=TaskRegistry)
    _lock: threading.RLock = field(default_factory=threading.RLock)
    _in_flight: int = 0

    @property
    def in_flight(self) -> int:
        with self._lock:
            return self._in_flight

    def check_admission(self, expected_epoch: int) -> None:
        """Admit one operation and hold a count until it finishes or is cancelled."""

        with self._lock:
            assert_admission(self.settings, expected_epoch)
            self._in_flight += 1

    def finish_dispatch(self) -> None:
        with self._lock:
            self._in_flight = max(0, self._in_flight - 1)

    def request_stop(
        self,
        *,
        reason: str = "operator_stop",
        correlation_id: str | None = None,
    ) -> tuple[Latch, int]:
        with self._lock:
            latch = request_stop(
                self.settings, reason=reason, correlation_id=correlation_id
            )
            cancelled = self.tasks.cancel_all()
            return latch, cancelled

    def resume(self, *, correlation_id: str | None = None) -> tuple[bool, Latch, str]:
        with self._lock:
            return resume(self.settings, correlation_id=correlation_id)


def _setting(connection: sqlite3.Connection, key: str, default: str) -> str:
    row = connection.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row is not None else default


def read_latch(settings: Settings) -> Latch:
    with session(settings.db_path) as connection:
        enabled = _setting(connection, "stop_enabled", "false").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        try:
            epoch = int(_setting(connection, "stop_epoch", "0"))
        except ValueError:
            epoch = 0
    return Latch(stop_enabled=enabled, stop_epoch=epoch)


def assert_admission(settings: Settings, expected_epoch: int) -> None:
    """Fail closed if the global latch changed or the run has a stale epoch."""

    latch = read_latch(settings)
    if latch.stop_enabled:
        raise AdmissionDenied("stop_latch_active")
    if int(expected_epoch or 0) != latch.stop_epoch:
        raise AdmissionDenied("stop_epoch_changed")


def request_stop(
    settings: Settings,
    *,
    reason: str = "operator_stop",
    correlation_id: str | None = None,
) -> Latch:
    now = utc_now_iso()
    with session(settings.db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        current_epoch = int(_setting(connection, "stop_epoch", "0"))
        next_epoch = current_epoch + 1
        connection.execute(
            "UPDATE settings SET value = 'true', updated_at = ? WHERE key = 'stop_enabled'",
            (now,),
        )
        connection.execute(
            "UPDATE settings SET value = ?, updated_at = ? WHERE key = 'stop_epoch'",
            (str(next_epoch), now),
        )
        invalidated = int(
            connection.execute(
                """
                SELECT COUNT(*) AS n FROM approvals
                WHERE status IN ('PENDING_APPROVAL', 'APPROVED')
                """
            ).fetchone()["n"]
        )
        if invalidated:
            connection.execute(
                """
                UPDATE approvals SET status = 'STALE'
                WHERE status IN ('PENDING_APPROVAL', 'APPROVED')
                """
            )
        insert_event(
            connection,
            run_id=None,
            event_type="stop.requested",
            payload={
                "detail": reason[:128],
                "stop_enabled": True,
                "stop_epoch": next_epoch,
            },
            correlation_id=correlation_id,
            timestamp=now,
        )
    return Latch(stop_enabled=True, stop_epoch=next_epoch)


def resume(
    settings: Settings,
    *,
    correlation_id: str | None = None,
) -> tuple[bool, Latch, str]:
    """Clear the latch only when no run or action is waiting on reconciliation."""

    with session(settings.db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        placeholders = ", ".join("?" for _ in PENDING_STATES)
        active = int(
            connection.execute(
                f"SELECT COUNT(*) AS n FROM runs WHERE state IN ({placeholders})",
                tuple(PENDING_STATES),
            ).fetchone()["n"]
        )
        uncertain = int(
            connection.execute(
                "SELECT COUNT(*) AS n FROM actions WHERE state IN ('DISPATCHED', 'UNKNOWN')"
            ).fetchone()["n"]
        )
        latch = Latch(
            stop_enabled=_setting(connection, "stop_enabled", "false").lower()
            in {"1", "true", "yes", "on"},
            stop_epoch=int(_setting(connection, "stop_epoch", "0")),
        )
        if active or uncertain:
            reason = "unsafe_to_resume"
            insert_event(
                connection,
                run_id=None,
                event_type="resume.denied",
                payload={
                    "error_code": reason,
                    "stop_epoch": latch.stop_epoch,
                    "detail": f"active_runs={active}, uncertain_actions={uncertain}",
                },
                correlation_id=correlation_id,
            )
            return False, latch, reason
        now = utc_now_iso()
        connection.execute(
            "UPDATE settings SET value = 'false', updated_at = ? WHERE key = 'stop_enabled'",
            (now,),
        )
        insert_event(
            connection,
            run_id=None,
            event_type="resume.acknowledged",
            payload={"stop_enabled": False, "stop_epoch": latch.stop_epoch},
            correlation_id=correlation_id,
            timestamp=now,
        )
    return True, Latch(stop_enabled=False, stop_epoch=latch.stop_epoch), "resumed"


def control_state(settings: Settings, *, cancellable_tasks: int = 0) -> ControlState:
    latch = read_latch(settings)
    with session(settings.db_path) as connection:
        placeholders = ", ".join("?" for _ in PENDING_STATES)
        active = int(
            connection.execute(
                f"SELECT COUNT(*) AS n FROM runs WHERE state IN ({placeholders})",
                tuple(PENDING_STATES),
            ).fetchone()["n"]
        )
        action_placeholders = ", ".join("?" for _ in UNCERTAIN_ACTION_STATES)
        uncertain = int(
            connection.execute(
                f"SELECT COUNT(*) AS n FROM actions WHERE state IN ({action_placeholders})",
                tuple(UNCERTAIN_ACTION_STATES),
            ).fetchone()["n"]
        )
    return ControlState(
        stop_enabled=latch.stop_enabled,
        stop_epoch=latch.stop_epoch,
        active_runs=active,
        uncertain_actions=uncertain,
        cancellable_tasks=cancellable_tasks,
        can_resume=not latch.stop_enabled or (active == 0 and uncertain == 0),
    )

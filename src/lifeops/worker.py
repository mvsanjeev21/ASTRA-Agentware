from __future__ import annotations

import asyncio
import shutil
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable

from lifeops.config import Settings
from lifeops.control import ControlCoordinator, read_latch
from lifeops.ingest import ingest_document
from lifeops.orchestrator import claim_next_run, execute_claimed_run
from lifeops.tools import SandboxToolDispatcher


Clock = Callable[[], Any]
ToolsFactory = Callable[[Settings], Any]

_SOURCE_TYPES = {".txt": "text", ".eml": "eml", ".pdf": "pdf"}


def default_tools_factory(settings: Settings) -> SandboxToolDispatcher:
    return SandboxToolDispatcher(settings)


async def run_pending_once(
    settings: Settings,
    *,
    tools: Any | None = None,
    tools_factory: ToolsFactory = default_tools_factory,
    clock: Clock | None = None,
    coordinator: ControlCoordinator | None = None,
) -> list[str]:
    """Claim and execute every currently queued run, one at a time."""

    coordinator = coordinator or ControlCoordinator(settings)
    dispatcher = tools if tools is not None else tools_factory(settings)
    manage_lifecycle = tools is None
    outcomes: list[str] = []
    try:
        if manage_lifecycle and hasattr(dispatcher, "__aenter__"):
            await dispatcher.__aenter__()
        while not read_latch(settings).stop_enabled:
            run = claim_next_run(settings, clock=clock)
            if run is None:
                break
            outcome = await execute_claimed_run(
                settings, run, dispatcher, clock=clock, coordinator=coordinator
            )
            outcomes.append(f"{run['id']}:{outcome}")
        return outcomes
    finally:
        if manage_lifecycle and hasattr(dispatcher, "__aexit__"):
            await dispatcher.__aexit__(None, None, None)


def watch_inbox_once(
    settings: Settings,
    seen_sizes: dict[str, int],
) -> list[str]:
    """Ingest stable files dropped into the local inbox. No external access."""

    inbox = settings.inbox_dir
    if not inbox.is_dir():
        return []
    processed = inbox / "processed"
    created: list[str] = []
    for path in sorted(inbox.iterdir()):
        if not path.is_file() or path.suffix.lower() not in _SOURCE_TYPES:
            continue
        size = path.stat().st_size
        name = path.name
        if seen_sizes.get(name) != size:
            seen_sizes[name] = size
            continue
        source_type = _SOURCE_TYPES[path.suffix.lower()]
        raw = path.read_bytes()
        result = ingest_document(
            settings,
            source_id=path.stem,
            source_type=source_type,
            text=raw.decode("utf-8", errors="replace") if source_type == "text" else None,
            raw=raw if source_type != "text" else None,
            filename=path.name,
        )
        seen_sizes.pop(name, None)
        if result.run_id:
            created.append(result.run_id)
        processed.mkdir(parents=True, exist_ok=True)
        destination = processed / path.name
        if destination.exists():
            destination = processed / f"{path.stem}_{uuid.uuid4().hex[:8]}{path.suffix}"
        shutil.move(str(path), str(destination))
    return created


async def worker_loop(
    settings: Settings,
    *,
    poll_seconds: float = 0.5,
    tools_factory: ToolsFactory = default_tools_factory,
    clock: Clock | None = None,
    stop_event: asyncio.Event | None = None,
    coordinator: ControlCoordinator | None = None,
) -> None:
    """Bounded local polling loop: inbox intake, then one queued job at a time."""

    coordinator = coordinator or ControlCoordinator(settings)
    seen_sizes: dict[str, int] = {}
    while True:
        if stop_event is not None and stop_event.is_set():
            return
        if not read_latch(settings).stop_enabled:
            try:
                watch_inbox_once(settings, seen_sizes)
                await run_pending_once(
                    settings,
                    tools_factory=tools_factory,
                    clock=clock,
                    coordinator=coordinator,
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                # A bad file or sandbox outage must not kill the single worker.
                pass
        if stop_event is not None:
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=poll_seconds)
                return
            except asyncio.TimeoutError:
                continue
        await asyncio.sleep(poll_seconds)


__all__ = [
    "default_tools_factory",
    "run_pending_once",
    "watch_inbox_once",
    "worker_loop",
]

from __future__ import annotations

import asyncio
import shutil
from typing import Any

import httpx

from lifeops.config import Settings
from lifeops.db import session
from lifeops.ingest import ingest_document
from lifeops.orchestrator import get_run_detail
from lifeops.tools import SandboxToolDispatcher
from lifeops.worker import run_pending_once, watch_inbox_once
from sandbox.api import app as sandbox_app
from sandbox.db import count_rows


async def _run_with_real_sandbox(settings: Settings) -> list[str]:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=sandbox_app),
        base_url=settings.sandbox_base_url,
        trust_env=False,
    ) as client:
        tools = SandboxToolDispatcher(settings, client=client)
        return await run_pending_once(settings, tools=tools)


def _queue(settings: Settings, initialized_env: Any, source_id: str) -> str:
    result = ingest_document(
        settings,
        source_id=source_id,
        source_type="text",
        text=initialized_env.normal_notice.read_text(encoding="utf-8"),
    )
    assert result.run_id is not None
    return result.run_id


def test_real_sandbox_run_creates_one_verified_deadline_and_draft(initialized_env):
    settings = Settings.from_env()
    run_id = _queue(settings, initialized_env, "integration-real-001")

    outcomes = asyncio.run(_run_with_real_sandbox(settings))
    detail = get_run_detail(settings, run_id)

    assert outcomes == [f"{run_id}:cheaper_complete_plan"]
    assert detail is not None
    assert detail["state"] == "PREPARED"
    assert count_rows(settings.sandbox_db_path, "deadlines") == 1
    assert count_rows(settings.sandbox_db_path, "drafts") == 1
    assert [item["type"] for item in detail["actions"]] == [
        "create_deadline",
        "prepare_switch",
    ]
    assert all(item["state"] == "VERIFIED" for item in detail["actions"])

    draft_action = next(item for item in detail["actions"] if item["type"] == "prepare_switch")
    deadline_action = next(item for item in detail["actions"] if item["type"] == "create_deadline")

    async def readback() -> tuple[httpx.Response, httpx.Response]:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=sandbox_app),
            base_url=settings.sandbox_base_url,
            trust_env=False,
        ) as client:
            return (
                await client.get(f"/drafts/{draft_action['provider_ref']}"),
                await client.get(f"/deadlines/{deadline_action['provider_ref']}"),
            )

    draft_response, deadline_response = asyncio.run(readback())
    assert draft_response.status_code == 200
    assert draft_response.json()["plan_id"] == "BB-100-12M"
    assert deadline_response.status_code == 200
    assert deadline_response.json()["due_date"] == "2026-12-15"


def test_eligibility_change_selects_the_next_best_real_candidate(initialized_env):
    settings = Settings.from_env()
    with session(settings.sandbox_db_path) as connection:
        connection.execute(
            """
            UPDATE plans SET eligible = 0
            WHERE provider_id = 'demo-broadband' AND plan_id = 'BB-100-12M'
            """
        )
    run_id = _queue(settings, initialized_env, "integration-eligibility-001")

    outcomes = asyncio.run(_run_with_real_sandbox(settings))
    detail = get_run_detail(settings, run_id)

    assert outcomes == [f"{run_id}:cheaper_complete_plan"]
    assert detail is not None
    assert detail["state"] == "PREPARED"
    draft_action = next(item for item in detail["actions"] if item["type"] == "prepare_switch")
    assert count_rows(settings.sandbox_db_path, "drafts") == 1
    assert draft_action["result_json"] is not None

    with session(settings.sandbox_db_path) as connection:
        row = connection.execute(
            "SELECT plan_id FROM drafts WHERE draft_id = ?",
            (draft_action["provider_ref"],),
        ).fetchone()
    assert row["plan_id"] == "BB-200-12M"


def test_legitimate_price_change_ends_with_no_switch_needed(initialized_env):
    settings = Settings.from_env()
    with session(settings.sandbox_db_path) as connection:
        connection.execute(
            """
            UPDATE plans SET recurring_minor = 960000
            WHERE provider_id = 'demo-broadband'
              AND plan_id IN ('BB-100-12M', 'BB-200-12M')
            """
        )
    run_id = _queue(settings, initialized_env, "integration-price-001")

    outcomes = asyncio.run(_run_with_real_sandbox(settings))
    detail = get_run_detail(settings, run_id)

    assert outcomes == [f"{run_id}:no_savings_above_threshold"]
    assert detail is not None
    assert detail["state"] == "NO_SWITCH_NEEDED"
    assert count_rows(settings.sandbox_db_path, "deadlines") == 1
    assert count_rows(settings.sandbox_db_path, "drafts") == 0
    assert [item["type"] for item in detail["actions"]] == ["create_deadline"]


def test_dropped_inbox_file_completes_without_a_second_command(initialized_env):
    settings = Settings.from_env()
    settings.ensure_runtime_dirs()
    dropped = initialized_env.inbox / "dropped_notice.txt"
    shutil.copyfile(initialized_env.normal_notice, dropped)
    seen_sizes: dict[str, int] = {}

    assert watch_inbox_once(settings, seen_sizes) == []
    assert watch_inbox_once(settings, seen_sizes)

    outcomes = asyncio.run(_run_with_real_sandbox(settings))
    with session(settings.db_path) as connection:
        run = connection.execute(
            "SELECT id, state, outcome FROM runs ORDER BY created_at, id LIMIT 1"
        ).fetchone()

    assert len(outcomes) == 1
    assert outcomes[0].endswith(":cheaper_complete_plan")
    assert run["state"] == "PREPARED"
    assert not dropped.exists()
    assert (initialized_env.inbox / "processed" / "dropped_notice.txt").exists()

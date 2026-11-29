from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from lifeops.activation import ActivationDenied, activate_draft
from lifeops.approvals import approve, create_approval, decline, get_approval
from lifeops.audit import export_jsonl, list_events
from lifeops.config import Settings, ensure_env_file_with_tokens
from lifeops.control import ControlCoordinator, control_state
from lifeops.ingest import ingest_document
from lifeops.migrations import (
    SCHEMA_VERSION,
    count_rows,
    init_agent_db,
    seed_contract,
)
from lifeops.orchestrator import get_run_detail
from lifeops.scheduler import check_due, list_runs
from lifeops.worker import default_tools_factory, run_pending_once


def _ensure_local_state(settings: Settings) -> None:
    """Idempotent local preparation shared by demo commands."""
    settings.ensure_runtime_dirs()
    init_agent_db(settings.db_path)
    seed_contract(settings.db_path)

    # Imported here so the CLI composition root owns cross-package wiring.
    from sandbox.db import init_sandbox_db
    from sandbox.seed import seed_catalog

    init_sandbox_db(settings.sandbox_db_path)
    seed_catalog(settings.sandbox_db_path)


def _init_demo(args: argparse.Namespace) -> int:
    del args
    ensure_env_file_with_tokens()
    settings = Settings.from_env()
    _ensure_local_state(settings)

    print(f"LifeOps demo state initialized (schema {SCHEMA_VERSION}).")
    print(
        "Agent DB: contracts="
        f"{count_rows(settings.db_path, 'contracts')}, "
        f"runs={count_rows(settings.db_path, 'runs')}, "
        f"intake={count_rows(settings.db_path, 'intake_results')}"
    )

    from sandbox.seed import count_provider_rows

    print(
        "Sandbox DB: plans="
        f"{count_provider_rows(settings.sandbox_db_path, 'plans')}, "
        f"quotes={count_provider_rows(settings.sandbox_db_path, 'quotes')}"
    )
    print("Local service tokens are in gitignored .env and are not shown.")
    return 0


def _reset_demo(args: argparse.Namespace) -> int:
    if not args.yes:
        print("Refusing to reset. Re-run with --yes.")
        return 2
    settings = Settings.from_env()
    paths = [
        settings.db_path,
        settings.sandbox_db_path,
        Path(str(settings.db_path) + "-wal"),
        Path(str(settings.db_path) + "-shm"),
        Path(str(settings.sandbox_db_path) + "-wal"),
        Path(str(settings.sandbox_db_path) + "-shm"),
    ]
    removed = 0
    for path in paths:
        if path.exists():
            path.unlink()
            removed += 1
    print(f"Removed {removed} local runtime database artifact(s).")
    print("Run 'lifeops.cli init-demo' to recreate them.")
    return 0


def _ingest(args: argparse.Namespace) -> int:
    settings = Settings.from_env()
    _ensure_local_state(settings)

    path = Path(args.file)
    if not path.is_file():
        print(f"File not found: {path}")
        return 2

    suffix = path.suffix.lower()
    source_type = args.source_type or {
        ".txt": "text",
        ".eml": "eml",
        ".pdf": "pdf",
    }.get(suffix)
    if source_type not in {"text", "eml", "pdf"}:
        print(f"Unsupported source type for '{path.name}'. Use --source-type.")
        return 2

    raw = path.read_bytes()
    text = raw.decode("utf-8", errors="replace") if source_type == "text" else None
    result = ingest_document(
        settings,
        source_id=args.source_id or path.name,
        source_type=source_type,
        text=text,
        raw=raw if source_type != "text" else None,
        filename=path.name,
    )

    print(f"Intake status: {result.status}")
    print(f"Notice: {result.notice_id}")
    print(f"Adapter: {result.adapter}")
    print(f"Run: {result.run_id or 'none'}")
    if result.conflicts:
        print("Conflicts: " + ", ".join(result.conflicts))
    if result.missing_fields:
        print("Missing: " + ", ".join(result.missing_fields))
    if getattr(args, "run", False) and result.status == "VERIFIED":
        outcomes = asyncio.run(run_pending_once(settings))
        print(f"Worker outcomes: {len(outcomes)}")
        for outcome in outcomes:
            print(f"  {outcome}")
    return 0


def _run_once(args: argparse.Namespace) -> int:
    del args
    settings = Settings.from_env()
    _ensure_local_state(settings)
    outcomes = asyncio.run(run_pending_once(settings))
    print(f"Worker outcomes: {len(outcomes)}")
    for outcome in outcomes:
        print(f"  {outcome}")
    return 0


def _check_due(args: argparse.Namespace) -> int:
    del args
    settings = Settings.from_env()
    _ensure_local_state(settings)
    created = check_due(settings)
    print(f"New due runs: {len(created)}")
    for run_id in created:
        print(f"  {run_id}")
    return 0


def _status(args: argparse.Namespace) -> int:
    settings = Settings.from_env()
    _ensure_local_state(settings)
    state = control_state(settings)
    print(
        f"Stop enabled: {state.stop_enabled}; epoch={state.stop_epoch}; "
        f"active_runs={state.active_runs}; uncertain_actions={state.uncertain_actions}"
    )
    for run in list_runs(settings):
        print(f"  {run['id']}: {run['state']} ({run['outcome'] or '-'})")
    if getattr(args, "run_id", None):
        detail = get_run_detail(settings, args.run_id)
        if detail is None:
            print("Run not found.")
            return 2
        print(json.dumps(detail, indent=2, sort_keys=True, default=str))
    return 0


def _control_stop(args: argparse.Namespace) -> int:
    settings = Settings.from_env()
    _ensure_local_state(settings)
    coordinator = ControlCoordinator(settings)
    latch, cancelled = coordinator.request_stop(
        reason=args.reason or "cli_stop"
    )
    print(
        f"Stop acknowledged: enabled={latch.stop_enabled} epoch={latch.stop_epoch} "
        f"cancelled_tasks={cancelled}"
    )
    return 0


def _control_resume(args: argparse.Namespace) -> int:
    del args
    settings = Settings.from_env()
    _ensure_local_state(settings)
    coordinator = ControlCoordinator(settings)
    ok, latch, reason = coordinator.resume()
    print(f"Resume: {reason}; enabled={latch.stop_enabled} epoch={latch.stop_epoch}")
    return 0 if ok else 3


def _events(args: argparse.Namespace) -> int:
    settings = Settings.from_env()
    _ensure_local_state(settings)
    events = list_events(
        settings.db_path, run_id=args.run_id, after=args.after, limit=args.limit
    )
    for event in events:
        print(json.dumps(event, sort_keys=True))
    return 0


def _export(args: argparse.Namespace) -> int:
    settings = Settings.from_env()
    _ensure_local_state(settings)
    print(export_jsonl(settings.db_path, args.run_id), end="")
    return 0


def _approval_create(args: argparse.Namespace) -> int:
    settings = Settings.from_env()
    _ensure_local_state(settings)
    try:
        approval = create_approval(
            settings,
            run_id=args.run_id,
            draft_id=args.draft_id,
            draft_revision=args.draft_revision,
            catalog_version=args.catalog_version,
            total_minor=args.total_minor,
            currency="INR",
        )
    except ValueError as exc:
        print(f"Approval not created: {exc}")
        return 2
    print(f"Approval: {approval.id} status={approval.status} expiry={approval.expiry_at}")
    return 0


def _approval_approve(args: argparse.Namespace) -> int:
    settings = Settings.from_env()
    _ensure_local_state(settings)
    ok, action_hash, reason = approve(
        settings, approval_id=args.approval_id, operator_id="cli-operator"
    )
    print(f"Approval result: {reason}" + (f" ref={action_hash}" if ok else ""))
    return 0 if ok else 3


def _approval_decline(args: argparse.Namespace) -> int:
    settings = Settings.from_env()
    _ensure_local_state(settings)
    ok, reason = decline(settings, approval_id=args.approval_id)
    approval = get_approval(settings, args.approval_id)
    print(f"Decline result: {reason}")
    if approval is not None:
        print(f"Status: {approval.status}")
    return 0 if ok else 3


def _activate(args: argparse.Namespace) -> int:
    settings = Settings.from_env()
    _ensure_local_state(settings)

    async def run() -> None:
        dispatcher = default_tools_factory(settings)
        async with dispatcher:
            result = await activate_draft(
                settings,
                run_id=args.run_id,
                draft_id=args.draft_id,
                approval_ref=args.approval_ref,
                tools=dispatcher,
            )
            print(
                f"Activation: {result.activation_id} state={result.state} "
                f"outcome={result.outcome}"
            )

    try:
        asyncio.run(run())
    except ActivationDenied as exc:
        print(f"Activation denied: {exc.code}")
        return 3
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lifeops.cli")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init = subparsers.add_parser("init-demo", help="initialize or refresh synthetic demo state")
    init.set_defaults(func=_init_demo)

    reset = subparsers.add_parser("reset-demo", help="explicitly delete local demo databases")
    reset.add_argument("--yes", action="store_true", help="confirm deletion")
    reset.set_defaults(func=_reset_demo)

    ingest = subparsers.add_parser("ingest", help="parse and verify one local notice file")
    ingest.add_argument("file", help="path to a .txt, .eml, or text .pdf file")
    ingest.add_argument("--source-id", default=None, help="stable source identifier")
    ingest.add_argument(
        "--source-type",
        choices=("text", "eml", "pdf"),
        default=None,
        help="override extension-based type detection",
    )
    ingest.add_argument(
        "--run",
        action="store_true",
        help="run the autonomous worker once after a verified ingest",
    )
    ingest.set_defaults(func=_ingest)

    run = subparsers.add_parser("run-once", help="execute currently queued runs once")
    run.set_defaults(func=_run_once)

    due = subparsers.add_parser("check-due", help="create due renewal runs without executing them")
    due.set_defaults(func=_check_due)

    status = subparsers.add_parser("status", help="show stop state, runs and run detail")
    status.add_argument("--run-id", default=None, help="show full durable detail for one run")
    status.set_defaults(func=_status)

    stop = subparsers.add_parser("stop", help="acknowledge the global stop latch")
    stop.add_argument("--reason", default=None, help="short audit reason")
    stop.set_defaults(func=_control_stop)

    resume = subparsers.add_parser("resume", help="explicitly clear the stop latch when safe")
    resume.set_defaults(func=_control_resume)

    events = subparsers.add_parser("events", help="print redacted audit events for one run")
    events.add_argument("run_id")
    events.add_argument("--after", type=int, default=0)
    events.add_argument("--limit", type=int, default=200)
    events.set_defaults(func=_events)

    export = subparsers.add_parser("export", help="print sanitized JSONL audit export")
    export.add_argument("run_id")
    export.set_defaults(func=_export)

    approval = subparsers.add_parser("approval", help="create, approve or decline exact terms")
    approval_sub = approval.add_subparsers(dest="approval_command", required=True)

    approval_create = approval_sub.add_parser("create", help="request exact-term approval")
    approval_create.add_argument("--run-id", required=True)
    approval_create.add_argument("--draft-id", required=True)
    approval_create.add_argument("--draft-revision", type=int, required=True)
    approval_create.add_argument("--catalog-version", required=True)
    approval_create.add_argument("--total-minor", type=int, required=True)
    approval_create.set_defaults(func=_approval_create)

    approval_approve = approval_sub.add_parser("approve", help="approve exact terms")
    approval_approve.add_argument("approval_id")
    approval_approve.set_defaults(func=_approval_approve)

    approval_decline = approval_sub.add_parser("decline", help="decline exact terms")
    approval_decline.add_argument("approval_id")
    approval_decline.set_defaults(func=_approval_decline)

    activate_parser = subparsers.add_parser(
        "activate", help="activate a prepared sandbox draft after exact approval"
    )
    activate_parser.add_argument("--run-id", required=True)
    activate_parser.add_argument("--draft-id", required=True)
    activate_parser.add_argument("--approval-ref", required=True)
    activate_parser.set_defaults(func=_activate)

    demo = subparsers.add_parser("demo", help="local demo reset, ingest and run-status workflow")
    demo_sub = demo.add_subparsers(dest="demo_command", required=True)

    demo_reset = demo_sub.add_parser("reset", help="explicitly delete local demo databases")
    demo_reset.add_argument("--yes", action="store_true", help="confirm deletion")
    demo_reset.set_defaults(func=_reset_demo)

    demo_ingest = demo_sub.add_parser("ingest", help="ingest one notice, optionally executing it")
    demo_ingest.add_argument("file", help="path to a .txt, .eml, or text .pdf file")
    demo_ingest.add_argument("--source-id", default=None, help="stable source identifier")
    demo_ingest.add_argument(
        "--source-type",
        choices=("text", "eml", "pdf"),
        default=None,
        help="override extension-based type detection",
    )
    demo_ingest.add_argument(
        "--run", action="store_true", help="run the autonomous worker once after verification"
    )
    demo_ingest.set_defaults(func=_ingest)

    demo_status = demo_sub.add_parser("run-status", help="show runs and optional durable detail")
    demo_status.add_argument("--run-id", default=None, help="show full durable detail for one run")
    demo_status.set_defaults(func=_status)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

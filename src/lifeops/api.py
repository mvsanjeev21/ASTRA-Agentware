from __future__ import annotations

import asyncio
import base64
import binascii
import json
import secrets
import uuid
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime
from typing import Any

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse

from lifeops.activation import ActivationDenied, activate_draft
from lifeops.approvals import approve as approve_approval
from lifeops.approvals import create_approval, decline, get_approval
from lifeops.audit import export_jsonl, list_events
from lifeops.config import Settings, get_settings
from lifeops.control import ControlCoordinator, control_state
from lifeops.dashboard import dashboard_view, render_page
from lifeops.db import session
from lifeops.ingest import ingest_document
from lifeops.intake import MAX_FILE_BYTES
from lifeops.migrations import SCHEMA_VERSION
from lifeops.orchestrator import get_run_detail
from lifeops.recovery import has_stale_runs, recover_stale_runs
from lifeops.scheduler import check_due, list_runs
from lifeops.schemas import ActivationRequest, ApprovalCreateRequest, IntakeRequest
from lifeops.timeutil import utc_now_iso
from lifeops.tools import SandboxToolDispatcher
from lifeops.worker import default_tools_factory, worker_loop


@asynccontextmanager
async def lifespan(application: FastAPI):
    settings = get_settings()
    coordinator = ControlCoordinator(settings)
    application.state.coordinator = coordinator
    stop_event = asyncio.Event()
    tools_factory = getattr(application.state, "tools_factory", default_tools_factory)

    if has_stale_runs(settings):
        dispatcher = tools_factory(settings)
        manage_lifecycle = dispatcher is not None and hasattr(dispatcher, "__aenter__")
        try:
            if manage_lifecycle:
                await dispatcher.__aenter__()
            await recover_stale_runs(settings, tools=dispatcher)
        except Exception:
            # Startup recovery is best-effort in-process; durable state remains quarantined.
            pass
        finally:
            if manage_lifecycle and hasattr(dispatcher, "__aexit__"):
                await dispatcher.__aexit__(None, None, None)

    application.state.worker_stop = stop_event
    _launch_worker(application, settings, coordinator, stop_event, tools_factory)
    try:
        yield
    finally:
        stop_event.set()
        worker_task = getattr(application.state, "worker_task", None)
        if worker_task is not None:
            try:
                await asyncio.wait_for(worker_task, timeout=2.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                worker_task.cancel()


app = FastAPI(title="LifeOps backend", version="0.3.0", lifespan=lifespan)
app.state.tools_factory = default_tools_factory


def _launch_worker(
    application: FastAPI,
    settings: Settings,
    coordinator: ControlCoordinator,
    stop_event: asyncio.Event,
    tools_factory: Any,
) -> asyncio.Task[None]:
    existing = getattr(application.state, "worker_task", None)
    if existing is not None and not existing.done():
        return existing
    task = asyncio.create_task(
        worker_loop(
            settings,
            tools_factory=tools_factory,
            stop_event=stop_event,
            coordinator=coordinator,
        )
    )
    application.state.worker_task = task
    coordinator.tasks.add(task)
    return task


def get_coordinator(request: Request, settings: Settings = Depends(get_settings)) -> ControlCoordinator:
    coordinator = getattr(request.app.state, "coordinator", None)
    if coordinator is None:
        coordinator = ControlCoordinator(settings)
        request.app.state.coordinator = coordinator
    return coordinator


def require_operator(
    x_operator_token: str | None = Header(default=None, alias="X-Operator-Token"),
    settings: Settings = Depends(get_settings),
) -> str:
    if not settings.operator_token:
        raise HTTPException(status_code=503, detail="operator token not configured")
    if not secrets.compare_digest(x_operator_token or "", settings.operator_token):
        raise HTTPException(status_code=401, detail="unauthorized")
    return "local-operator"


async def _probe_sandbox(base_url: str) -> dict[str, Any]:
    url = base_url.rstrip("/") + "/health"
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(1.5, connect=1.0),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            response = await client.get(url)
        return {
            "available": response.status_code == 200,
            "http_status": response.status_code,
        }
    except Exception as exc:
        return {"available": False, "error": type(exc).__name__}


@app.get("/ui", response_class=HTMLResponse)
def operator_dashboard() -> HTMLResponse:
    """Serve the loopback operator view; it reads only real backend endpoints."""

    return HTMLResponse(content=render_page())


@app.get("/v1/dashboard/{run_id}")
def operator_dashboard_view(
    run_id: str,
    settings: Settings = Depends(get_settings),
    _: str = Depends(require_operator),
) -> dict[str, Any]:
    try:
        return dashboard_view(settings, run_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/health")
async def health(settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    sandbox = await _probe_sandbox(settings.sandbox_base_url)
    return {
        "status": "ok",
        "service": "lifeops",
        "schema_version": SCHEMA_VERSION,
        "phase": "phase4",
        "mode": settings.mode,
        "capabilities": [
            "safe_intake",
            "keyless_extraction",
            "trusted_quote_verification",
            "deduplication",
            "due_scheduler",
            "autonomous_worker",
            "complete_cost_ranking",
            "sandbox_deadline_and_draft",
            "independent_readback",
            "stop_latch_and_cancellation",
            "lease_and_startup_recovery",
            "redacted_audit_and_export",
            "approval_bound_sandbox_activation",
            "operator_dashboard",
        ],
        "time_utc": utc_now_iso(),
        "database": {
            "available": settings.db_path.exists(),
            "schema_version": SCHEMA_VERSION if settings.db_path.exists() else None,
        },
        "sandbox": sandbox,
    }


def _decode_content(payload: IntakeRequest) -> tuple[str | None, bytes | None]:
    if payload.text is not None:
        return payload.text, None
    try:
        raw = base64.b64decode(payload.content_base64 or "", validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail="content_base64 is invalid") from exc
    if len(raw) > MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="content exceeds 2 MB")
    return None, raw


@app.post("/intake")
def submit_intake(
    payload: IntakeRequest,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    text, raw = _decode_content(payload)
    result = ingest_document(
        settings,
        source_id=payload.source_id,
        source_type=payload.source_type,
        text=text,
        raw=raw,
        filename=payload.filename,
    )
    return result.model_dump(mode="json")


def _stored_result(row: Any) -> dict[str, Any]:
    return {
        "notice_id": row["notice_id"],
        "source_id": row["source_id"],
        "source_type": row["source_type"],
        "content_sha256": row["content_sha256"],
        "status": row["status"],
        "duplicate": bool(row["duplicate"]),
        "run_id": row["run_id"],
        "adapter": row["adapter"],
        "facts": json.loads(row["facts_json"]),
        "conflicts": json.loads(row["conflicts_json"]),
        "missing_fields": json.loads(row["missing_json"]),
        "created_at": row["created_at"],
    }


@app.get("/intake/{notice_id}")
def get_intake_result(
    notice_id: str,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    with session(settings.db_path) as connection:
        row = connection.execute(
            """
            SELECT * FROM intake_results
            WHERE notice_id = ? ORDER BY created_at DESC, id DESC LIMIT 1
            """
            , (notice_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="intake result not found")
    return _stored_result(row)


@app.get("/runs")
@app.get("/v1/runs")
def get_runs(settings: Settings = Depends(get_settings)) -> list[dict[str, Any]]:
    return [dict(row) for row in list_runs(settings)]


@app.get("/runs/{run_id}")
@app.get("/v1/runs/{run_id}")
def get_run(
    run_id: str,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    detail = get_run_detail(settings, run_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="run not found")
    return detail


@app.get("/v1/runs/{run_id}/events")
def get_run_events(
    run_id: str,
    after: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=500),
    settings: Settings = Depends(get_settings),
    _: str = Depends(require_operator),
) -> list[dict[str, Any]]:
    return list_events(settings.db_path, run_id=run_id, after=after, limit=limit)


@app.get("/v1/runs/{run_id}/export")
def export_run(
    run_id: str,
    settings: Settings = Depends(get_settings),
    _: str = Depends(require_operator),
) -> PlainTextResponse:
    return PlainTextResponse(
        export_jsonl(settings.db_path, run_id), media_type="application/x-ndjson"
    )


@app.post("/scheduler/check-due")
def run_due_check(
    now: datetime | None = Query(default=None),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    created = check_due(settings, now=now)
    return {"created": created, "runs": [dict(row) for row in list_runs(settings)]}


@app.get("/v1/control/status")
def control_status(
    settings: Settings = Depends(get_settings),
    coordinator: ControlCoordinator = Depends(get_coordinator),
    _: str = Depends(require_operator),
) -> dict[str, Any]:
    return asdict(control_state(settings, cancellable_tasks=coordinator.tasks.count()))


@app.post("/v1/control/stop")
async def stop_control(
    request: Request,
    reason: str = Query(default="operator_stop", max_length=128),
    correlation_id: str | None = Query(default=None, max_length=128),
    settings: Settings = Depends(get_settings),
    coordinator: ControlCoordinator = Depends(get_coordinator),
    _: str = Depends(require_operator),
) -> dict[str, Any]:
    correlation = correlation_id or uuid.uuid4().hex
    worker_task = getattr(request.app.state, "worker_task", None)
    latch, cancelled = coordinator.request_stop(
        reason=reason, correlation_id=correlation
    )
    if worker_task is not None:
        coordinator.tasks.discard(worker_task)
        request.app.state.worker_task = None
    stop_event = getattr(request.app.state, "worker_stop", None)
    if stop_event is not None:
        stop_event.set()
    state = control_state(settings, cancellable_tasks=coordinator.tasks.count())
    return {
        "acknowledged": True,
        "stop_enabled": latch.stop_enabled,
        "stop_epoch": latch.stop_epoch,
        "cancelled_tasks": cancelled,
        "correlation_id": correlation,
        "state": asdict(state),
    }


@app.post("/v1/control/resume")
async def resume_control(
    request: Request,
    correlation_id: str | None = Query(default=None, max_length=128),
    settings: Settings = Depends(get_settings),
    coordinator: ControlCoordinator = Depends(get_coordinator),
    _: str = Depends(require_operator),
) -> dict[str, Any]:
    correlation = correlation_id or uuid.uuid4().hex
    ok, latch, reason = coordinator.resume(correlation_id=correlation)
    if ok:
        stop_event = getattr(request.app.state, "worker_stop", None)
        if stop_event is not None:
            stop_event.clear()
            tools_factory = getattr(request.app.state, "tools_factory", default_tools_factory)
            _launch_worker(request.app, settings, coordinator, stop_event, tools_factory)
    state = control_state(settings, cancellable_tasks=coordinator.tasks.count())
    return {
        "resumed": ok,
        "reason": reason,
        "stop_enabled": latch.stop_enabled,
        "stop_epoch": latch.stop_epoch,
        "correlation_id": correlation,
        "state": asdict(state),
    }


@app.post("/v1/approvals")
def create_approval_request(
    payload: ApprovalCreateRequest,
    settings: Settings = Depends(get_settings),
    operator_id: str = Depends(require_operator),
) -> dict[str, Any]:
    del operator_id
    try:
        approval = create_approval(
            settings,
            run_id=payload.run_id,
            draft_id=payload.draft_id,
            draft_revision=payload.draft_revision,
            catalog_version=payload.catalog_version,
            total_minor=payload.total_minor,
            currency=payload.currency,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return approval.model_dump(mode="json")


@app.get("/v1/approvals/{approval_id}")
def read_approval(
    approval_id: str,
    settings: Settings = Depends(get_settings),
    _: str = Depends(require_operator),
) -> dict[str, Any]:
    approval = get_approval(settings, approval_id)
    if approval is None:
        raise HTTPException(status_code=404, detail="approval not found")
    return approval.model_dump(mode="json")


@app.post("/v1/approvals/{approval_id}/approve")
def approve_request(
    approval_id: str,
    settings: Settings = Depends(get_settings),
    operator_id: str = Depends(require_operator),
) -> dict[str, Any]:
    ok, action_hash, reason = approve_approval(
        settings, approval_id=approval_id, operator_id=operator_id
    )
    if not ok:
        status = 404 if reason == "approval_not_found" else 409
        raise HTTPException(status_code=status, detail=reason)
    return {"approved": True, "approval_ref": action_hash, "status": "APPROVED"}


@app.post("/v1/approvals/{approval_id}/decline")
def decline_request(
    approval_id: str,
    settings: Settings = Depends(get_settings),
    _: str = Depends(require_operator),
) -> dict[str, Any]:
    ok, reason = decline(settings, approval_id=approval_id)
    if not ok:
        status = 404 if reason == "approval_not_found" else 409
        raise HTTPException(status_code=status, detail=reason)
    return {"declined": True, "status": "DECLINED"}


@app.post("/v1/activations")
async def activate(
    payload: ActivationRequest,
    request: Request,
    settings: Settings = Depends(get_settings),
    coordinator: ControlCoordinator = Depends(get_coordinator),
    _: str = Depends(require_operator),
) -> dict[str, Any]:
    tools_factory = getattr(request.app.state, "tools_factory", default_tools_factory)
    dispatcher = tools_factory(settings)
    manage_lifecycle = dispatcher is not None and hasattr(dispatcher, "__aenter__")
    try:
        if manage_lifecycle:
            await dispatcher.__aenter__()
        result = await activate_draft(
            settings,
            run_id=payload.run_id,
            draft_id=payload.draft_id,
            approval_ref=payload.approval_ref,
            tools=dispatcher,
            coordinator=coordinator,
        )
    except ActivationDenied as exc:
        status = 404 if exc.code == "approval_not_found" else 409
        raise HTTPException(status_code=status, detail=exc.code) from exc
    finally:
        if manage_lifecycle and hasattr(dispatcher, "__aexit__"):
            await dispatcher.__aexit__(None, None, None)
    return asdict(result)


@app.exception_handler(413)
async def too_large_handler(_: Any, exc: HTTPException) -> JSONResponse:
    return JSONResponse(status_code=413, content={"detail": exc.detail})

from __future__ import annotations

import asyncio
import secrets as secrets_module
import uuid
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from lifeops.config import Settings, get_settings
from lifeops.schemas import ActivationCreate, canonical_sha256, row_to_dict
from lifeops.timeutil import utc_now_iso
from sandbox.db import SCHEMA_VERSION, count_rows, session
from sandbox.schemas import DeadlineCreate, DraftCreate
from sandbox.seed import CATALOG_VERSION


app = FastAPI(title="LifeOps sandbox provider", version="0.0.1")


def require_write_token(
    x_sandbox_token: str | None = Header(default=None, alias="X-Sandbox-Token"),
    settings: Settings = Depends(get_settings),
) -> None:
    if not settings.sandbox_service_token:
        raise HTTPException(status_code=503, detail="sandbox service token not configured")
    presented = x_sandbox_token or ""
    if not secrets_module.compare_digest(presented, settings.sandbox_service_token):
        raise HTTPException(status_code=403, detail="invalid sandbox service token")


def require_operator_token(
    x_operator_token: str | None = Header(default=None, alias="X-Operator-Token"),
    settings: Settings = Depends(get_settings),
) -> None:
    if not settings.operator_token:
        raise HTTPException(status_code=503, detail="operator token not configured")
    presented = x_operator_token or ""
    if not secrets_module.compare_digest(presented, settings.operator_token):
        raise HTTPException(status_code=401, detail="unauthorized")


class FaultSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    write_delay_ms: int = Field(default=0, ge=0, le=2000)


def _stable_id(kind: str, idempotency_key: str) -> str:
    value = uuid.uuid5(uuid.NAMESPACE_URL, f"lifeops:sandbox:{kind}:{idempotency_key}")
    return f"{kind}_{value.hex}"


async def _commit_gate(request: Request, settings: Settings) -> None:
    """Cancel-aware pre-commit delay. No commit occurs when the client disconnects."""

    if not settings.test_faults:
        return
    with session(settings.sandbox_db_path) as connection:
        row = connection.execute(
            "SELECT value FROM test_faults WHERE key = 'write_delay_ms'"
        ).fetchone()
    if row is None:
        return
    try:
        delay_ms = max(0, min(int(str(row["value"])), 2000))
    except ValueError:
        return
    waited_ms = 0
    while waited_ms < delay_ms:
        if await request.is_disconnected():
            raise HTTPException(status_code=499, detail="cancelled_before_commit")
        step_ms = min(10, delay_ms - waited_ms)
        await asyncio.sleep(step_ms / 1000)
        waited_ms += step_ms
    if await request.is_disconnected():
        raise HTTPException(status_code=499, detail="cancelled_before_commit")


@app.post("/test/faults")
def set_faults(
    payload: FaultSettings,
    _: None = Depends(require_operator_token),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    if not settings.test_faults:
        raise HTTPException(status_code=403, detail="fault injection disabled")
    now = utc_now_iso()
    with session(settings.sandbox_db_path) as connection:
        connection.execute(
            """
            INSERT INTO test_faults(key, value, updated_at) VALUES ('write_delay_ms', ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """,
            (str(payload.write_delay_ms), now),
        )
    return {"test_faults": True, "write_delay_ms": payload.write_delay_ms}


@app.get("/test/faults")
def get_faults(
    _: None = Depends(require_operator_token),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    if not settings.test_faults:
        raise HTTPException(status_code=403, detail="fault injection disabled")
    with session(settings.sandbox_db_path) as connection:
        row = connection.execute(
            "SELECT value FROM test_faults WHERE key = 'write_delay_ms'"
        ).fetchone()
    return {
        "test_faults": True,
        "write_delay_ms": int(str(row["value"])) if row is not None else 0,
    }


@app.get("/health")
def health(settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "sandbox",
        "schema_version": SCHEMA_VERSION,
        "catalog_version": CATALOG_VERSION,
        "writes_protected": bool(settings.sandbox_service_token),
        "counts": {
            "plans": count_rows(settings.sandbox_db_path, "plans"),
            "quotes": count_rows(settings.sandbox_db_path, "quotes"),
            "drafts": count_rows(settings.sandbox_db_path, "drafts"),
            "deadlines": count_rows(settings.sandbox_db_path, "deadlines"),
            "activations": count_rows(settings.sandbox_db_path, "activations"),
        },
        "time_utc": utc_now_iso(),
    }


@app.get("/contracts/{contract_id}/quote")
def get_quote(
    contract_id: str,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    with session(settings.sandbox_db_path) as connection:
        row = connection.execute(
            "SELECT * FROM quotes WHERE contract_id = ?",
            (contract_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="quote not found")
    return row_to_dict(row)


@app.get("/plans")
def list_plans(
    contract_id: str | None = Query(default=None),
    settings: Settings = Depends(get_settings),
) -> list[dict[str, Any]]:
    with session(settings.sandbox_db_path) as connection:
        if contract_id is None:
            rows = connection.execute(
                "SELECT * FROM plans ORDER BY catalog_version, provider_id, plan_id"
            ).fetchall()
        else:
            quote = connection.execute(
                "SELECT provider_id, catalog_version FROM quotes WHERE contract_id = ?",
                (contract_id,),
            ).fetchone()
            if quote is None:
                raise HTTPException(status_code=404, detail="contract quote not found")
            rows = connection.execute(
                """
                SELECT * FROM plans
                WHERE provider_id = ? AND catalog_version = ?
                ORDER BY plan_id
                """,
                (quote["provider_id"], quote["catalog_version"]),
            ).fetchall()
    return [row_to_dict(row) for row in rows]


@app.post("/drafts")
async def create_draft(
    payload: DraftCreate,
    request: Request,
    response: Response,
    _: None = Depends(require_write_token),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    await _commit_gate(request, settings)
    digest = canonical_sha256(payload)
    draft_id = _stable_id("draft", payload.idempotency_key)
    now = utc_now_iso()

    with session(settings.sandbox_db_path) as connection:
        existing = connection.execute(
            "SELECT * FROM drafts WHERE idempotency_key = ?",
            (payload.idempotency_key,),
        ).fetchone()
        if existing is not None:
            if existing["payload_sha256"] != digest:
                raise HTTPException(
                    status_code=409,
                    detail="idempotency key already used with different payload",
                )
            response.status_code = 200
            return row_to_dict(existing)

        connection.execute(
            """
            INSERT INTO drafts(
                draft_id, contract_id, plan_id, catalog_version, total_minor,
                currency, idempotency_key, payload_sha256, reason_code,
                state, revision, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                draft_id,
                payload.contract_id,
                payload.plan_id,
                payload.catalog_version,
                payload.total_minor,
                payload.currency,
                payload.idempotency_key,
                digest,
                payload.reason_code,
                "PREPARED_DRAFT",
                1,
                now,
            ),
        )
        stored = connection.execute(
            "SELECT * FROM drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
    response.status_code = 201
    return row_to_dict(stored)


@app.get("/drafts/by-key/{idempotency_key}")
def get_draft_by_key(
    idempotency_key: str,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    with session(settings.sandbox_db_path) as connection:
        row = connection.execute(
            "SELECT * FROM drafts WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="draft not found")
    return row_to_dict(row)


@app.get("/drafts/{draft_id}")
def get_draft(
    draft_id: str,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    with session(settings.sandbox_db_path) as connection:
        row = connection.execute(
            "SELECT * FROM drafts WHERE draft_id = ?",
            (draft_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="draft not found")
    return row_to_dict(row)


@app.post("/drafts/{draft_id}/activate")
async def activate_draft(
    draft_id: str,
    payload: ActivationCreate,
    request: Request,
    response: Response,
    _: None = Depends(require_write_token),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    if payload.draft_id != draft_id:
        raise HTTPException(status_code=400, detail="draft_id mismatch")
    await _commit_gate(request, settings)
    digest = canonical_sha256(payload)
    activation_id = _stable_id("activation", payload.idempotency_key)
    now = utc_now_iso()

    with session(settings.sandbox_db_path) as connection:
        draft = connection.execute(
            "SELECT * FROM drafts WHERE draft_id = ?", (draft_id,)
        ).fetchone()
        if draft is None:
            raise HTTPException(status_code=404, detail="draft not found")
        if (
            int(draft["revision"]) != payload.draft_revision
            or str(draft["catalog_version"]) != payload.catalog_version
            or int(draft["total_minor"]) != payload.total_minor
            or str(draft["currency"]) != payload.currency
        ):
            raise HTTPException(status_code=409, detail="stale draft terms")

        by_key = connection.execute(
            "SELECT * FROM activations WHERE idempotency_key = ?",
            (payload.idempotency_key,),
        ).fetchone()
        if by_key is not None:
            if by_key["payload_sha256"] != digest:
                raise HTTPException(status_code=409, detail="idempotency conflict")
            response.status_code = 200
            return row_to_dict(by_key)

        by_approval = connection.execute(
            "SELECT * FROM activations WHERE approval_ref = ?", (payload.approval_ref,)
        ).fetchone()
        if by_approval is not None:
            raise HTTPException(status_code=409, detail="approval already consumed")

        connection.execute(
            """
            INSERT INTO activations(
                activation_id, draft_id, draft_revision, approval_ref,
                idempotency_key, payload_sha256, state, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'ACTIVATED_SANDBOX', ?)
            """,
            (
                activation_id,
                draft_id,
                payload.draft_revision,
                payload.approval_ref,
                payload.idempotency_key,
                digest,
                now,
            ),
        )
        stored = connection.execute(
            "SELECT * FROM activations WHERE activation_id = ?", (activation_id,)
        ).fetchone()
    response.status_code = 201
    return row_to_dict(stored)


@app.get("/activations/by-key/{idempotency_key}")
def get_activation_by_key(
    idempotency_key: str,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    with session(settings.sandbox_db_path) as connection:
        row = connection.execute(
            "SELECT * FROM activations WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="activation not found")
    return row_to_dict(row)


@app.get("/activations/{activation_id}")
def get_activation(
    activation_id: str,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    with session(settings.sandbox_db_path) as connection:
        row = connection.execute(
            "SELECT * FROM activations WHERE activation_id = ?", (activation_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="activation not found")
    return row_to_dict(row)


@app.post("/deadlines")
async def create_deadline(
    payload: DeadlineCreate,
    request: Request,
    response: Response,
    _: None = Depends(require_write_token),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    await _commit_gate(request, settings)
    digest = canonical_sha256(payload)
    deadline_id = _stable_id("deadline", payload.idempotency_key)
    now = utc_now_iso()

    with session(settings.sandbox_db_path) as connection:
        by_key = connection.execute(
            "SELECT * FROM deadlines WHERE idempotency_key = ?",
            (payload.idempotency_key,),
        ).fetchone()
        if by_key is not None:
            if by_key["payload_sha256"] != digest:
                raise HTTPException(
                    status_code=409,
                    detail="idempotency key already used with different payload",
                )
            response.status_code = 200
            return row_to_dict(by_key)

        by_obligation = connection.execute(
            "SELECT * FROM deadlines WHERE obligation_key = ?",
            (payload.obligation_key,),
        ).fetchone()
        if by_obligation is not None:
            raise HTTPException(
                status_code=409,
                detail="obligation key already has a deadline",
            )

        connection.execute(
            """
            INSERT INTO deadlines(
                deadline_id, obligation_key, due_date, source_evidence_ref,
                idempotency_key, payload_sha256, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                deadline_id,
                payload.obligation_key,
                payload.due_date.isoformat(),
                payload.source_evidence_ref,
                payload.idempotency_key,
                digest,
                now,
            ),
        )
        stored = connection.execute(
            "SELECT * FROM deadlines WHERE deadline_id = ?",
            (deadline_id,),
        ).fetchone()
    response.status_code = 201
    return row_to_dict(stored)


@app.get("/deadlines/{deadline_id}")
def get_deadline(
    deadline_id: str,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    with session(settings.sandbox_db_path) as connection:
        row = connection.execute(
            "SELECT * FROM deadlines WHERE deadline_id = ?",
            (deadline_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="deadline not found")
    return row_to_dict(row)


@app.get("/actions/by-key/{idempotency_key}")
def get_action_by_key(
    idempotency_key: str,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    matches: list[dict[str, Any]] = []
    with session(settings.sandbox_db_path) as connection:
        for kind, table, id_column in (
            ("draft", "drafts", "draft_id"),
            ("deadline", "deadlines", "deadline_id"),
            ("activation", "activations", "activation_id"),
        ):
            rows = connection.execute(
                f"SELECT * FROM {table} WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchall()
            for row in rows:
                matches.append(
                    {
                        "type": kind,
                        "resource_id": row[id_column],
                        "payload_sha256": row["payload_sha256"],
                        "created_at": row["created_at"],
                    }
                )
    if not matches:
        raise HTTPException(status_code=404, detail="action not found")
    return {"idempotency_key": idempotency_key, "matches": matches}


@app.exception_handler(409)
async def conflict_handler(_: Any, exc: HTTPException) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": exc.detail})

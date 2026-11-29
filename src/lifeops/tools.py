from __future__ import annotations

from typing import Any, TypeVar
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, ValidationError

from lifeops.config import Settings
from lifeops.schemas import (
    ActivationCreate,
    ActivationRecord,
    DeadlineCreate,
    DeadlineRecord,
    DraftCreate,
    DraftRecord,
    PlanRecord,
    QuoteRecord,
)


MAX_RESPONSE_BYTES = 1024 * 1024
ALLOWED_SANDBOX_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

T = TypeVar("T", bound=BaseModel)


class SandboxToolError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _validate_sandbox_origin(base_url: str) -> str:
    parsed = urlparse(base_url)
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in ALLOWED_SANDBOX_HOSTS:
        raise SandboxToolError("sandbox_origin_not_allowed", "sandbox origin must be loopback")
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise SandboxToolError("sandbox_origin_not_allowed", "sandbox base URL must be a root URL")
    return base_url.rstrip("/")


class SandboxToolDispatcher:
    """The only component allowed to perform sandbox HTTP effects."""

    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._base_url = _validate_sandbox_origin(settings.sandbox_base_url)
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(15.0, connect=5.0),
            follow_redirects=False,
            trust_env=False,
        )

    async def __aenter__(self) -> "SandboxToolDispatcher":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        payload: Any | None = None,
        write: bool = False,
    ) -> Any:
        headers: dict[str, str] = {}
        if write:
            token = self._settings.sandbox_service_token
            if not token:
                raise SandboxToolError(
                    "sandbox_token_missing", "sandbox service token is not configured"
                )
            headers["X-Sandbox-Token"] = token

        url = self._base_url + path
        attempts = 2 if method.upper() == "GET" else 1
        last_exc: Exception | None = None
        for attempt in range(attempts):
            try:
                response = await self._client.request(
                    method.upper(),
                    url,
                    json=payload,
                    headers=headers,
                )
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt + 1 < attempts:
                    continue
                raise SandboxToolError(
                    "sandbox_unavailable", f"sandbox request failed: {type(exc).__name__}"
                ) from exc

            if 500 <= response.status_code < 600 and attempt + 1 < attempts:
                last_exc = SandboxToolError(
                    "sandbox_unavailable", "temporary sandbox error", response.status_code
                )
                continue
            if len(response.content) > MAX_RESPONSE_BYTES:
                raise SandboxToolError(
                    "sandbox_response_too_large", "sandbox response exceeded 1 MB"
                )
            if response.status_code >= 400:
                detail = response.json().get("detail") if response.content else "request rejected"
                raise SandboxToolError(
                    "sandbox_rejected", str(detail)[:256], response.status_code
                )
            return response.json()

        raise SandboxToolError(
            "sandbox_unavailable", str(last_exc or "sandbox request failed")
        )

    @staticmethod
    def _parse(model: type[T], data: Any) -> T:
        if not isinstance(data, dict):
            raise SandboxToolError(
                "invalid_tool_response", f"sandbox {model.__name__} response is not an object"
            )
        # Sandbox rows can carry storage metadata (for example updated_at) that is
        # not part of the canonical tool contract. Required fields still validate.
        allowed = set(model.model_fields)
        payload = {key: value for key, value in data.items() if key in allowed}
        try:
            return model.model_validate(payload)
        except (ValidationError, TypeError, ValueError) as exc:
            raise SandboxToolError(
                "invalid_tool_response", f"sandbox returned an invalid {model.__name__}"
            ) from exc

    async def get_quote(self, contract_id: str) -> QuoteRecord:
        data = await self._request("GET", f"/contracts/{contract_id}/quote")
        return self._parse(QuoteRecord, data)

    async def list_plans(self, contract_id: str) -> tuple[PlanRecord, ...]:
        data = await self._request("GET", f"/plans?contract_id={contract_id}")
        if not isinstance(data, list):
            raise SandboxToolError("invalid_tool_response", "sandbox plans response is not a list")
        return tuple(self._parse(PlanRecord, item) for item in data)

    async def create_deadline(self, payload: DeadlineCreate) -> DeadlineRecord:
        data = await self._request(
            "POST",
            "/deadlines",
            payload=payload.model_dump(mode="json"),
            write=True,
        )
        return self._parse(DeadlineRecord, data)

    async def get_deadline(self, deadline_id: str) -> DeadlineRecord:
        data = await self._request("GET", f"/deadlines/{deadline_id}")
        return self._parse(DeadlineRecord, data)

    async def prepare_switch(self, payload: DraftCreate) -> DraftRecord:
        data = await self._request(
            "POST",
            "/drafts",
            payload=payload.model_dump(mode="json"),
            write=True,
        )
        return self._parse(DraftRecord, data)

    async def get_draft(self, draft_id: str) -> DraftRecord:
        data = await self._request("GET", f"/drafts/{draft_id}")
        return self._parse(DraftRecord, data)

    async def activate_draft(self, payload: ActivationCreate) -> ActivationRecord:
        data = await self._request(
            "POST",
            f"/drafts/{payload.draft_id}/activate",
            payload=payload.model_dump(mode="json"),
            write=True,
        )
        return self._parse(ActivationRecord, data)

    async def get_activation(self, activation_id: str) -> ActivationRecord:
        data = await self._request("GET", f"/activations/{activation_id}")
        return self._parse(ActivationRecord, data)

    async def get_activation_by_key(self, idempotency_key: str) -> ActivationRecord:
        data = await self._request("GET", f"/activations/by-key/{idempotency_key}")
        return self._parse(ActivationRecord, data)

    async def get_action_by_key(self, idempotency_key: str) -> dict[str, Any]:
        data = await self._request("GET", f"/actions/by-key/{idempotency_key}")
        if not isinstance(data, dict):
            raise SandboxToolError("invalid_tool_response", "sandbox action response is not an object")
        return data

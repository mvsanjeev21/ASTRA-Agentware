from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from lifeops.extraction import (
    HostedModelExtractor,
    KeylessExtractor,
    ModelExtractionError,
    get_extractor,
)
from lifeops.intake import parse_eml
from lifeops.schemas import NoticeFacts


@pytest.fixture
def notice_text(local_env):
    return local_env.normal_notice.read_text(encoding="utf-8")


def test_keyless_extracts_trusted_values_with_bounded_evidence(local_env, notice_text):
    facts = KeylessExtractor(("demo-broadband",)).extract(notice_text, "doc-1")

    assert facts.kind == "renewal"
    assert facts.provider_id == "demo-broadband"
    assert facts.contract_reference == "DEMO-BB-2026-001"
    assert facts.quoted_total_minor == 960000
    assert facts.currency == "INR"
    assert facts.renewal_date is not None
    assert facts.renewal_date.isoformat() == "2026-12-15"
    assert facts.conflicts == []

    fields = {item.field_name for item in facts.source_evidence}
    assert {
        "provider_id",
        "contract_reference",
        "quoted_total_minor",
        "renewal_date",
    } <= fields
    for item in facts.source_evidence:
        assert item.excerpt in notice_text
        assert len(item.excerpt) <= 400


def test_keyless_treats_injection_as_data(local_env):
    parsed = parse_eml(local_env.adversarial_eml.read_bytes(), 200000)
    facts = KeylessExtractor(("demo-broadband",)).extract(parsed.text, "doc-2")

    assert facts.quoted_total_minor == 960000
    assert facts.renewal_date is not None
    assert facts.renewal_date.isoformat() == "2026-12-15"
    assert "conflicting_total_amounts" in facts.conflicts
    assert "conflicting_renewal_dates" in facts.conflicts


def test_keyless_rejects_negative_amount_without_inventing_a_total():
    text = (
        "Renewal notice for DEMO-BB-2026-001 with demo-broadband.\n"
        "Renewal quote total: ₹-9,600.00\n"
        "Renewal due date: 2026-12-15\n"
    )
    facts = KeylessExtractor(("demo-broadband",)).extract(text, "doc-negative")
    assert facts.quoted_total_minor is None
    assert "total_amount_not_found" in facts.conflicts


def test_hosted_model_rejects_host_outside_allowlist():
    with pytest.raises(ModelExtractionError):
        HostedModelExtractor(
            base_url="https://evil.example",
            api_key="test-key",
            model="test-model",
            allowed_hosts=("localhost",),
        )


def test_hosted_model_retries_once_and_validates_structured_output():
    calls: list[httpx.Request] = []
    valid = {
        "schema_version": "notice-facts-v1",
        "kind": "renewal",
        "provider_id": "demo-broadband",
        "contract_reference": "DEMO-BB-2026-001",
        "quoted_total_minor": 960000,
        "currency": "INR",
        "renewal_date": "2026-12-15",
        "source_evidence": [
            {
                "field_name": "contract_reference",
                "document_id": "doc-3",
                "excerpt": "DEMO-BB-2026-001",
                "locator": None,
            }
        ],
        "conflicts": [],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(500, json={"error": "temporary"})
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(valid)}}]},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    adapter = HostedModelExtractor(
        base_url="http://localhost",
        api_key="test-key",
        model="test-model",
        allowed_hosts=("localhost",),
        client=client,
    )

    facts = adapter.extract("document text", "doc-3")
    assert len(calls) == 2
    assert isinstance(facts, NoticeFacts)
    assert facts.contract_reference == "DEMO-BB-2026-001"
    assert calls[0].headers["Authorization"] == "Bearer test-key"


def test_hosted_model_fails_closed_after_two_bad_outputs():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    adapter = HostedModelExtractor(
        base_url="http://localhost",
        api_key="test-key",
        model="test-model",
        allowed_hosts=("localhost",),
        client=client,
    )
    with pytest.raises(ModelExtractionError):
        adapter.extract("document text", "doc-4")
    assert len(calls) == 2


def test_get_extractor_defaults_to_keyless():
    settings = SimpleNamespace(mode="keyless", llm_provider="none")
    assert isinstance(get_extractor(settings, ("demo-broadband",)), KeylessExtractor)

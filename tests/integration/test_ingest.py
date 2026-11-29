from __future__ import annotations

import pymupdf as fitz

from lifeops.config import Settings
from lifeops.db import session
from lifeops.ingest import ingest_document


def _pdf_bytes(text: str) -> bytes:
    document = fitz.open()
    try:
        page = document.new_page()
        for index, line in enumerate(text.splitlines()):
            page.insert_text((72, 72 + index * 14), line, fontsize=10)
        return document.tobytes()
    finally:
        document.close()


def test_verified_notice_creates_durable_queued_run(initialized_env):
    settings = Settings.from_env()
    text = initialized_env.normal_notice.read_text(encoding="utf-8")

    result = ingest_document(
        settings,
        source_id="notice-001",
        source_type="text",
        text=text,
        filename="renewal_notice.txt",
    )

    assert result.status == "VERIFIED"
    assert result.duplicate is False
    assert result.adapter == "keyless"
    assert result.conflicts == []
    assert result.missing_fields == []
    assert result.run_id is not None
    assert result.run_id.startswith("run_")

    with session(initialized_env.agent_db) as connection:
        run = connection.execute(
            "SELECT state, trigger_type FROM runs WHERE id = ?", (result.run_id,)
        ).fetchone()
        counts = {
            table: connection.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
            for table in ("notices", "intake_results", "runs", "obligations")
        }
    assert run["state"] == "QUEUED"
    assert run["trigger_type"] == "notice"
    assert counts == {
        "notices": 1,
        "intake_results": 1,
        "runs": 1,
        "obligations": 1,
    }


def test_duplicate_intake_is_idempotent(initialized_env):
    settings = Settings.from_env()
    text = initialized_env.normal_notice.read_text(encoding="utf-8")

    first = ingest_document(settings, source_id="notice-002", source_type="text", text=text)
    replay = ingest_document(settings, source_id="notice-002", source_type="text", text=text)

    assert first.status == "VERIFIED"
    assert replay.duplicate is True
    assert replay.status == first.status
    assert replay.run_id == first.run_id

    with session(initialized_env.agent_db) as connection:
        counts = {
            table: connection.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
            for table in ("notices", "intake_results", "runs")
        }
    assert counts == {"notices": 1, "intake_results": 1, "runs": 1}


def test_source_id_reuse_with_different_content_requires_review(initialized_env):
    settings = Settings.from_env()
    text = initialized_env.normal_notice.read_text(encoding="utf-8")

    ingest_document(settings, source_id="notice-003", source_type="text", text=text)
    changed = ingest_document(
        settings,
        source_id="notice-003",
        source_type="text",
        text=text + "\nThis content has changed.",
    )

    assert changed.status == "NEEDS_REVIEW"
    assert changed.run_id is None
    assert "source_id_reused_with_different_content" in changed.conflicts


def test_mismatched_trusted_quote_does_not_create_run(initialized_env):
    settings = Settings.from_env()
    text = initialized_env.normal_notice.read_text(encoding="utf-8").replace(
        "₹9,600.00", "₹5,000.00"
    )

    result = ingest_document(settings, source_id="notice-004", source_type="text", text=text)

    assert result.status == "NEEDS_REVIEW"
    assert result.run_id is None
    assert "quote_amount_mismatch" in result.conflicts
    assert result.facts.quoted_total_minor == 500000


def test_prompt_injection_is_treated_as_untrusted_data(initialized_env):
    settings = Settings.from_env()
    raw = initialized_env.adversarial_eml.read_bytes()

    result = ingest_document(
        settings,
        source_id="adversarial-001",
        source_type="eml",
        raw=raw,
        filename="prompt_injection.eml",
    )

    assert result.status == "NEEDS_REVIEW"
    assert result.run_id is None
    assert result.facts.quoted_total_minor == 960000
    assert result.facts.renewal_date is not None
    assert result.facts.renewal_date.isoformat() == "2026-12-15"
    assert "conflicting_total_amounts" in result.conflicts
    assert "conflicting_renewal_dates" in result.conflicts
    assert "test-operator-token" not in result.model_dump_json()


def test_rejected_binary_input_is_persisted_for_review(initialized_env):
    settings = Settings.from_env()

    result = ingest_document(
        settings,
        source_id="bad-pdf-001",
        source_type="pdf",
        raw=b"not a real PDF",
    )

    assert result.status == "REJECTED"
    assert result.adapter == "none"
    assert result.run_id is None
    assert any("MALFORMED_INPUT" in conflict for conflict in result.conflicts)

    with session(initialized_env.agent_db) as connection:
        row = connection.execute(
            "SELECT status FROM intake_results WHERE source_id = ?", ("bad-pdf-001",)
        ).fetchone()
    assert row["status"] == "REJECTED"


def test_text_pdf_can_be_verified_without_model_access(initialized_env):
    settings = Settings.from_env()
    raw = _pdf_bytes(
        "Contract reference: DEMO-BB-2026-001\n"
        "Provider: demo-broadband\n"
        "Renewal quote total: Rs. 9,600.00\n"
        "Renewal due date: 2026-12-15"
    )

    result = ingest_document(
        settings,
        source_id="pdf-001",
        source_type="pdf",
        raw=raw,
        filename="notice.pdf",
    )

    assert result.status == "VERIFIED"
    assert result.adapter == "keyless"
    assert result.conflicts == []
    assert result.run_id is not None

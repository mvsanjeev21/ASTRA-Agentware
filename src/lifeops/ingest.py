from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from lifeops.config import Settings
from lifeops.control import read_latch
from lifeops.db import session
from lifeops.evidence import validate_evidence, verify_facts
from lifeops.extraction import ModelExtractionError, get_extractor
from lifeops.intake import IntakeError, parse_document
from lifeops.schemas import IntakeResult, NoticeFacts, empty_notice_facts
from lifeops.timeutil import utc_now_iso


SOURCE_NAMESPACE = "local"


def _stable_id(kind: str, seed: str) -> str:
    value = uuid.uuid5(uuid.NAMESPACE_URL, f"lifeops:{kind}:{seed}")
    return f"{kind}_{value.hex}"


def _known_providers(agent_db: Any) -> tuple[str, ...]:
    with session(agent_db) as connection:
        rows = connection.execute(
            "SELECT DISTINCT provider_id FROM contracts ORDER BY provider_id"
        ).fetchall()
    return tuple(str(row["provider_id"]) for row in rows)


def _facts_json(facts: NoticeFacts) -> str:
    return facts.model_dump_json()


def _evidence_json(facts: NoticeFacts) -> str:
    return json.dumps(
        [item.model_dump(mode="json") for item in facts.source_evidence],
        sort_keys=True,
        separators=(",", ":"),
    )


def _create_result(
    *,
    notice_id: str,
    source_id: str,
    source_type: str,
    content_hash: str,
    status: str,
    duplicate: bool,
    run_id: str | None,
    adapter: str,
    facts: NoticeFacts,
    conflicts: list[str],
    missing: list[str],
) -> IntakeResult:
    return IntakeResult(
        notice_id=notice_id,
        source_id=source_id,
        source_type=source_type,
        content_sha256=content_hash,
        status=status,  # type: ignore[arg-type]
        duplicate=duplicate,
        run_id=run_id,
        adapter=adapter,  # type: ignore[arg-type]
        facts=facts,
        conflicts=sorted(set(conflicts)),
        missing_fields=sorted(set(missing)),
    )


def _persist_result(settings: Settings, result: IntakeResult, now: str) -> None:
    with session(settings.db_path) as connection:
        connection.execute(
            """
            INSERT INTO intake_results(
                id, notice_id, source_id, source_namespace, source_type,
                content_sha256, status, duplicate, run_id, adapter,
                facts_json, conflicts_json, missing_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_namespace, source_id, content_sha256) DO NOTHING
            """,
            (
                _stable_id("intake", f"{result.source_id}:{result.content_sha256}"),
                result.notice_id,
                result.source_id,
                SOURCE_NAMESPACE,
                result.source_type,
                result.content_sha256,
                result.status,
                int(result.duplicate),
                result.run_id,
                result.adapter,
                _facts_json(result.facts),
                json.dumps(result.conflicts, sort_keys=True),
                json.dumps(result.missing_fields, sort_keys=True),
                now,
            ),
        )


def _ensure_notice(
    settings: Settings,
    *,
    source_id: str,
    source_type: str,
    content_hash: str,
    filename: str | None,
    now: str,
) -> tuple[str, str | None]:
    notice_id = _stable_id("notice", f"{source_id}:{content_hash}")
    with session(settings.db_path) as connection:
        existing = connection.execute(
            "SELECT id, content_sha256 FROM notices WHERE source_namespace = ? AND source_id = ?",
            (SOURCE_NAMESPACE, source_id),
        ).fetchone()
        if existing is not None and existing["content_sha256"] == content_hash:
            return str(existing["id"]), content_hash
        if existing is not None:
            return str(existing["id"]), "CONFLICT"

        connection.execute(
            """
            INSERT INTO notices(
                id, source_namespace, source_id, content_sha256,
                received_at, source_type, raw_ref
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (notice_id, SOURCE_NAMESPACE, source_id, content_hash, now, source_type, filename),
        )
        return notice_id, None


def _create_verified_run(
    settings: Settings,
    *,
    notice_id: str,
    source_id: str,
    content_hash: str,
    facts: NoticeFacts,
    contract_id: str,
    now: str,
) -> str:
    if facts.renewal_date is None or facts.quoted_total_minor is None:
        raise ValueError("verified facts must contain date and total")
    due_date = facts.renewal_date.isoformat()
    fingerprint_source = f"{contract_id}:{due_date}:{facts.quoted_total_minor}"
    fingerprint = hashlib.sha256(fingerprint_source.encode("utf-8")).hexdigest()

    obligation_id = _stable_id("obligation", fingerprint)
    run_id = _stable_id("run", f"notice:{content_hash}:{source_id}")
    trigger_key = f"notice:{content_hash}"

    with session(settings.db_path) as connection:
        connection.execute(
            """
            INSERT OR IGNORE INTO obligations(
                id, contract_id, notice_id, due_date, facts_json,
                evidence_json, fingerprint, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                obligation_id,
                contract_id,
                notice_id,
                due_date,
                _facts_json(facts),
                _evidence_json(facts),
                fingerprint,
                now,
            ),
        )
        connection.execute(
            """
            INSERT OR IGNORE INTO runs(
                id, obligation_id, state, outcome, revision, step_count,
                deadline_at, stop_epoch, created_at, updated_at,
                trigger_key, trigger_type
            ) VALUES (?, ?, 'QUEUED', NULL, 0, 0, NULL, 0, ?, ?, ?, 'notice')
            """,
            (run_id, obligation_id, now, now, trigger_key),
        )
        row = connection.execute(
            "SELECT id FROM runs WHERE trigger_key = ?",
            (trigger_key,),
        ).fetchone()
    return str(row["id"])


def ingest_document(
    settings: Settings,
    *,
    source_id: str,
    source_type: str,
    text: str | None = None,
    raw: bytes | None = None,
    filename: str | None = None,
    extractor: Any | None = None,
) -> IntakeResult:
    """Parse, extract, verify, dedupe and persist one notice. No orchestration is run."""
    now = utc_now_iso()
    content_hash = hashlib.sha256(
        (text.encode("utf-8") if text is not None else raw or b"")
    ).hexdigest()

    try:
        parsed = parse_document(
            source_type=source_type,  # type: ignore[arg-type]
            text=text,
            raw=raw,
            max_chars=settings.max_text_chars,
        )
    except IntakeError as exc:
        notice_id, state = _ensure_notice(
            settings,
            source_id=source_id,
            source_type=source_type,
            content_hash=content_hash,
            filename=filename,
            now=now,
        )
        result = _create_result(
            notice_id=notice_id,
            source_id=source_id,
            source_type=source_type,
            content_hash=content_hash,
            status="REJECTED",
            duplicate=False,
            run_id=None,
            adapter="none",
            facts=empty_notice_facts(),
            conflicts=[exc.code, str(exc)],
            missing=["usable_document"],
        )
        _persist_result(settings, result, now)
        return result

    notice_id, state = _ensure_notice(
        settings,
        source_id=source_id,
        source_type=parsed.source_type,
        content_hash=content_hash,
        filename=filename,
        now=now,
    )
    if state == "CONFLICT":
        result = _create_result(
            notice_id=notice_id,
            source_id=source_id,
            source_type=parsed.source_type,
            content_hash=content_hash,
            status="NEEDS_REVIEW",
            duplicate=False,
            run_id=None,
            adapter="none",
            facts=empty_notice_facts("unknown"),
            conflicts=["source_id_reused_with_different_content"],
            missing=["manual_source_review"],
        )
        _persist_result(settings, result, now)
        return result

    with session(settings.db_path) as connection:
        duplicate_row = connection.execute(
            """
            SELECT * FROM intake_results
            WHERE source_namespace = ? AND source_id = ? AND content_sha256 = ?
            ORDER BY id DESC LIMIT 1
            """,
            (SOURCE_NAMESPACE, source_id, content_hash),
        ).fetchone()
    if duplicate_row is not None:
        facts = NoticeFacts.model_validate_json(duplicate_row["facts_json"])
        return _create_result(
            notice_id=notice_id,
            source_id=source_id,
            source_type=parsed.source_type,
            content_hash=content_hash,
            status=duplicate_row["status"],
            duplicate=True,
            run_id=duplicate_row["run_id"],
            adapter=duplicate_row["adapter"],
            facts=facts,
            conflicts=json.loads(duplicate_row["conflicts_json"]),
            missing=json.loads(duplicate_row["missing_json"]),
        )

    selected_extractor = extractor or get_extractor(
        settings, known_providers=_known_providers(settings.db_path)
    )
    try:
        facts = selected_extractor.extract(parsed.text, notice_id)
    except ModelExtractionError as exc:
        result = _create_result(
            notice_id=notice_id,
            source_id=source_id,
            source_type=parsed.source_type,
            content_hash=content_hash,
            status="REJECTED",
            duplicate=False,
            run_id=None,
            adapter=getattr(selected_extractor, "name", "none"),
            facts=empty_notice_facts(),
            conflicts=["model_extraction_failed", str(exc)],
            missing=["model_output"],
        )
        _persist_result(settings, result, now)
        return result

    evidence_conflicts, missing_fields = validate_evidence(facts, parsed.text)
    verification = verify_facts(
        facts,
        agent_db=settings.db_path,
        sandbox_db=settings.sandbox_db_path,
        source_text=parsed.text,
    )

    conflicts = sorted(set(evidence_conflicts + list(verification.conflicts)))
    missing = sorted(set(missing_fields + list(verification.missing_fields)))
    if parsed.truncated:
        conflicts.append("source_truncated")
    if parsed.warnings:
        conflicts.extend(parsed.warnings)

    run_id = None
    status = "NEEDS_REVIEW"
    if read_latch(settings).stop_enabled:
        conflicts.append("stop_latch_active")
    elif not conflicts and not missing:
        run_id = _create_verified_run(
            settings,
            notice_id=notice_id,
            source_id=source_id,
            content_hash=content_hash,
            facts=facts,
            contract_id=verification.contract_id or "",
            now=now,
        )
        status = "VERIFIED"

    result = _create_result(
        notice_id=notice_id,
        source_id=source_id,
        source_type=parsed.source_type,
        content_hash=content_hash,
        status=status,
        duplicate=False,
        run_id=run_id,
        adapter=getattr(selected_extractor, "name", "none"),
        facts=facts,
        conflicts=conflicts,
        missing=missing,
    )
    _persist_result(settings, result, now)
    return result

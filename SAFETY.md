# SAFETY.md

## Current enforcement in code

- No real provider, payment, email, calendar, browser, or shell integration exists.
- Sandbox writes require the `X-Sandbox-Token` header when a service token is configured; startup initialization generates this token into gitignored `.env`.
- Draft and deadline payloads are validated by Pydantic models with `extra='forbid'`.
- Idempotency keys are unique: the same key with the same payload returns the stored record; the same key with a different payload returns `409`.
- Databases are separate local SQLite files under gitignored `runtime/`.
- Services bind to `127.0.0.1` by default.
- Health endpoints do not return tokens, paths to secrets, or raw document content.
- No success result is seeded into either database.
- Intake is bounded: 2 MB per input, 20 PDF pages, and 200,000 extracted characters by default.
- Only text, plain/HTML `.eml`, and text-layer PDFs are accepted; scripts and styles are ignored and scanned/image-only PDFs are rejected.
- Document content is treated strictly as data. Prompt-injection text produces `NEEDS_REVIEW` and no run.
- Negative money tokens are rejected before minor-unit conversion; a leading minus is never silently converted to a positive total.
- Evidence excerpts are capped at 400 characters and must be present in the normalized source text.
- A run is queued only after the facts match the seeded contract and trusted sandbox quote; mismatches produce `NEEDS_REVIEW` with no run.
- The hosted-model adapter is disabled by default, requires an allowlisted host and explicit key, has no tool access, and retries at most once.
- The Phase 2 worker processes one queued run at a time through legal, revision-checked state transitions and persists a checkpoint history.
- Every tool call is authorized by a minimal default-deny policy with run scope, verified-fact, loopback-origin, resource-scope, step, and tool-budget checks.
- The typed dispatcher allows only fixed local sandbox routes; shell, browser, email, payment, activation, arbitrary HTTP, and raw SQL actions are denied.
- A `PLANNED` action intent with a canonical payload hash is persisted before each sandbox write; replay reuses verified intents instead of repeating writes.
- Every sandbox write is followed by readback by real resource ID and idempotency key. A payload/hash/field mismatch ends in `NEEDS_REVIEW`, never `PREPARED`.
- Plans are ranked only over a comparable 12-month horizon with complete fee evidence; incomplete or uncertain cheaper options route to `NEEDS_REVIEW` rather than a guessed switch.
- A durable stop latch increments a stop epoch; every dispatch and approval consumption re-checks the latch, so stop wins over queued work and approvals.
- In-flight tasks are cancelled on stop; a stopped run records `NEEDS_RECONCILIATION` and receives no new effectful dispatch.
- Restart recovery reads durable state and the sandbox before making any terminal claim; unresolved effects become `tool.unknown` and are reconciled without repeating writes.
- Approvals bind exact draft revision, catalog version, amount, currency, run, TTL, and stop epoch. Changed terms, expiry, reuse, decline, or a new stop epoch are denied.
- Sandbox activation requires one unconsumed approval, the local write token, the typed dispatcher, and readback; replay is denied.
- Control, events, export, approval, and activation endpoints require `X-Operator-Token`; unauthenticated requests receive `401`.
- Audit payloads pass an allowlist and redact emails and token/secret/API-key patterns before durable storage and JSONL export.
- The operator dashboard is a local HTML shell served over loopback; it polls real backend endpoints and never embeds notices, tokens, or simulated progress.
- Dashboard run evidence is assembled server-side from durable SQLite state and redacted events; the browser cannot invent a successful outcome.
- The operator token stays in a browser password field and is sent only as a request header; start scripts bind to `127.0.0.1` and never print tokens.
- Dashboard stop/resume and approval/activation buttons call the same operator-authenticated endpoints as the CLI; no UI route bypasses policy.
- Phase 5 validation runs against isolated temporary SQLite databases and the in-process loopback sandbox app; it does not touch seeded runtime state or external services.
- Validation artifacts record only outcomes, counts and sanitized traces; generated tokens and synthetic PII literals are checked for absence.
- The validation harness found and fixed a real negative-amount parsing defect; the fix has a regression test.

Relevant code:

- `src/lifeops/config.py` - environment parsing and local token generation
- `src/lifeops/migrations.py` - agent database schema and transaction setup
- `src/lifeops/intake.py` - bounded, non-executing document parsers
- `src/lifeops/extraction.py` - keyless extractor and allowlisted optional model adapter
- `src/lifeops/evidence.py` - evidence and trusted-data verification
- `src/lifeops/ingest.py` - dedupe and durable run queueing without execution
- `src/lifeops/scheduler.py` - due-window run creation
- `src/lifeops/worker.py` - local inbox polling and single-run execution
- `src/lifeops/orchestrator.py` - state machine, checkpoints, action intents, independent readback
- `src/lifeops/policy.py` - default-deny authorization checks
- `src/lifeops/tools.py` - typed loopback-only sandbox dispatcher
- `src/lifeops/ranking.py` - complete-cost comparison and fail-closed rejections
- `src/lifeops/control.py` - stop latch, coordinator, admission and cancellation
- `src/lifeops/recovery.py` - read-only reconciliation and unknown-effect handling
- `src/lifeops/approvals.py` - exact-term, TTL and stop-epoch-bound approvals
- `src/lifeops/activation.py` - one-shot sandbox activation
- `src/lifeops/audit.py` - allowlisted redaction, event list and JSONL export
- `src/lifeops/dashboard.py` - durable-state mappings, assembled operator view, polling HTML shell
- `src/lifeops/release_validation.py` - isolated synthetic/fault validation, measured report and sanitized trace artifacts
- `src/sandbox/api.py` - token gate, schema validation, idempotency handling, fault controls and activation readback
- `src/sandbox/seed.py` - synthetic catalog seed

## Not implemented yet

- Official Trap Pack execution and sanitized official case results (`status.json` records `not_run`)
- Clean-clone test and publication because no `git` executable is available
- Three-minute demo recording and external submission
- Real provider activation, payments, messages, or account changes
- Full submission-grade trace format beyond the redacted audit stream

These remain out of scope after Phase 5 local validation. Their design is in `docs/SPEC.md`, but no behavioral claim is made here.

## Residual risks

- Local service and operator tokens protect loopback endpoints only; they are not production authentication for the finished product.
- SQLite is local and single-process by design. The Phase 3 coordinator is also single-process; remote exposure would require authentication, network policy, and distributed coordination work not yet done.
- Intake verification is deliberately narrow and relies on the seeded synthetic contract/quote shape; unseen notice formats may be routed to `NEEDS_REVIEW`.
- The keyless extractor uses deterministic text patterns, not a general language model. False positives and false negatives are handled by failing closed rather than acting.
- Hosted-model output is schema-checked but not trusted for effects; trusted verification still gates every run. No live provider call is claimed.
- Delayed pre-commit cancellation is available only through operator-protected `TEST_FAULTS` in the local sandbox; no real provider failure mode is exercised.
- The local dashboard holds the operator token in browser memory for the current page only; there is no TLS, session management, or remote exposure, and it must not be treated as production authentication.
- The approval panel prefills terms from durable state but leaves revision entry to the operator because the agent database does not store the sandbox revision; exact-term enforcement still rejects changed or stale terms.
- The dashboard uses server-rendered HTML instead of the spec's proposed Streamlit stack because the local disk could not accommodate the dependency tree. This is a documented implementation deviation, not a claim of equivalent framework features.
- The 20 normal and 24 adversarial/fault cases are internal synthetic checks. They are not the official Trap Pack and are not proof of production reliability.
- No external organizer channel, video capture, clean clone, or submission process was exercised; no registration, form or deadline claim is made.
- No production security or reliability claim is made.

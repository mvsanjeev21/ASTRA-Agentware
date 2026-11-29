# AGENT.md - Organizer-facing project description

## Track

Agentware 2026, Track 2: **Life Admin**.

## One-line pitch

An autonomous renewal agent that prepares and verifies household obligations safely.

## What the agent is intended to do

LifeOps will watch for a renewal notice or due date, extract and verify the obligation, compare the trusted current offer with eligible alternatives, save a deadline, prepare a sandbox switch draft, independently read it back, and stop with a clear outcome. It does not perform real payments or touch real provider accounts.

## Current implementation state

- Phases 0, 1, 2, 3, and 4 are complete. The agent can ingest a synthetic renewal notice and autonomously reach `PREPARED` with a verified sandbox deadline and draft, or `NO_SWITCH_NEEDED` with a deadline only.
- A durable worker executes queued runs through a revision-checked state machine with persistent checkpoints and an action ledger recorded before writes.
- A minimal default-deny policy and typed loopback-only tool dispatcher gate every action; no model or document content can authorize an effect.
- Phase 3 adds an operator stop latch, task cancellation, read-only restart recovery, exact-term approvals, one-shot sandbox activation, and redacted audit export.
- Default mode is keyless and uses no model. An explicit hosted-model adapter exists but is disabled unless configured with an allowlisted endpoint and key; it is injected and mocked in tests.
- Phase 4 adds a live operator view backed by real APIs, `demo` CLI commands, and loopback-only one-click start scripts.
- Phase 5 local validation passed: 20 synthetic normal variants, 24 adversarial/fault cases, 100/100 required-field matches, 0 model calls, and sanitized real trace export. The external submission gate remains pending.
- Official Trap Pack handling, clean-clone verification, demo recording and submission are not claimed; `tests/trap_pack_results/status.json` records `not_run` honestly.
- `docs/SUBMISSION_CHECKLIST.md` and `tests/phase5_results/submission_manifest.json` provide a local handoff record only; no external step is authorized by them.

## Architecture

- `lifeops.api`: backend health, intake submission/readback, run listing/detail, due checks, worker, control, audit, approval, activation, operator HTML, and assembled dashboard-view endpoints; loopback by default.
- `sandbox.api`: independent local provider sandbox with its own SQLite database, operator-protected fault controls, and activation routes.
- `lifeops.cli`: initialization, reset, notice ingestion, one-shot worker, due checks, status/stop/resume, events/export, approvals, activation, and `demo reset/ingest/run-status` commands.
- Intake modules: bounded parsers, keyless extractor, evidence/trusted-data verification, dedupe and scheduler.
- Phase 2 modules: `worker` (inbox + queue), `orchestrator` (state machine/checkpoints/intents), `policy` (default-deny), `tools` (typed sandbox dispatcher), and `ranking` (complete-cost engine).
- Phase 3 modules: `control` (stop latch/coordinator), `recovery` (read-only reconciliation), `approvals` (exact terms/TTL/stop epoch), `activation` (one-shot sandbox effect), and `audit` (redaction/export).
- Phase 4 modules: `dashboard` (pure durable-state mappings, polling HTML shell, assembled operator view) and `scripts/start_local.*` (loopback startup).
- Phase 5 modules: `release_validation` (synthetic case inventory, isolated setup, measured checks, sanitized artifacts), `scripts/validate_release.py`, and `scripts/submission_manifest.py`.
- Two databases: `runtime/lifeops.db` and `runtime/provider.db`.
- All writes are real SQLite writes; all terminal claims require independent readback from persisted state.

## Tools currently exposed

Backend routes for health, intake submission/readback, run listing/detail, due checks, operator-protected control status/stop/resume, run events and JSONL export, approvals, activations, the operator HTML shell (`/ui`), and the assembled dashboard view (`/v1/dashboard/{run_id}`). Read-only sandbox routes for health, quote, plans, deadlines by ID/key, drafts by ID/key, and generic actions by key. Write routes for deadlines and drafts require a local service token and use idempotency keys; activation requires a consumed approval plus the write token. The worker uses a typed subset of those routes only; it has no shell, browser, email, payment, or arbitrary HTTP capability.

## Autonomy boundary

No effectful tool is available to a model. Intake, queueing, and execution are deterministic and keyless by default. The optional hosted-model adapter only produces typed facts; it cannot call tools or authorize effects. Sandbox effects are limited to local deadline and draft writes, each preceded by a persisted action intent and followed by independent readback. Phase 3 activation is a sandbox-only effect that requires an exact, unconsumed, current operator approval and a fresh stop epoch; stop always takes precedence. Real provider activation, payments, messages, and account changes remain out of scope.

## Evidence and trace

Phase 1 stores bounded source excerpts with each extracted fact and verifies them against seeded trusted data before a run is queued. Phase 2 adds a durable checkpoint history, comparison record with costs/rejections/evidence refs, an action ledger with payload hashes and provider refs, and readback verification before terminal success. Phase 3 adds a redacted audit stream that records intent, policy decision, dispatch, result, or `unknown`, plus recovery evidence and JSONL export. Phase 4 maps those durable records into a live dashboard without embedding fixture constants or secrets. Phase 5 exports a real sanitized JSONL trace from a completed run and records measured coverage in `tests/phase5_results/`. A full official submission trace format remains future work; the canonical specification is `docs/SPEC.md`.

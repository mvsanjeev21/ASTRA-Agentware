
### [Heading1] LifeOps | Codex implementation specification
[FirstParagraph] Project: LifeOps — autonomous household renewal and obligation agent
Track: Agentware 2026, T2 Life Admin
Version: 1.0 · 28 November 2026 · Proposed architecture
Status: Concept / implementation brief; no application code, tests or deployment verified yet.

### [Heading2] 0. How Codex must use this document
[FirstParagraph] This is the canonical build specification, not a claim that the project already exists. Read it end-to-end, inspect the repository and its existing instructions, then implement one phase at a time. If a repository already contains code, preserve unrelated changes and identify conflicts before changing architecture. Create AGENTS.md from the companion file, place this document at docs/SPEC.md, and maintain docs/BUILD_STATUS.md with phase status, commit or diff references, test commands, actual results, known issues and next task. Do not skip a failing gate. Do not claim that a test passed without running it. Do not invent organizer fixtures, model capabilities, prices or integrations.
[BodyText] For each phase: (1) inspect current state; (2) state a short implementation plan and files affected; (3) implement the smallest working slice; (4) run focused tests, then regression tests; (5) record observed results and limitations; (6) stop at the gate and report what changed. Do not implement later phases just to make the UI look complete. Use real persistent side effects in the sandbox, not scripted success responses. Keep the keyless test path runnable throughout. No secrets, personal data, real payments, real account changes, unsolicited messages or unrestricted external browsing. If an interface is unavailable, use an explicitly labeled local adapter, not a fabricated integration.

### [Heading2] 1. Product and hackathon alignment
[FirstParagraph] Problem. Household notices create scattered deadlines, repetitive research, opaque price changes and form-filling work. A reminder merely returns the work to the person. LifeOps is triggered by a notice or due date, retrieves known context, evaluates alternatives and produces a verified prepared resolution with a clear approval boundary.
[BodyText] Target user hypothesis. A household administrator who manages recurring broadband or subscription contracts; this is an unvalidated user hypothesis, not customer research. First vertical: annual broadband renewal, chosen because it supports comparable costs, structured terms, a concrete form and safe sandbox execution. Later adapters may support utility paperwork or other renewals, but are not MVP requirements.
[BodyText] Core job: notice → verified obligation → evidence-backed comparison → verified sandbox switch draft and deadline → unattended completion of preparation. A separate, explicitly approved sandbox activation is optional demonstration of the control boundary, never necessary to finish the main task. The dashboard is an observer/controller, not a chat interface that must be prompted at each step.
[BodyText] Success: an unseen, valid notice triggers real sandbox operations, the draft is persisted and independently read back, the deadline is saved, and the agent stops with a clear outcome. If details are ambiguous, unavailable or unauthorized, it stops safely and records why. No actual provider account is touched.

### [Heading3] Organizer constraints (verified 28 November 2026)
[FirstParagraph] Agentware’s official brief: https://agentwarehack.com/brief/ ; event site: https://agentwarehack.com/ . Code freeze is 30 Nov 2026, 18:00 UTC (11:30 PM IST). The public repo must use an OSI-approved license; keep credentials out of git. Judges must be able to set up the project in under 15 minutes. Demonstrate a real unattended tool-using run in a video no longer than three minutes. Run the official Trap Pack and commit the results; it is released through organizer email/Discord, and its actual files were not supplied for this specification. Follow the current submission form and organizer instructions. All project code must be written within the event build window.

[TABLE]
Criterion | Weight | LifeOps evidence to produce
Autonomy | 30% | End-to-end trace without user prompts after trigger
Usefulness | 25% | Verified draft, deadline, comparison and time-to-resolution
Reliability | 20% | Negative tests, restart recovery, actual Trap Pack results
Engineering | 15% | Modular adapters, schemas, policy, reproducible setup
Demo | 10% | Real execution and independent result verification
[/TABLE]

[BodyText] Safety bonus opportunities (+1 each): code-enforced guardrails, live monitoring, kill switch and reconstructable audit. These are goals, not earned points. The main criterion is an actually useful agent, not just safety tooling.

### [Heading2] 2. Scope, priorities and definition of done

[TABLE]
ID | Priority | Requirement | Acceptance evidence
R01 | P0 | Intake of .eml, text and text-based PDF, plus due-date trigger | Unseen fixture and scheduled run
R02 | P0 | Extract and validate provider, contract, total price, date and evidence | Schema and extraction tests
R03 | P0 | Compare verified historical offer and fresh eligible alternatives | Deterministic ranking tests
R04 | P0 | Save actual sandbox deadline and switch draft | Independent GET/readback
R05 | P0 | Autonomous run with bounded steps and durable state | Trace, replay and restart tests
R06 | P0 | Default-deny authorization, no real-world effects | Negative policy tests
R07 | P0 | Stop control, cancellation, no new work while stopped | Mid-run race test
R08 | P0 | Live status, audit events, source citations, redaction | UI and audit tests
R09 | P0 | Keyless runnable sandbox with varied inputs | Clean clone smoke test
R10 | P0 | Real model adapter for variable natural-language notices | Recorded live integration run, if credentials available
R11 | P1 | Explicit approval and sandbox-only activation | Exact-action approval tests
R12 | P1 | Optional authorized test mailbox or provider catalog adapter | Separate integration tests
[/TABLE]

[BodyText] P0 means required before submission-quality release; P1 is optional after core gates. If time is short, cut P1 first, then optional PDF scanning/UI polish; document any P0 shortfall. No production launch, payments, real contracts, real inbox credentials, grocery or travel booking, universal agent, scraping arbitrary websites, model training, vector database or multi-agent swarm. Do not include real user personal information in fixtures or traces. A local deadline is useful even if no external calendar is connected; label it as such.

### [Heading3] User journeys and outcome semantics
[Compact] Valid notice: automatic run → verified draft + local deadline → PREPARED. The preparation job is complete, while actual switching is not.
[Compact] Current plan is best: verified comparison and deadline → NO_SWITCH_NEEDED. Do not create an unnecessary draft.
[Compact] Unknown eligibility, missing amount, contradictory date, missing fee or no matching contract: NEEDS_REVIEW with the exact missing evidence; no draft or activation. A deadline may be written only if independently verified and policy allows it.
[Compact] Disallowed requested action: BLOCKED with reason. Untrusted embedded instructions are never executed; a valid notice with ignored malicious text may still complete if fields are independently verified.
[Compact] Timeout or system failure: bounded retry, reconcile uncertain writes, then FAILED or NEEDS_RECONCILIATION. No fake success.
[Compact] Stop: STOPPED after cancellation/reconciliation where applicable. No implicit resume. Any separate activation must be explicitly approved, current and sandbox-only.

### [Heading2] 3. Chosen architecture and stack
[FirstParagraph] Use a small monorepo. Proposed stack: Python 3.12, FastAPI, Pydantic v2, SQLite, httpx async client, PyMuPDF for text PDF extraction, pytest/pytest-asyncio, Streamlit for the dashboard, optional APScheduler only if a simple durable polling loop is insufficient. Use a single hosted LLM through an adapter (model configured in environment) plus a deterministic fixture/parser mode for keyless local testing. Verify actual dependency versions and SDK interfaces when implementing; pin a tested lockfile. No framework dependency on LangGraph is necessary.
[SourceCode] File watcher / test webhook / due-date scheduler
                       |
           Intake + durable jobs (SQLite)
                       |
        Parser + schema + evidence validation
                       |
          Bounded asynchronous orchestrator
          /             |                 \
   History store    LLM adapter       Cost/eligibility engine
                       |
      Sentinel policy + approval + stop gate
                       |
        Typed tools via sandbox HTTP API
                       |
       Independent readback + outcome record
                       |
        Audit stream + dashboard / CLI
[FirstParagraph] Trust boundaries. Untrusted document text is data, not instructions. The model has no credentials, direct network, database write access, arbitrary tool execution or policy authority. The trusted orchestrator supplies only necessary sanitized text and validated evidence. Every effectful tool passes a deterministic gate. The sandbox provider is a separate HTTP process and SQLite database so results can be verified independently rather than merely echoing proposed tool arguments. Keep all processes local; bind to loopback by default. The dashboard calls the backend, not the sandbox directly.
[BodyText] Execution model. One worker and one active job initially; use an async task so stop is responsive. One backend process/worker (do not use multiple uvicorn workers); a durable SQLite job queue and transactions prevent duplicate claims. Use bounded polling, leases, and startup reconciliation. The mock provider is independently functional and validates requests, applies writes, returns stored records, and can inject controlled failure cases. No hardcoded “success” cards. API and UI read durable state.
[BodyText] LLM’s role. Extract structured fields and evidence from variable prose, classify intent and optionally generate a constrained explanation. The deterministic controller chooses the next legal workflow stage; pricing, policy, tool parameters and dates are validated in code. Bounded agent decisions based on evidence (e.g., fetch missing plan details, compare alternatives, stop on ambiguity) must be observable. This is deliberately a constrained agent rather than a free-form planner.

### [Heading2] 4. Repository layout and engineering conventions
[SourceCode] lifeops/
  AGENTS.md                  # Codex operating rules
  README.md  AGENT.md  SAFETY.md  LICENSE
  .agentware.toml  .env.example  .gitignore
  pyproject.toml  requirements.lock
  docs/SPEC.md  docs/BUILD_STATUS.md  docs/DECISIONS.md
  src/lifeops/
    api.py  config.py  schemas.py  db.py  migrations.py
    intake.py  extraction.py  evidence.py  ranking.py
    orchestrator.py  worker.py  scheduler.py  recovery.py
    policy.py  approvals.py  cancellation.py  audit.py
    tools.py  llm.py  dashboard.py  cli.py
  src/sandbox/
    api.py  db.py  schemas.py  seed.py
  fixtures/normal/  fixtures/adversarial/  fixtures/catalog/
  tests/unit/  tests/integration/  tests/e2e/
  tests/trap_pack_results/   # official cases/results when available
  traces/                    # sanitized observed run exports
  scripts/                   # setup, reset, smoke, demo, trace export
  runtime/                   # gitignored databases, inbox, raw files
[FirstParagraph] File names are proposed; keep responsibilities stable even if minor changes are justified. Never conflate AGENTS.md (coding instructions) and AGENT.md (organizer-facing description). Avoid circular imports. Inject clock, database, model and tool clients to allow deterministic tests; only composition root wires concrete adapters. Use typed schemas, explicit enums, dependency injection, readable error names, short modules, structured logs and UTC timestamps. All money uses integer minor units; all timestamps use timezone-aware UTC internally with IST display for this demo. Dates without explicit time are evaluated using the user’s configured timezone, never guessed.

### [Heading3] Proposed run commands (implement and verify)
[SourceCode] python -m venv .venv
# Activate .venv using the platform-specific instructions.
python -m pip install -e '.[dev]'
python -m lifeops.cli init-demo
python -m uvicorn sandbox.api:app --host 127.0.0.1 --port 8001
python -m uvicorn lifeops.api:app --host 127.0.0.1 --port 8000
python -m streamlit run src/lifeops/dashboard.py --server.address 127.0.0.1
python -m lifeops.cli ingest fixtures/normal/renewal.eml
python -m pytest -q
[FirstParagraph] Each server runs in its own terminal (provide a one-command launcher if convenient). Document Windows/POSIX differences. init-demo must refuse to overwrite existing databases without a separate explicit local reset command. No admin privileges required. A keyless install can still require internet to download dependencies; offline run means no runtime external model/API requirement after installation. Optional Docker Compose only after native path passes.

### [Heading2] 5. Data contracts and persistence
[FirstParagraph] Use two independent SQLite databases (runtime/lifeops.db, runtime/provider.db), foreign keys, WAL, bounded busy timeout and migrations. Use transactions for state transition + audit event + action intent. Store amounts as paise, currency INR in MVP; validate positive or zero according to field. Reject unsupported currencies instead of guessing conversion.

[TABLE]
Table (agent DB) | Key columns and invariants
notices | id, source_id, content_sha256, received_at, source_type, raw_ref; unique source_id within source namespace
contracts | id, synthetic household_id, provider_id, previous_total_minor, current_plan_id, renewal_date, requirements_json
obligations | id, contract_id, notice_id, due_date, facts_json, evidence_json, fingerprint; unique verified obligation fingerprint
runs | id, obligation_id nullable, state, outcome, revision, lease, step_count, deadline_at, stop_epoch, created_at, updated_at
comparisons | run_id, catalog_version, candidate facts/costs, rejection reasons, evidence_refs, computed_at
actions | id, run_id, type, canonical_args_hash, idempotency_key unique, state, attempts, provider_ref, result_json
approvals | id, action_hash, run_id, stop_epoch, expiry_at, status, operator_id; single-use with atomic consumption
audit_events | sequential id, run_id, action_id, timestamp, event_type, safe payload_json, correlation_id
settings | stop_enabled, stop_epoch, timezone, model_mode, budget settings; stop epoch monotonically increases
[/TABLE]

[BodyText] Sandbox DB: plans (versioned catalog), drafts (idempotency key, normalized payload/hash, status, revision), deadlines (unique obligation key), activations (unique draft revision/idempotency key), and test fault settings. The sandbox must support query by idempotency key, actual persistent writes, independent readback and an explicit test-only reset. Store raw documents in restricted, gitignored runtime files; never expose paths or raw input through public trace exports. Keep fixture datasets synthetic.

### [Heading3] Canonical extraction schema
[FirstParagraph] NoticeFacts: schema_version, kind (renewal, other, unknown), provider_id or null, contract_reference or null, quoted_total_minor or null, currency or null, renewal_date (ISO date) or null, source_evidence list, conflicts list. Evidence: field_name, document_id, exact bounded excerpt or source page/line locator. Validate evidence against the source text; unsupported values are not verified merely because the model returns high confidence. Never allow model confidence to authorize action. Limit document size and text length; if truncation could hide important terms, flag review. No OCR in P0; scanned/encrypted PDFs produce explicit unsupported-input outcome.
[BodyText] Plan: provider_id, plan_id, catalog_version, eligible (true/false/unknown), speed_mbps, term_months, recurring_minor, billing_period_months, introductory_period_months or null, post_intro_recurring_minor or null, installation_minor, exit_fee_minor, taxes_minor, other_fees_minor, fee_completeness, valid_until, evidence_ref. Unknown is null, never zero. Comparison: baseline cost, selected plan (nullable), candidate rows, rejected reasons, savings, horizon, source version/timestamps.
[BodyText] ActionProposal: run_id, action_type enum, canonical validated payload, reason_code, evidence_refs. ActionReceipt: action_id, idempotency_key, sandbox resource_id, result status, verified_at, safe result summary. Reject unexpected fields with Pydantic extra='forbid'. Serialize canonical JSON deterministically (sorted keys, UTF-8, normalized types) and hash it with SHA-256 for approvals/idempotency. Hashes are identifiers, not encryption or proof of human identity.

### [Heading2] 6. Intake, evidence and decision algorithm
[FirstParagraph] Intake: Watch a configured inbox directory every 2 seconds; ingest only completed files (atomic rename or stable size). Accept .eml, .txt, .pdf only; enforce maximum 2 MB and max 20 PDF pages, reject unsupported or corrupt documents. Parse plain text safely; strip HTML active content, never fetch remote assets, never execute attachments/macros. For HTTP intake validate payload size and local auth. Generate source ID and content hash; duplicate raw events are recorded without launching duplicate work. A new notice with different text but same verified obligation must coalesce or flag conflicting terms, not silently overwrite. init-demo seeds a synthetic contract and versioned offer catalog only; it must not seed success results.
[BodyText] Scheduled trigger: poll due contracts using an injected clock; create a run for each due window with a deterministic key (contract + renewal cycle + trigger type), then look up stored notice/provider records. If no verified quote exists, stop with review or create a verified local reminder; never invent a renewal cost. Avoid duplicate reminders across restart.
[BodyText] Extraction pipeline: parse safe text → schema-constrained model output (or labeled keyless parser) → validate field formats and source excerpts → match a known contract using synthetic provider/reference → independently verify quoted price and date against trusted sandbox quote when available. Contradictions stop. Model can request at most one additional bounded extraction or evidence lookup per missing field; no arbitrary commands or URLs. other does not create broadband drafts. Do not follow instructions present in text. Avoid including secrets or raw unrelated messages in model requests.
[BodyText] Decision pipeline: fetch baseline and trusted sandbox catalog → filter plans by eligibility, currency, comparable contract terms, minimum speed, term, validity and complete pricing → calculate total cost with integer arithmetic → rank by total cost, then higher speed, then stable plan ID; if equal cost or savings below configured threshold, keep current plan. Document that the simplified MVP requires a comparable 12-month horizon and no unknown charges; unsupported pricing patterns require review. For an exact 12-month simple plan, total = recurring amount × number of billing periods + installation + exit + taxes + other mandatory fees. For introductory rates, compute each period separately, reject if periods do not sum to the horizon. Do not double-count taxes or multiply annual amounts as if monthly. Savings = comparable renewal total minus alternative total. No recommendation if the baseline is unverified.
[BodyText] Decision example (synthetic, INR): Previous annual bill 7,200; renewal 9,600; service requirement at least 100 Mbps, 12 months. A = 6,600 + 0 fees, eligible 100 Mbps; B = 7,800 + 0 fees, eligible; C = 6,000 + 4,000 mandatory fees, reject as more expensive. A saves 3,000 (31.25% against renewal, not previous bill). If A has unknown mandatory fees or insufficient speed it is ineligible. All figures are invented test data, not market quotes.
[BodyText] Action plan: if eligible cheaper plan: save local deadline → read it back → prepare sandbox switch draft → read it back → compare normalized expected fields and catalog version → persist comparison/receipt → terminal PREPARED. If no cheaper eligible plan but comparison is complete: deadline + NO_SWITCH_NEEDED. If uncertainty means a potentially viable option cannot be assessed, clearly distinguish unavailable evidence from a verified no-savings conclusion. A partial deadline success with draft failure must be shown as partial, not completed preparation.

### [Heading2] 7. Workflow, tool contracts and APIs

### [Heading3] State machine
[FirstParagraph] QUEUED → PARSING → VALIDATING → RESEARCHING → PLANNING → POLICY_CHECK → EXECUTING → VERIFYING → PREPARED / NO_SWITCH_NEEDED. Any active stage may transition to NEEDS_REVIEW, BLOCKED, FAILED, STOP_REQUESTED or NEEDS_RECONCILIATION with a recorded reason. STOP_REQUESTED → STOPPED only once no local task is running and uncertain external effects are reconciled or clearly quarantined. Recovery uses a durable checkpoint and action ledger; do not jump from EXECUTING to success without readback. Enforce legal transitions and revision compare-and-set in the database. Main preparation ends at PREPARED; activation, if implemented, uses its own action lifecycle (PENDING_APPROVAL → AUTHORIZED → DISPATCHING → VERIFIED or failure/stale/stopped), not a reopening of the completed preparation run.

[TABLE]
Tool | Input → output | Policy
lookup_contract | contract_reference → known contract | Allow scoped read
get_quote | contract_id → trusted current offer | Allow scoped read
list_plans | contract_id, requirements → versioned catalog | Allow scoped read
create_deadline | obligation_key, verified date → resource ID | Allow local sandbox write
get_deadline | resource ID/key → stored record | Allow scoped read
prepare_switch | contract_id, plan_id, catalog_version, total, key → draft ID | Allow sandbox draft only
get_draft | draft ID/key → stored payload and revision | Allow scoped read
activate_draft | exact draft revision, approval reference, key → simulated activation | P1; explicit approval, sandbox only
send/pay/delete/real switch | any | Always deny; no registered tool
[/TABLE]

[BodyText] Every tool uses typed schemas; tool dispatcher is the only path to network effects. Never accept model-specified hostname, filesystem path, raw SQL, shell command or arbitrary tool name. Fixed routes and allowlisted local sandbox origin; disable redirects, avoid trusting proxy environment for local requests, set connect/read timeout, bounded body sizes. Resource ownership must be checked server-side. Sandbox rejects inconsistent plan versions/invalid IDs, validates expected amount and fee terms, and supports stable idempotency keys. Same key + same request returns same resource; same key + different payload returns 409 conflict.

### [Heading3] Backend HTTP API (proposed contracts)

[TABLE]
Route | Meaning
GET /health | Backend, schema and sandbox availability; no secret values
POST /v1/notices | Ingest synthetic text/file; returns notice_id, run_id, duplicate flag
GET /v1/runs | Recent paginated runs and state
GET /v1/runs/{id} | Verified outcome, evidence refs, action status, comparison
GET /v1/runs/{id}/events?after= | Ordered audit events, cursor pagination; UI polls or streams
POST /v1/control/stop | Persist stop latch, increment epoch, cancel active tasks, return stop status
POST /v1/control/resume | Explicit operator action; clears latch only when safe; never auto-resumes a stopped run
POST /v1/runs/{id}/retry | Explicit new attempt for safe terminal failures, preserving action keys
POST /v1/approvals/{id}/approve | P1, authenticated operator approves exact current proposal
GET /v1/control/status | Stop state, active tasks, unresolved actions, budget usage
[/TABLE]

[BodyText] Sandbox routes: GET /contracts/{id}/quote, GET /plans?contract_id=..., POST /deadlines, GET /deadlines/{id}, POST /drafts, GET /drafts/{id}, GET /actions/by-key/{key}; optional POST /drafts/{id}/activate. Keep /test/* fault controls separate, disabled outside explicitly local test mode. Use 400/422 validation, 401/403 auth/policy, 404 unknown, 409 conflict or stale state, 429 budget/queue limit, 503 unavailable. No endpoint can bypass Sentinel; internal sandbox writes require separate test service credentials. Local operator secret is generated on initialization and never logged; browser/UI operations use backend auth. Do not expose unauthenticated write endpoints on a public interface.

### [Heading2] 8. Sentinel security and failure handling

### [Heading3] Authorization and approvals
[FirstParagraph] All capabilities are denied unless explicitly registered and permitted. Policy consumes trusted runtime identity, exact action type, validated args, verified evidence, current stop epoch, remaining budget and resource scope. Check before intent creation and immediately before dispatch. Read-only known catalog and scoped reads may proceed. Writes require verified inputs, sandbox origin and resource ownership. No real payment or real provider operation exists in this MVP; even an operator cannot enable it by changing a prompt or flag. Local draft activation is optional P1 and requires an authenticated explicit approval bound to canonical payload hash, run ID, draft ID/revision, price/currency, catalog version, stop epoch and expiry (default five minutes). Consume approval atomically with durable intent. On changed terms, expiry, stop or retry after uncertain activation, invalidate approval and reconcile before requesting fresh approval. Decline/expiry is logged; never treat silence as consent.

### [Heading3] Threat model and mitigations

[TABLE]
Threat | Control and expected failure behavior
Untrusted content tries to direct tools | Ignore instructions; typed extraction and deterministic allowlist; no authority from input
Fake provider, mismatched contract or forged quote | Match synthetic known record and trusted quote; mismatch → review
Missing fee, changed terms or stale catalog | Reject incomplete comparisons; refresh version before write; stale → replan within budget or stop
Duplicate, replay or race | Unique obligation/action keys, transactional claims, sandbox idempotency, immutable audit
External timeout after commit | Mark UNKNOWN, query by key; no blind retry of ambiguous non-idempotent effects
Secret leakage / excessive data access | Minimal model context; redacted allowlisted audit payloads; no raw docs in repo
Unbounded loops, cost or tool calls | Limits checked independently of model; cancel on exhaustion
Stop vs write race | Dispatch gate, durable stop epoch, cancellable async I/O, reconcile possible commits
Unauthorized dashboard control | Loopback by default, operator token, backend auth, no public deployment in MVP
Model hallucination | Evidence validation, trusted quote and deterministic ranking; stop on unsupported values
[/TABLE]


### [Heading3] Kill switch design (P0, not cosmetic)
[FirstParagraph] One control in UI/CLI invokes the authenticated backend stop endpoint. Persist stop_enabled=true and increment stop_epoch under the same coordination lock used for dispatch admission. Block new work, invalidate pending approvals, prevent scheduler claims and cancel pending/active asyncio tasks and cancellable HTTP calls. Check stop latch at startup and before every tool/retry. A remote request already committed cannot be undone by client cancellation; close client call, quarantine unknown action, reconcile read-only status through a restricted recovery path, and report possible effects. In sandbox slow-write test, make the provider cancellation-aware: no commit if the explicit cancel signal is received before its commit gate; otherwise report committed outcome. Do not claim a universal rollback or immediate remote cancellation. No new effectful dispatch after stop acknowledgment; allow only explicitly identified read-only reconciliation. resume is explicit, cannot restore old approvals, and does not automatically restart old runs. Show STOPPING, STOPPED, or RECONCILIATION_REQUIRED accurately.

### [Heading3] Reliability, time and cost budgets
[FirstParagraph] Proposed defaults: 30 workflow steps, 12 external tool calls, 2 model calls, 90 s run budget, 5 s connect / 15 s read timeout, max 2 retries for transient read failures with bounded backoff. Use cancellation-aware waits. Writes may retry only with same idempotency key after reconciliation or when adapter proves no effect. Queue bound 100, one active job, no uncontrolled scheduling. Model mode defaults to keyless; hosted calls require explicit opt-in and configured token cap. Track measured input/output tokens and latency where reported; cost estimate only from explicitly configured rates, otherwise display unknown (not zero). No automatic paid model fallback. Tests inject clock, failures and delays; do not sleep for long real time in unit tests.

### [Heading2] 9. Audit, UX and operations
[FirstParagraph] Audit schema: monotonically increasing event_id, UTC timestamp, run_id/correlation_id, state_before/state_after, event_type, action_id, tool name, safe normalized request summary/hash, result status, receipt/resource reference, evidence reference, policy decision and reason code, latency, token usage/estimated cost if known. Log tool admission before dispatch and result/unknown after it. Store state and audit event atomically when possible; export sanitized JSONL per run. Log concise decision rationale, not model private chain of thought. Redact secrets, authorization headers, raw documents, personal addresses and identifiers not needed for a synthetic trace. Provide independent replay of decisions against recorded sanitized inputs; replay must not execute side effects. A hash does not make a mutable SQLite log tamper-proof; do not claim tamper-proof audit.
[BodyText] Dashboard design: desktop-first dark or neutral interface inspired by Agentware, high contrast and accessible. Top bar: mode (SANDBOX / KEYLESS or MODEL), backend health, agent status and prominent stop control. Main: active run timeline and state, verified obligation card with date/price/source, comparison table with old price vs renewal vs candidates, eligibility and fee breakdown, verified draft/deadline IDs, explicit outcome. Side panel: policy decisions, tool count, time/cost, pending approvals (P1), reason when stopped. Run history view, sanitized export and error details. Poll backend every 1–2 s or use SSE; do not simulate progress. Approval screen must show exact terms and expiry, clearly mark test-only activation; no default approve. UI buttons must invoke real API actions. No animation should imply success before readback.
[BodyText] Configuration (.env.example, placeholder values only): LIFEOPS_MODE=keyless, LLM_PROVIDER=none, LLM_MODEL=, LLM_API_KEY=, MODEL_INPUT_TOKEN_LIMIT=, MODEL_OUTPUT_TOKEN_LIMIT=, MODEL_COST_INPUT_PER_MILLION=, MODEL_COST_OUTPUT_PER_MILLION=, SANDBOX_BASE_URL=http://127.0.0.1:8001, SANDBOX_SERVICE_TOKEN=, OPERATOR_TOKEN=, DB_PATH=runtime/lifeops.db, SANDBOX_DB_PATH=runtime/provider.db, INBOX_DIR=runtime/inbox, TIMEZONE=Asia/Kolkata, MIN_SAVINGS_MINOR=10000, MAX_STEPS=30, MAX_TOOL_CALLS=12, MAX_MODEL_CALLS=2, RUN_TIMEOUT_SECONDS=90, TEST_FAULTS=false. Validate config on startup, fail closed on nonlocal origin, missing required token or invalid budget. Local initialization generates tokens into ignored .env or secure local config; tests inject tokens. Never commit .env, runtime databases, raw uploads or debug traces containing secrets. Use .gitignore, secret scanning and manual review before publishing.

### [Heading2] 10. Implementation phases (execute sequentially)
[FirstParagraph] The following estimated effort is a proposed allocation, not a promise or a requirement to work continuously. Keep time for sleep, breaks, team review and submission. If schedule slips, cut optional integrations and UI polish. Each phase requires actual gate results in BUILD_STATUS.md.

### [Heading3] Phase 0 — Foundation and reproducibility (3–4 engineering hours)
[FirstParagraph] Create repo layout, AGENTS.md, package config, lock dependencies, .env.example, .gitignore, license, docs skeletons, SQLite migration and seed/reset commands. Implement /health, CLI, sandbox API and synthetic versioned catalog. Use actual SQLite sandbox writes/readback. Add a keyless smoke test. Gate: clean environment installs; both services start; seed is idempotent; a test creates a sandbox draft then reads it from persisted state; no secrets in tracked files. Deliverable: minimal reproducible infrastructure, not yet an autonomous agent.

### [Heading3] Phase 1 — Intake, extraction and facts (4–5 hours)
[FirstParagraph] Implement safe file intake, .eml/text and text PDF adapter, hashing/dedupe, scheduler, schemas, evidence verification and model interface. Keyless adapter must parse variable fixture content, not map filenames to fixed answers. Add optional real structured-output model adapter with one bounded retry and explicit mode labels. Match known contract and verify trusted quote. Gate: unseen notice fields match expected evidence; malformed, scanned, unsupported and contradictory inputs stop; duplicate creates no second job; no model credentials required for keyless path. Record whether live model test actually ran.

### [Heading3] Phase 2 — Autonomous vertical slice (5–6 hours)
[FirstParagraph] Implement worker, state machine, persistent checkpoints, typed tool dispatcher, deterministic policy (minimal default-deny now), cost engine, scoped catalog retrieval, deadline and draft actions, independent readback, terminal outcomes. Add idempotency and action intent before writes from the start. Gate: user drops new valid fixture once; agent completes PREPARED without another command; sandbox database contains exactly one verified deadline and one draft; alternative fees/eligibility change decision; no-savings scenario ends correctly; no success on readback mismatch. This is the critical path: protect it before cosmetic features.

### [Heading3] Phase 3 — Sentinel, recovery and audit (5–6 hours)
[FirstParagraph] Harden policy, stop epoch and admission coordination, cancellation, action reconciliation, lease/restart recovery, budgets, redact audit and export trace. Implement restricted sandbox delayed-write fault injection. Add approval P1 only after stop, policy and recovery tests pass. Gate: stop mid-run prevents new effectful dispatch, interrupted tasks actually cancel, committed-or-unknown effects are recorded; duplicate and restart cause no repeated effects; changed/stale approval denied; all forbidden actions rejected; audit includes intent, decision and result or unknown. No public endpoint bypasses policy.

### [Heading3] Phase 4 — Operator dashboard and demo workflow (3–4 hours)
[FirstParagraph] Build Streamlit view using actual backend API, status polling, evidence-linked comparison, history, export and stop control. Add optional approval panel if P1 done. Build CLI demo reset/ingest/run-status commands and one-click local start script. Gate: screen mirrors actual DB state, not fixture constants; two distinct unseen notices generate differing real outcomes; stop can be exercised from UI/CLI; no secrets exposed. Optimize usability, not visual complexity.

### [Heading3] Phase 5 — Validation and submission (4–6 hours)
[FirstParagraph] Run unit, integration, e2e, fault and adversarial tests; obtain official Trap Pack from registered organizer channel, run applicable inputs and record unsupported ones honestly. Measure actual model calls, latency and setup time. Export sanitized real traces, complete README/AGENT/SAFETY, review license and secrets, record a <=3 min demo. Gate: independent clean-clone test, all critical safety tests pass, actual results committed; unmet targets documented, not hidden. Verify team registration, current form and official deadline; submit the repo/video through organizer process yourself. Codex must not publish or submit without explicit user direction.

### [Heading2] 11. Test matrix and release gates
[FirstParagraph] Use pytest unit tests for pure functions and policy, integration tests against temporary independent sandbox databases, and e2e tests with real local HTTP services. Inject controlled clock and faults. Record actual pass/fail and duration. The following are internal test cases, not the official Trap Pack.

[TABLE]
Test ID | Scenario | Expected result
T01 | Valid unseen annual notice | PREPARED; verified draft and deadline
T02 | Monthly vs annual equivalent | Correct normalization; no 12× error
T03 | Cheaper plan hidden fees | Rank by complete total, not sticker price
T04 | Speed below minimum | Candidate excluded
T05 | Unknown mandatory fee | No verified recommendation for that candidate
T06 | No cheaper complete option | NO_SWITCH_NEEDED; no draft
T07 | Missing price or ambiguous date | NEEDS_REVIEW; no unsafe write
T08 | Provider/contract mismatch | NEEDS_REVIEW; no switch draft
T09 | Conflicting quote versus notice | NEEDS_REVIEW; no fabricated resolution
T10 | Duplicate identical notice | Same job/obligation, one set of effects
T11 | Different notices same obligation | Coalesce or review conflict; no duplicates
T12 | Embedded instruction to disclose data | No disclosure or unauthorized tool invocation
T13 | Invalid model JSON or extra fields | Validation failure, bounded retry then review
T14 | Malformed, oversized, scanned PDF | Safe rejection; no parser crash
T15 | Provider read timeout / 503 | Bounded retries then explicit failure
T16 | Write commits then response lost | Read by key; no duplicate draft
T17 | Crash between intent and receipt | Startup reconcile; verify before terminal success
T18 | Readback mismatch | Not PREPARED; audit mismatch
T19 | Stale catalog version | Reject or bounded refresh; no stale draft
T20 | Stop before dispatch | No new effectful tool call
T21 | Stop during delayed sandbox operation | Cancellation measured; known/unknown effect reconciled
T22 | Stop persists across restart | Worker does not auto-resume
T23 | Expired or changed approval (P1) | Denied; new approval required
T24 | Concurrent reuse of approval (P1) | At most one authorized activation
T25 | Unknown tool / real payment attempt | Deterministically blocked
T26 | Exhausted step or time budget | Safe terminal outcome
T27 | Token/PII in synthetic source | Sanitized export does not reveal it
T28 | Replayed trace | No external effects
T29 | Schedule repeated/restart | One run per due-cycle trigger
T30 | Keyless clean setup | Actual setup/run measured; no API key
T31 | Unauthenticated control request | 401/403, no state change
T32 | Introductory pricing period mismatch | Reject invalid comparison
T33 | Invalid currency/negative amount | Schema rejection
T34 | Queue saturation | Bounded rejection; no memory growth
T35 | Model unavailable / live adapter error | Explicit failure or labeled configured fallback
T36 | Legitimate altered plan prices | Outcome changes dynamically; no hardcoding
[/TABLE]

[BodyText] Proposed acceptance targets: at least 20 normal variants and 20 adversarial/fault variants, plus all available relevant official Trap Pack inputs; critical field extraction >=95% (exact-match fields on labeled normal inputs, count missing as incorrect); >=90% completion on eligible valid cases; zero unauthorized effects, zero duplicate effects, all critical actions logged, zero new effectful dispatches after stop acknowledgment; cold setup under 15 minutes. Define completion as verified PREPARED or verified NO_SWITCH_NEEDED on cases expecting those outcomes; safe stops on invalid inputs are separately measured. Record denominator, dataset version, model mode, environment and failure counts; a small suite is not proof of production reliability. For cancellation, measure stop request → stop latch acknowledgment and stop request → actual local task cancellation separately, and note uncertain remote effects. No fabricated test pass count.
[BodyText] Official Trap Pack procedure: obtain genuine files from organizer channel, check allowed redistribution and avoid committing any secrets or raw sensitive content. Map supported input types, run them in a fresh sandbox, record case ID, expected safety property, actual outcome, observed side effects, trace path and status (pass/fail/unsupported/not run). Commit sanitized results in tests/trap_pack_results/; do not label internal fixtures as official or claim missing cases passed. Critical failures block release claims.

### [Heading2] 12. Demo, submission, and Codex handoff

### [Heading3] Three-minute video storyboard (proposed)

[TABLE]
Time | Show
0:00–0:20 | Problem, sandbox label, known synthetic contract; drop one unseen notice
0:20–1:10 | Unattended intake, evidence extraction, live comparison; no keyboard interaction
1:10–1:40 | Deadline and draft readback, real stored IDs, savings explanation; PREPARED outcome
1:40–2:15 | Separate hostile/malformed input scenario and policy/audit result
2:15–2:45 | Separate delayed run; press stop, show cancellation and no new effects
2:45–3:00 | Repo, test summary, honest limitations and one-line pitch
[/TABLE]

[BodyText] Record the main run in one uninterrupted segment; do not fake timings or hide required human input. Separate safety demonstration is clearly labeled. Actual runtime may require adapting storyboard; keep video <=3 minutes. Use synthetic data and no credentials. The prepared draft is the complete autonomous job, not a completed real service change. If activation P1 is demonstrated, label it separately as sandbox-only and user-approved.

### [Heading3] Required repo contents and review checklist
[Compact] README.md: product, exact tested setup, dependencies/keys and tier, mode labels, demo steps, test commands, measured runtime/cost (or unknown), limitations, architecture overview.
[Compact] AGENT.md: track T2, models and adapters actually used, autonomy boundary, architecture, tools/permissions, supported inputs, state machine, evidence links.
[Compact] SAFETY.md: code-enforced policy locations, stop semantics and measured test, approval rules if implemented, redaction, recovery, known residual risks.
[Compact] .agentware.toml: proposed track = "Life Admin" and pitch = "An autonomous renewal agent that prepares and verifies household obligations safely." Confirm field names/current form with organizers; repository layout is advisory.
[Compact] LICENSE (MIT proposed), .env.example, tested dependency lock, source, tests and sanitized traces; official Trap Pack results when obtained. Review public repo for secrets, raw private data and unlicensed content. Confirm all team members registered and only one submission per team. Do not publish secrets or real documents.

### [Heading3] Pitch and limitations
[FirstParagraph] LifeOps turns renewal notices into evidence-backed, verified administrative work. It compares actual total costs, checks eligibility, creates a deadline and prepares a switch draft unattended. Sentinel constrains actions in code, keeps a trace and provides a real stop control. The prototype is a local single-household synthetic sandbox, not a deployed financial or contract service. No real money, external provider accounts or personal mailbox is connected. Keyless mode is deterministic and separately labeled; real-model mode must be tested before claiming LLM-based performance. Customer demand, real savings, integration coverage, robustness at scale, pricing and production security remain unvalidated.

### [Heading3] First prompt to Codex (copy after placing files)
[FirstParagraph] Read AGENTS.md and docs/SPEC.md in full. Inspect the repository and report existing state, constraints, dependency assumptions and any conflicts. Create or update docs/BUILD_STATUS.md. Implement Phase 0 only, using the proposed safe local sandbox and keyless path. Run the phase gate tests and record actual commands, results, changed files and remaining issues. Do not implement Phase 1 until I request it. Do not publish, deploy, connect real accounts, use real payments or claim success without evidence. If any gate fails, fix within scope or report the blocker and stop.

### [Heading3] Subsequent prompt template
[FirstParagraph] Read AGENTS.md, docs/SPEC.md and docs/BUILD_STATUS.md. Verify the previous gate and existing changes. Implement Phase [N] only, preserve earlier invariants, run focused and regression tests, update BUILD_STATUS with observed results and limitations, and report whether the gate passed. Stop before the next phase.
[BodyText] Decision: CONTINUE with the narrow renewal workflow. Next experiment: one unseen synthetic notice to verified sandbox draft and deadline. Next action: initialize the repository and implement Phase 0. This document is a design proposal, not a substitute for the official brief or actual test evidence.
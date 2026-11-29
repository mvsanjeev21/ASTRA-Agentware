# DECISIONS.md

## D001 - Python interpreter

The canonical spec proposes Python 3.12. Only Python 3.14.5 is installed on this machine via `py`; the bare `python` command is a Windows Store stub. Phase 0 uses `py`/the 3.14 interpreter and pins tested dependency versions in `requirements.lock`. Revisit if 3.12 becomes available and a clean-clone test requires it.

## D002 - AGENTS.md source

The spec says to create `AGENTS.md` from a companion file, but the companion was not supplied. A provisional `AGENTS.md` was reconstructed from `docs/SPEC.md` section 0. Replace it if the companion is later provided.

## D003 - Git availability

No `git` executable is available in the current environment, so no commit hash can be recorded for Phases 0 through 5. `docs/BUILD_STATUS.md` records file-level diffs instead. Git must be installed before submission because the hackathon requires a public repository and a steady commit history.

## D004 - Phase 0 write scope

Phase 0 implements deadline and draft writes in the sandbox because the phase gate requires a real persisted draft readback. It does not implement orchestration, policy authorization, activation, or any model-driven tool call.

## D005 - Token enforcement

The sandbox write token is generated locally into gitignored `.env`. Tests inject their own token through environment variables. Missing token configuration fails closed for write endpoints in deployed use; tests always configure one explicitly.

## D006 - Phase 1 keyless default with explicit model adapter

Phase 1 defaults to deterministic, keyless extraction. The optional hosted-model adapter is inert unless `LIFEOPS_MODE=model`, `LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY`, and a matching `LLM_ALLOWED_HOSTS` entry are all present. It is injected with an `httpx.Client` in tests; no live provider call or provider account is used. Model output is validated into typed facts and never receives tool access or authority to queue a run by itself.

## D007 - PDF parsing dependency

`pymupdf==1.28.2` is pinned to support text-layer PDF extraction locally. Scanned/image-only PDFs are rejected instead of introducing OCR or external services. The initial `fitz` alias import produced a deprecation warning, so source and tests import `pymupdf` directly.

## D008 - Narrow trusted verification

Phase 1 verification targets the synthetic renewal notice and the seeded `DEMO-BB-2026-001` contract/quote pair. Conflicting, unrecognized, or unverifiable facts produce `NEEDS_REVIEW` and no run. This intentionally fails closed until later phases define broader policy behavior.

## D009 - Phase 2 minimal policy boundary

Phase 2 policy is intentionally a small explicit allowlist, not the full Sentinel engine. It authorizes only the seven typed sandbox routes used by the orchestrator and denies every other action by default. Writes additionally require verified facts, a loopback sandbox origin, and a resource scope. Steps and tool calls have conservative per-run budgets. Stop, approval, and reconciliation states are deferred to Phase 3.

## D010 - Action intent before effects

Before any sandbox write, the orchestrator persists an action row with a canonical payload SHA-256 and idempotency key, then re-checks policy immediately before dispatch. Replays find a matching `VERIFIED` intent and verify the stored resource instead of issuing a second write. Conflicting keys, ambiguous by-key responses, or readback mismatches halt in `NEEDS_REVIEW`; they are never reported as successful preparation.

## D011 - Complete-cost comparison horizon

Offers are compared over the contract's 12-month term in integer paise. Recurring charges, introductory periods, installation, exit fees, taxes, and other fees are included; billing periods must divide the horizon cleanly or the plan is rejected as unsupported. Eligibility, speed, term, catalog version, provider, and offer validity are checked first. An unverified or incomplete cheaper option produces `NEEDS_REVIEW` rather than a guessed decision.

## D012 - Single-process stop coordinator

Phase 3 uses one in-process `ControlCoordinator` for the loopback backend. The durable stop latch and incrementing epoch live in SQLite; the in-memory task registry only handles cancellation for the current process. This is enough for the local sandbox gate and avoids pretending to have distributed consensus. Restart safety comes from reading the latch and recovery state, not from in-memory continuity.

## D013 - Exact approval binding

An approval binds run ID, draft ID, draft revision, catalog version, total minor units, currency, expiry, and stop epoch into one hashed term set. Consumption is atomic and one-shot. Changed terms, expiry, decline, reuse, or a stop epoch change are denied; stop is checked before approval state so an operator stop always wins.

## D014 - Read-only recovery before terminal claims

Startup and operator recovery inspect durable action rows and sandbox readback before changing run state. Unresolved dispatched writes are recorded as `tool.unknown`, reconciled by resource/by-key readback, and only then marked `STOPPED` or another terminal outcome. Recovery never issues a new effectful write.

## D015 - Local sandbox fault injection and activation

`TEST_FAULTS=true` enables a delayed pre-commit cancellation gate in the loopback sandbox, protected by `X-Operator-Token`. Activation is a sandbox-only effect protected by the same operator token, the local sandbox write token, one consumed approval, and readback. No real provider, payment, message, email, or browser action is introduced.

## D016 - Zero-dependency operator dashboard

Phase 4 uses a server-rendered HTML page served by the existing FastAPI backend instead of installing Streamlit. The spec lists Streamlit in a *proposed* stack and allows implementation deviations, while this machine reached 0 bytes free during the Streamlit install. The page polls the real backend every 1500 ms, and a server-side `/v1/dashboard/{run_id}` endpoint assembles the obligation, comparison, timeline, control, and approval views from durable SQLite state and redacted audit events. No fixture constants, tokens, or simulated progress are embedded in the page. Only the disposable pip HTTP cache was purged to recover disk space; no repository file was removed.

## D017 - Operator token handling in the UI

The local dashboard keeps the operator token in a browser password field and sends it only as an `X-Operator-Token` request header. It is never written into HTML, logs, exports, or durable state. The start scripts bind both services to `127.0.0.1` and print where to read the gitignored `.env` without printing the token itself. This is a local loopback control surface, not a production authentication system.

## D018 - Local-only Phase 5 validation

Phase 5 is split into local validation and external handoff. `scripts/validate_release.py` runs 20 synthetic normal notices and 24 internal adversarial/fault checks in isolated temporary SQLite databases with an in-process loopback sandbox app. It writes measured results and a sanitized real trace to `tests/phase5_results/`. The official Trap Pack files were not supplied and no organizer channel was accessed, so `tests/trap_pack_results/status.json` records `not_run` with zero cases. The clean clone, video, registration/form/deadline verification and submission are explicitly not performed by Codex.

## D019 - Negative money token handling

The initial validation run showed that the keyless extractor could turn `₹-9,600.00` into `960000` because the money regex started at the digit after the minus sign. Negative amounts are now rejected both at token parsing and candidate collection, and a focused regression test proves the amount stays missing with a `total_amount_not_found` conflict. This was a real defect found by validation, not a test-only expectation change.

## D020 - Proposed agentware metadata

`.agentware.toml` contains the spec's proposed `track` and `pitch` values as plain metadata. The current form field names were not verified through an organizer channel, so this file is a local handoff artifact rather than a claim that the submission form accepts it as-is.

## D021 - Local manifest and checklist instead of submission claims

`scripts/submission_manifest.py` writes SHA-256 hashes for the intended local tree while excluding virtualenvs, caches, runtime databases, raw traces, `.env` variants and the manifest itself. `docs/SUBMISSION_CHECKLIST.md` separates completed local work from external steps that were not performed. Neither artifact is a git commit, clean-clone result, Trap Pack result, video, registration check, or submission; the manifest says so explicitly and external actions require separate user authorization.

## D022 - Groq-compatible model configuration

The hosted-model adapter is deliberately provider-agnostic and targets an OpenAI-compatible `/v1/chat/completions` endpoint. For Groq, the non-secret `.env` values are `LIFEOPS_MODE=model`, `LLM_PROVIDER=groq`, `LLM_BASE_URL=https://api.groq.com/openai`, `LLM_MODEL=openai/gpt-oss-120b`, and `LLM_ALLOWED_HOSTS=api.groq.com`; the API key is left for the operator to paste locally into gitignored `.env`. A key pasted into chat is treated as exposed and must be rotated. No real provider call was made by the agent, and the AI adapter remains limited to typed fact extraction with no tool authority.

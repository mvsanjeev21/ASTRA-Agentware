# LifeOps

Autonomous household renewal and obligation agent for Agentware 2026, Track 2: **Life Admin**.

**Current status:** Phases 0, 1, 2, 3, and 4 are complete and their gates passed. Phase 5 local validation passed, but the external submission gate is pending because no official Trap Pack, clean clone, video, organizer verification, or submission was performed. The agent parses a local notice, verifies it against seeded trusted data, autonomously prepares a local sandbox deadline and switch draft with independent readback, and supports operator stop/cancel/recovery, exact-term approvals, one-shot sandbox activation, redacted audit export, a live operator dashboard, and a measured local validation harness. It still performs no real provider, payment, or messaging action. See `docs/BUILD_STATUS.md` for actual commands and results.

## What is implemented now

- Safe bounded parsing of `.txt`, `.eml`, and text-layer `.pdf` inputs
- Keyless deterministic extraction with typed facts and source-backed evidence
- Trusted verification against the seeded contract and sandbox quote
- Prompt-injection content treated as data, never as instructions
- Content dedupe, durable `QUEUED` run creation, and a due-date scheduler
- Single-run background worker with a legal, revision-checked state machine and persistent checkpoints
- Default-deny, typed tool policy with loopback-only sandbox dispatch
- Integer-minor complete-cost ranking with eligibility, speed, term, fees, and offer-validity checks
- Sandbox deadline and draft preparation with action intents, idempotency, and independent readback
- Terminal outcomes: `PREPARED`, `NO_SWITCH_NEEDED`, `NEEDS_REVIEW`, `BLOCKED`, `NEEDS_RECONCILIATION`, `STOPPED`, and `FAILED`
- Operator stop latch with cancellation, stop-epoch admission checks, and safe resume
- Read-only restart recovery that records unknown effects before any terminal claim
- Exact-term, TTL-bound, stop-epoch-bound approvals and one-shot sandbox activation
- Allowlisted, redacted audit events with JSONL export
- Operator-token-protected control, audit, approval, and activation endpoints
- Backend endpoints for intake, readback, run detail, due checks, control, audit, approvals, activations, and the operator view
- A zero-dependency operator dashboard at `http://127.0.0.1:8000/ui` with 1.5 s polling, evidence-linked obligation/comparison cards, run timeline, stop/resume, sanitized JSONL export, and an explicit test-only approval panel
- `demo reset`, `demo ingest`, and `demo run-status` CLI commands plus one-click loopback start scripts
- `ingest`, `ingest --run`, `run-once`, `check-due`, `status`, `stop`, `resume`, `events`, `export`, `approval`, `activate`, and `demo` CLI commands
- Keyless default: no model, browser, or external provider required at runtime
- A local release-validation harness with 20 synthetic normal variants, 24 adversarial/fault cases, measured setup/runtime, and sanitized real trace export

Explicit hosted-model extraction remains optional and tool-less. All sandbox effects stay local. Official Trap Pack handling, clean-clone verification, demo recording and submission are **not performed**; `tests/trap_pack_results/status.json` records the honest `not_run` state. The dashboard uses server-rendered HTML instead of the spec's proposed Streamlit stack; the deviation is recorded in `docs/DECISIONS.md`.

## Setup

Windows:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe -m lifeops.cli init-demo
```

POSIX:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m lifeops.cli init-demo
```

`init-demo` is safe to repeat. It does not overwrite or reset existing databases. To clear local state explicitly:

```powershell
.\.venv\Scripts\python.exe -m lifeops.cli reset-demo --yes
```

## One-click local demo

Windows:

```powershell
.\scripts\start_local.ps1
```

POSIX:

```bash
bash scripts/start_local.sh
```

Each script initializes local state, starts both loopback services, and prints the operator view URL. It does **not** print tokens: read `OPERATOR_TOKEN` from the gitignored `.env` and paste it into the dashboard password field. Both services bind to `127.0.0.1` only. Stop the processes with the printed PIDs (Windows) or the PID files under `runtime/` (POSIX).

## Try the local flow

```powershell
.\.venv\Scripts\python.exe -m lifeops.cli ingest fixtures/normal/renewal_notice.txt --source-id demo-notice-001
.\.venv\Scripts\python.exe -m lifeops.cli ingest fixtures/adversarial/prompt_injection.eml --source-id demo-adversarial-001
.\.venv\Scripts\python.exe -m lifeops.cli run-once
.\.venv\Scripts\python.exe -m lifeops.cli check-due
```

The normal notice should report `Intake status: VERIFIED` with a `run_...` ID. `run-once` should finish it with `cheaper_complete_plan`, selecting `BB-100-12M`. The adversarial message should report `NEEDS_REVIEW` with no run. `check-due` reports only newly created due runs; with the seeded renewal date of 2026-12-15 it will create none until that date is reached.

To ingest and execute in one CLI command, add `--run` to `ingest`. When the backend service is running, dropping a valid `.txt`, `.eml`, or text `.pdf` into `runtime/inbox` is enough: the background worker ingests it on one poll and executes the queued run in the same loop iteration.

### Operator controls

```powershell
.\.venv\Scripts\python.exe -m lifeops.cli status
.\.venv\Scripts\python.exe -m lifeops.cli stop --reason "local check"
.\.venv\Scripts\python.exe -m lifeops.cli resume
.\.venv\Scripts\python.exe -m lifeops.cli events RUN_ID
.\.venv\Scripts\python.exe -m lifeops.cli export RUN_ID
```

Approvals and activation are local sandbox-only and require an operator token:

```powershell
.\.venv\Scripts\python.exe -m lifeops.cli approval create --run-id RUN_ID --draft-id DRAFT_ID --draft-revision 1 --catalog-version demo-v1 --total-minor 660000
.\.venv\Scripts\python.exe -m lifeops.cli approval approve APPROVAL_ID
.\.venv\Scripts\python.exe -m lifeops.cli activate --run-id RUN_ID --draft-id DRAFT_ID --approval-ref APPROVAL_REF
```

The demo equivalents are:

```powershell
.\.venv\Scripts\python.exe -m lifeops.cli demo reset --yes
.\.venv\Scripts\python.exe -m lifeops.cli demo ingest fixtures/normal/renewal_notice.txt --run
.\.venv\Scripts\python.exe -m lifeops.cli demo run-status --run-id RUN_ID
```

The exact CLI option names should be checked with `--help`; the backend API shapes are listed above.

## Run the two services

Each service should run in its own terminal.

```powershell
.\.venv\Scripts\python.exe -m uvicorn sandbox.api:app --host 127.0.0.1 --port 8001
.\.venv\Scripts\python.exe -m uvicorn lifeops.api:app --host 127.0.0.1 --port 8000
```

Health checks:

```powershell
Invoke-RestMethod http://127.0.0.1:8001/health
Invoke-RestMethod http://127.0.0.1:8000/health
```

The backend health endpoint never returns token values.

### Backend endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/ui` | Operator dashboard HTML shell (reads only real APIs) |
| `GET` | `/v1/dashboard/{run_id}` | Assembled durable obligation/comparison/timeline/control view |
| `GET` | `/health` | Backend, database, and sandbox availability |
| `POST` | `/intake` | Submit `text` or `content_base64` for one notice |
| `GET` | `/intake/{notice_id}` | Read the persisted intake result |
| `GET` | `/runs` | List durable runs and their trigger metadata |
| `GET` | `/runs/{run_id}` | Read one run with checkpoint, comparison, and action ledger |
| `POST` | `/scheduler/check-due` | Create due runs without executing them |
| `GET` | `/v1/control/status` | Read stop epoch and coordinator status |
| `POST` | `/v1/control/stop` | Set the stop latch and cancel in-flight tasks |
| `POST` | `/v1/control/resume` | Clear the stop latch and restart the worker |
| `GET` | `/v1/runs/{run_id}/events` | Read redacted audit events |
| `GET` | `/v1/runs/{run_id}/export` | Export redacted audit JSONL |
| `POST` | `/v1/approvals` | Create an exact-term approval request |
| `POST` | `/v1/approvals/{approval_id}/approve` | Approve one exact-term request |
| `POST` | `/v1/approvals/{approval_id}/decline` | Decline one request |
| `POST` | `/v1/activations` | Consume one approval and activate a sandbox draft |

`POST /intake` accepts `source_id`, `source_type` (`text`, `eml`, `pdf`), and either `text` or `content_base64`. The run endpoints are also available under `/v1/runs` and `/v1/runs/{run_id}`. Sandbox write routes require `X-Sandbox-Token`; all Phase 3 control, audit, approval, and activation routes require `X-Operator-Token`. Both tokens come from gitignored `.env`.

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts/validate_release.py
.\.venv\Scripts\python.exe scripts/submission_manifest.py
```

The full regression passed at `106 passed, 11 warnings`. The local validation harness passed at `Normal: 20/20`, `Adversarial/fault: 24/24`, `Field accuracy: 100/100`, and `Model calls: 0`. It writes measured evidence to `tests/phase5_results/`. Network access is not needed by `validate_release.py`: it uses isolated temporary SQLite files and the in-process loopback sandbox app. `submission_manifest.py` writes a local hash manifest only; it is not proof of a git commit or submission.

A clean-clone install still needs internet to download dependencies; that external test was not performed because no `git` executable is available. Once installed, the default keyless runtime needs no external model, browser, or provider API. The optional hosted-model path is disabled unless `LIFEOPS_MODE=model`, `LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY`, and `LLM_ALLOWED_HOSTS` are all configured explicitly.

### Using Groq for extraction

Put these non-secret values in the gitignored `.env`, then paste your own rotated key into `LLM_API_KEY`:

```dotenv
LIFEOPS_MODE=model
LLM_PROVIDER=groq
LLM_BASE_URL=https://api.groq.com/openai
LLM_MODEL=openai/gpt-oss-120b
LLM_API_KEY=
LLM_ALLOWED_HOSTS=api.groq.com
LLM_TIMEOUT_SECONDS=30
```

Do not include `/v1` in `LLM_BASE_URL`; the app appends `/v1/chat/completions`. Restart the local services after saving. A real provider call is never made by the validation harness, and no key belongs in `.env.example`, docs, tests, or the submission manifest.

See `docs/SUBMISSION_CHECKLIST.md` for the remaining external operator steps and authorization boundary.

## Environment

The specification proposes Python 3.12. This build was created with Python 3.14.5 via `py` because no 3.12 interpreter was present. Dependency versions are pinned in `requirements.lock`; the deviation is recorded in `docs/BUILD_STATUS.md` and `docs/DECISIONS.md`.

## Layout

```text
src/lifeops/   backend, config, migrations, CLI, intake, extraction, verification, scheduler, worker, policy, tools, orchestrator, ranking, control, recovery, approvals, activation, audit, dashboard, release_validation
src/sandbox/   independent local provider sandbox
scripts/       setup, smoke, validation, manifest, and one-click local start scripts
fixtures/      synthetic notices and catalog material
tests/         unit, integration, generated Phase 5 evidence, honest Trap Pack status
runtime/       gitignored databases, inbox, raw files
.agentware.toml proposed track and pitch metadata (field names unconfirmed)
docs/SPEC.md   canonical build specification extracted from the DOCX
docs/SUBMISSION_CHECKLIST.md local-complete vs external-pending handoff
```

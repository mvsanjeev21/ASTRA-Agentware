# AGENTS.md - Codex operating rules

> Provisional derivative of `docs/SPEC.md` section 0. The companion AGENTS.md referenced by the blueprint was not supplied, so these rules were reconstructed from the canonical specification. Replace this file if the companion is provided.

## Scope right now

- Phases 0, 1, 2, 3, and 4 were explicitly requested and are complete.
- Phase 5 local validation was explicitly requested and is complete; the external submission gate remains pending.
- Do not publish, submit, contact an organizer, or access an external account without explicit user direction.
- Phase 0 is foundation and reproducibility: repo layout, config, docs, migrations, seed/reset, backend health, sandbox API, keyless smoke path, and real SQLite persistence/readback.
- Phase 1 is safe intake, keyless extraction with evidence, trusted verification, dedupe/scheduling, and an injectable optional model adapter.
- Phase 2 is the autonomous vertical slice: worker, state machine, durable checkpoints, typed tools, minimal default-deny policy, cost engine, sandbox deadline/draft writes, independent readback, and terminal outcomes.
- Phase 3 is Sentinel, recovery, and audit: stop latch and cancellation, read-only restart recovery, exact-term approvals, one-shot sandbox activation, redacted audit events/export, and operator-protected control routes.
- Phase 4 is the operator dashboard and demo workflow: real-API status polling, evidence-linked comparison, history, export, stop control, CLI demo commands, and one-click loopback startup.
- Phase 5 local validation is measured synthetic/adversarial testing, sanitized traces, and honest handoff records; official Trap Pack, clean-clone, video, and submission steps remain external and unclaimed.
- Do not implement later features just to make the project look complete.

## Phase protocol

For every phase:

1. Inspect current state and existing instructions.
2. State a short implementation plan and files affected.
3. Implement the smallest working slice.
4. Run focused tests, then regression tests.
5. Record observed results and limitations in `docs/BUILD_STATUS.md`.
6. Stop at the gate and report what changed.

Do not skip a failing gate. Do not claim a test passed without running it. Do not invent fixtures, model capabilities, prices, or integrations.

## Safety and evidence rules

- No secrets, real personal data, real payments, real account changes, unsolicited messages, or unrestricted external browsing.
- No real provider account is touched. All effects stay in the local sandbox.
- Use real persistent side effects in SQLite, not scripted success responses.
- If an interface is unavailable, use an explicitly labeled local adapter.
- Keep the keyless path runnable throughout.
- Readback must come from durable state, not from the write response alone.

## Engineering rules

- Preserve unrelated changes and identify conflicts before changing architecture.
- Use typed schemas, explicit enums, dependency injection, readable errors, short modules, and UTC timestamps internally.
- All money uses integer minor units. INR/paise only in MVP.
- `AGENTS.md` is coding instructions; `AGENT.md` is the organizer-facing description. Keep them distinct.
- Avoid circular imports. Only the composition root wires concrete adapters.
- Keep local services bound to loopback by default.

## Current known environment deviations

- `docs/SPEC.md` proposes Python 3.12. This machine exposes Python 3.14.5 via `py`; use it and record the deviation in `docs/BUILD_STATUS.md` and `docs/DECISIONS.md`.
- No `git` executable is currently available, so commit hashes cannot be recorded yet. Track diffs/status by file list until git is available.

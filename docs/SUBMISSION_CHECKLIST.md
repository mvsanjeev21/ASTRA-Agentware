# Submission checklist

Status: **local handoff only**. No organizer channel was accessed, no account was opened, no repository was published, no video was recorded, and nothing was submitted.

## Local work complete

- [x] Phases 0–4 implemented and gated locally.
- [x] Phase 5 local validation passed; see `tests/phase5_results/internal_validation_report.json`.
- [x] Sanitized real trace exported; see `tests/phase5_results/trace_first_run.jsonl`.
- [x] Official Trap Pack marked `not_run`; see `tests/trap_pack_results/status.json`.
- [x] Proposed metadata written to `.agentware.toml`; field names are unverified.
- [x] Three-minute demo storyboard written; see `docs/DEMO_STORYBOARD.md`.
- [x] Full regression, `pip check`, secret scan, and service cleanup checked; see `docs/BUILD_STATUS.md`.
- [x] Local integrity manifest generated; see `tests/phase5_results/submission_manifest.json`.

## External operator steps, not performed

- [ ] Install or verify `git`; create the public repository and commit history.
- [ ] Obtain the official Trap Pack through the organizer channel; check redistribution rules before storing sanitized results.
- [ ] Run the official Trap Pack and record sanitized results under `tests/trap_pack_results/`.
- [ ] Perform an independent clean-clone setup and rerun the regression plus validation harness.
- [ ] Record a demo at or under three minutes using only synthetic data and loopback services.
- [ ] Verify team registration, the current submission form, required fields, and the official deadline.
- [ ] Publish the repository and video, then submit through the organizer process.

## Authorization boundary

Codex may perform more local, reversible work without external effects. Any action that contacts an organizer, uses an account, publishes code/video, or submits must be explicitly authorized by the user first. Internal synthetic cases must never be relabeled as official Trap Pack results.

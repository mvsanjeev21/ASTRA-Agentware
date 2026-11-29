from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any, Mapping

from lifeops.audit import ALLOWED_KEYS, list_events
from lifeops.config import Settings
from lifeops.control import control_state
from lifeops.orchestrator import get_run_detail
from lifeops.timeutil import utc_now_iso

POLL_MS = 1500


def _loads(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return None
    return value


def money(minor: Any) -> str:
    """Format integer paise without floating point; unknown values stay explicit."""

    if not isinstance(minor, int) or isinstance(minor, bool):
        return "-"
    sign = "-" if minor < 0 else ""
    whole, paise = divmod(abs(minor), 100)
    return f"{sign}INR {whole:,}.{paise:02d}"


def run_summary(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row.get("id") or ""),
        "state": str(row.get("state") or "-"),
        "outcome": str(row.get("outcome") or "-"),
        "trigger_type": str(row.get("trigger_type") or "-"),
        "created_at": str(row.get("created_at") or "-"),
        "updated_at": str(row.get("updated_at") or "-"),
    }


def obligation_card(detail: Mapping[str, Any] | None) -> dict[str, Any]:
    """Build the verified-obligation card from durable run data only."""

    obligation = (detail or {}).get("obligation") or {}
    facts = _loads(obligation.get("facts_json")) or {}
    evidence = _loads(obligation.get("evidence_json")) or []
    if not isinstance(facts, dict):
        facts = {}
    if not isinstance(evidence, list):
        evidence = []
    sources = []
    for item in evidence:
        if not isinstance(item, Mapping):
            continue
        sources.append(
            {
                "field_name": str(item.get("field_name") or "-"),
                "document_id": str(item.get("document_id") or "-"),
                "locator": str(item.get("locator") or "-"),
                "excerpt": str(item.get("excerpt") or "-"),
            }
        )
    return {
        "obligation_id": str(obligation.get("id") or "-"),
        "contract_id": str(obligation.get("contract_id") or "-"),
        "contract_reference": str(facts.get("contract_reference") or "-"),
        "provider_id": str(facts.get("provider_id") or "-"),
        "due_date": str(obligation.get("due_date") or facts.get("renewal_date") or "-"),
        "quoted_total_minor": facts.get("quoted_total_minor"),
        "quoted_total": money(facts.get("quoted_total_minor")),
        "currency": str(facts.get("currency") or "INR"),
        "sources": sources,
    }


def comparison_table(detail: Mapping[str, Any] | None) -> dict[str, Any]:
    """Map stored comparison JSON into an evidence-linked view."""

    comparison = (detail or {}).get("comparison") or {}
    costs = _loads(comparison.get("costs_json")) or {}
    rejections = _loads(comparison.get("rejection_reasons_json")) or []
    evidence_refs = _loads(comparison.get("evidence_refs_json")) or []
    if not isinstance(costs, dict):
        costs = {}
    if not isinstance(rejections, list):
        rejections = []
    if not isinstance(evidence_refs, list):
        evidence_refs = []
    candidates = costs.get("candidates") or []
    if not isinstance(candidates, list):
        candidates = []
    rows = []
    for candidate in candidates:
        if not isinstance(candidate, Mapping):
            continue
        rows.append(
            {
                "plan_id": str(candidate.get("plan_id") or "-"),
                "total_minor": candidate.get("total_minor"),
                "total": money(candidate.get("total_minor")),
                "savings_minor": candidate.get("savings_minor"),
                "savings": money(candidate.get("savings_minor")),
                "speed_mbps": str(candidate.get("speed_mbps") or "-"),
                "evidence_ref": str(candidate.get("evidence_ref") or "-"),
            }
        )
    rejected = []
    for item in rejections:
        if isinstance(item, Mapping):
            rejected.append(
                {
                    "plan_id": str(item.get("plan_id") or "-"),
                    "reason_code": str(item.get("reason_code") or "-"),
                    "uncertain": bool(item.get("uncertain")),
                }
            )
    selected = costs.get("selected") or {}
    if not isinstance(selected, Mapping):
        selected = {}
    return {
        "catalog_version": str(comparison.get("catalog_version") or "-"),
        "computed_at": str(comparison.get("computed_at") or "-"),
        "outcome": str(costs.get("outcome") or "-"),
        "reason_code": str(costs.get("reason_code") or "-"),
        "renewal_total_minor": costs.get("renewal_total_minor"),
        "renewal_total": money(costs.get("renewal_total_minor")),
        "previous_total": money(costs.get("previous_total_minor")),
        "horizon_months": str(costs.get("horizon_months") or "-"),
        "min_savings": money(costs.get("min_savings_minor")),
        "selected_plan_id": str(selected.get("plan_id") or "-"),
        "selected_total": money(selected.get("total_minor")),
        "candidates": rows,
        "rejections": rejected,
        "evidence_refs": [str(item) for item in evidence_refs],
    }


def action_timeline(detail: Mapping[str, Any] | None, events: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Combine the action ledger with redacted audit events, in time order."""

    entries: list[dict[str, Any]] = []
    for action in (detail or {}).get("actions") or []:
        if not isinstance(action, Mapping):
            continue
        entries.append(
            {
                "timestamp": str(action.get("created_at") or "-"),
                "kind": "action",
                "label": str(action.get("type") or "-"),
                "state": str(action.get("state") or "-"),
                "detail": str(action.get("provider_ref") or "-"),
            }
        )
    for event in events or []:
        if not isinstance(event, Mapping):
            continue
        payload = event.get("payload") or {}
        if not isinstance(payload, Mapping):
            payload = {}
        safe = {str(key): value for key, value in payload.items() if str(key) in ALLOWED_KEYS}
        entries.append(
            {
                "timestamp": str(event.get("timestamp") or "-"),
                "kind": "audit",
                "label": str(event.get("event_type") or "-"),
                "state": str(safe.get("result_status") or safe.get("decision") or "-"),
                "detail": json.dumps(safe, sort_keys=True, ensure_ascii=False)[:400],
            }
        )
    entries.sort(key=lambda item: item["timestamp"])
    return entries


def approval_defaults(detail: Mapping[str, Any] | None) -> dict[str, Any]:
    """Prefill exact terms from durable run data; never approve automatically."""

    terms = {
        "run_id": str((detail or {}).get("id") or ""),
        "draft_id": "",
        "catalog_version": str(
            (((detail or {}).get("comparison") or {}).get("catalog_version")) or ""
        ),
        "total_minor": "",
    }
    for action in (detail or {}).get("actions") or []:
        if isinstance(action, Mapping) and action.get("type") == "prepare_switch":
            if action.get("provider_ref"):
                terms["draft_id"] = str(action["provider_ref"])
    costs = _loads(((detail or {}).get("comparison") or {}).get("costs_json")) or {}
    if isinstance(costs, Mapping):
        selected = costs.get("selected") or {}
        if isinstance(selected, Mapping) and selected.get("total_minor") is not None:
            terms["total_minor"] = str(selected["total_minor"])
    return terms


def side_panel(
    control: Mapping[str, Any] | None,
    detail: Mapping[str, Any] | None,
    events: list[Mapping[str, Any]],
) -> dict[str, Any]:
    """Summarize policy decisions, budgets, approvals and stop state."""

    decision_events = [
        event
        for event in (events or [])
        if isinstance(event, Mapping) and str(event.get("event_type") or "").startswith("policy.")
    ]
    checkpoint = (detail or {}).get("checkpoint") or {}
    if not isinstance(checkpoint, Mapping):
        checkpoint = {}
    state = control or {}
    return {
        "stop_enabled": bool(state.get("stop_enabled")),
        "stop_epoch": state.get("stop_epoch", "-"),
        "stop_reason": str(state.get("stop_reason") or state.get("reason") or "-"),
        "active_runs": state.get("active_runs", "-"),
        "cancellable_tasks": state.get("cancellable_tasks", "-"),
        "tool_count": checkpoint.get("tool_calls", len((detail or {}).get("actions") or [])),
        "step_count": (detail or {}).get("step_count", "-"),
        "outcome": str((detail or {}).get("outcome") or "-"),
        "decisions": [
            str((event.get("payload") or {}).get("decision") or event.get("event_type") or "-")
            for event in decision_events
        ],
        "event_count": len(events or []),
    }


_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>LifeOps operator view</title>
<style>
  :root { color-scheme: dark; --bg:#10151b; --panel:#18212a; --line:#2b3845; --text:#e8eef5; --muted:#9fb0c1; --ok:#4ade80; --warn:#fbbf24; --bad:#f87171; }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--text); font:14px/1.5 system-ui,sans-serif; }
  header { padding:12px 18px; border-bottom:1px solid var(--line); display:flex; flex-wrap:wrap; gap:12px; align-items:center; }
  header h1 { font-size:17px; margin:0 14px 0 0; }
  .pill { border:1px solid var(--line); border-radius:999px; padding:2px 10px; color:var(--muted); }
  .pill.good { color:var(--ok); } .pill.bad { color:var(--bad); } .pill.warn { color:var(--warn); }
  main { display:grid; grid-template-columns:minmax(0,2fr) minmax(280px,1fr); gap:14px; padding:14px 18px; }
  .card { background:var(--panel); border:1px solid var(--line); border-radius:10px; padding:12px 14px; margin-bottom:14px; }
  h2 { font-size:14px; margin:0 0 8px; color:var(--muted); text-transform:uppercase; letter-spacing:.06em; }
  table { width:100%; border-collapse:collapse; }
  th, td { text-align:left; padding:5px 6px; border-bottom:1px solid var(--line); vertical-align:top; }
  th { color:var(--muted); font-weight:600; }
  button { background:#263748; color:var(--text); border:1px solid #3c5268; border-radius:6px; padding:6px 10px; cursor:pointer; }
  button:hover { background:#30495f; } button.danger { border-color:#7f3b3b; } button:disabled { opacity:.5; cursor:not-allowed; }
  input { background:#0d1319; color:var(--text); border:1px solid var(--line); border-radius:6px; padding:6px 8px; width:100%; }
  label { display:block; color:var(--muted); margin:8px 0 3px; }
  .row { display:flex; gap:8px; align-items:end; flex-wrap:wrap; }
  .row > div { flex:1 1 140px; }
  .small { color:var(--muted); font-size:12px; }
  .error { color:var(--bad); } .ok { color:var(--ok); }
  @media (max-width:900px) { main { grid-template-columns:1fr; } }
</style>
</head>
<body>
<header>
  <h1>LifeOps operator view</h1>
  <span class="pill" id="mode">mode: -</span>
  <span class="pill" id="backend">backend: -</span>
  <span class="pill" id="sandbox">sandbox: -</span>
  <span class="pill" id="agent">agent: -</span>
  <span class="pill" id="polling">poll: __POLL_MS__ms</span>
  <input id="operator-token" type="password" placeholder="Operator token (local .env)" autocomplete="off" style="max-width:240px">
  <button id="stop-btn" class="danger" type="button">Stop</button>
  <button id="resume-btn" type="button">Resume</button>
</header>
<main>
  <section>
    <div class="card">
      <h2>Runs (live from /runs)</h2>
      <table id="runs"><thead><tr><th>Run</th><th>State</th><th>Outcome</th><th>Trigger</th><th>Updated UTC</th></tr></thead><tbody></tbody></table>
    </div>
    <div class="card">
      <h2>Verified obligation</h2>
      <table id="obligation"><tbody></tbody></table>
      <h2 style="margin-top:12px">Source evidence</h2>
      <table id="evidence"><thead><tr><th>Field</th><th>Document</th><th>Locator</th><th>Excerpt</th></tr></thead><tbody></tbody></table>
    </div>
    <div class="card">
      <h2>Comparison (evidence-linked)</h2>
      <table id="comparison"><tbody></tbody></table>
      <table id="candidates"><thead><tr><th>Plan</th><th>12-month total</th><th>Savings</th><th>Speed</th><th>Evidence</th></tr></thead><tbody></tbody></table>
      <div id="rejections" class="small"></div>
    </div>
    <div class="card">
      <h2>Action timeline and redacted events</h2>
      <table id="timeline"><thead><tr><th>UTC</th><th>Kind</th><th>Event</th><th>State/result</th><th>Detail</th></tr></thead><tbody></tbody></table>
    </div>
  </section>
  <aside>
    <div class="card">
      <h2>Control and decisions</h2>
      <table id="control"><tbody></tbody></table>
    </div>
    <div class="card">
      <h2>Operator approval (test-only activation)</h2>
      <p class="small">Sandbox-only. Exact terms below come from the selected run. No approval or activation is automatic.</p>
      <div class="row"><div><label for="approval-run">Run ID</label><input id="approval-run"></div></div>
      <div class="row"><div><label for="approval-draft">Draft ID</label><input id="approval-draft"></div><div><label for="approval-revision">Draft revision</label><input id="approval-revision" inputmode="numeric"></div></div>
      <div class="row"><div><label for="approval-catalog">Catalog version</label><input id="approval-catalog"></div><div><label for="approval-total">Total (paise)</label><input id="approval-total" inputmode="numeric"></div></div>
      <button id="approval-create" type="button">Create exact-term request</button>
      <div class="row"><div><label for="approval-id">Approval ID</label><input id="approval-id"></div></div>
      <button id="approval-approve" type="button">Approve (explicit)</button>
      <button id="approval-decline" type="button" class="danger">Decline</button>
      <div id="approval-record" class="small"></div>
      <div class="row"><div><label for="activation-ref">Approved ref</label><input id="activation-ref"></div></div>
      <button id="activate-btn" type="button" class="danger">Activate sandbox draft (test only)</button>
      <div id="activation-result" class="small"></div>
    </div>
    <div class="card">
      <h2>Audit</h2>
      <button id="export-btn" type="button">Download sanitized JSONL for selected run</button>
      <div id="status" class="small"></div>
    </div>
  </aside>
</main>
<script>
const POLL_MS = __POLL_MS__;
const state = { runs: [], selected: "", view: null, health: null, busy: false, filled: false };
const $ = (id) => document.getElementById(id);
function put(table, rows) {
  const body = $(table).querySelector("tbody");
  while (body.firstChild) body.removeChild(body.firstChild);
  for (const row of rows) {
    const tr = document.createElement("tr");
    for (const value of row) {
      const td = document.createElement("td");
      td.textContent = value === null || value === undefined ? "-" : String(value);
      tr.appendChild(td);
    }
    body.appendChild(tr);
  }
}
function pairs(table, values) { put(table, values.map(([k, v]) => [k, v])); }
function note(element, message, isError) {
  const node = $(element);
  node.textContent = message;
  node.className = isError ? "small error" : "small ok";
}
function headers(operator) {
  const result = { Accept: "application/json" };
  if (operator && $("operator-token").value) result["X-Operator-Token"] = $("operator-token").value;
  return result;
}
async function api(path, options) {
  options = options || {};
  const response = await fetch(path, {
    method: options.method || "GET",
    headers: headers(Boolean(options.operator)),
    body: options.body ? JSON.stringify(options.body) : undefined
  });
  const text = await response.text();
  let data = text;
  try { data = text ? JSON.parse(text) : null; } catch (_) { /* plain text export */ }
  if (!response.ok) throw new Error(String((data && data.detail) || response.status));
  return data;
}
function pill(id, label, value, good, bad) {
  const node = $(id);
  node.textContent = label + ": " + String(value);
  node.className = "pill" + (value === true || value === "ok" || value === "VERIFIED" ? " good" : (value === false || bad === String(value) ? " bad" : ""));
  if (good && String(value) === String(good)) node.className = "pill good";
}
async function refresh() {
  if (state.busy) return;
  state.busy = true;
  try {
    state.health = await api("/health");
    state.runs = await api("/runs") || [];
    if (!state.runs.some((run) => run.id === state.selected)) {
      state.selected = state.runs.length ? state.runs[0].id : "";
      state.filled = false;
    }
    state.view = null;
    if (state.selected && $("operator-token").value) {
      try {
        state.view = await api("/v1/dashboard/" + encodeURIComponent(state.selected), { operator: true });
      } catch (error) { note("status", "View unavailable: " + error.message, true); }
    } else if (state.selected) {
      note("status", "Enter the local operator token to load evidence and audit views.", true);
    }
    render();
    note("status", "Synced " + (state.health.time_utc || ""));
  } catch (error) {
    note("status", "Poll failed: " + error.message, true);
  } finally {
    state.busy = false;
  }
}
function render() {
  const health = state.health || {};
  pill("mode", "mode", health.mode || "-");
  pill("backend", "backend", health.status || "-", "ok");
  const sandbox = health.sandbox || {};
  pill("sandbox", "sandbox", sandbox.available === true ? "up" : "down", "up", "down");
  const panelView = (state.view && state.view.panel) || {};
  pill("agent", "agent", panelView.stop_enabled ? "STOPPED" : "active", "active", "STOPPED");
  put("runs", (state.runs || []).map((run) => [run.id, run.state, run.outcome || "-", run.trigger_type || "-", run.updated_at || "-"]));
  const card = (state.view && state.view.card) || {};
  pairs("obligation", [
    ["Obligation", card.obligation_id], ["Contract", card.contract_id], ["Reference", card.contract_reference],
    ["Provider", card.provider_id], ["Due date", card.due_date], ["Renewal quote", card.quoted_total]
  ]);
  put("evidence", (card.sources || []).map((item) => [item.field_name, item.document_id, item.locator, item.excerpt]));
  const cmp = (state.view && state.view.comparison) || {};
  pairs("comparison", [
    ["Outcome", cmp.outcome], ["Reason", cmp.reason_code], ["Catalog", cmp.catalog_version],
    ["Renewal quote", cmp.renewal_total], ["Previous plan", cmp.previous_total],
    ["Horizon (months)", cmp.horizon_months], ["Min savings", cmp.min_savings],
    ["Selected plan", cmp.selected_plan_id], ["Selected total", cmp.selected_total], ["Computed", cmp.computed_at]
  ]);
  put("candidates", (cmp.candidates || []).map((row) => [row.plan_id, row.total, row.savings, row.speed_mbps, row.evidence_ref]));
  $("rejections").textContent = "Rejections: " + (cmp.rejections || []).map((r) => r.plan_id + " / " + r.reason_code + (r.uncertain ? " (uncertain)" : "")).join("; ") + (cmp.evidence_refs || []).map((ref) => "Evidence: " + ref).join("; ");
  put("timeline", ((state.view && state.view.timeline) || []).map((item) => [item.timestamp, item.kind, item.label, item.state, item.detail]));
  const panel = panelView;
  pairs("control", [
    ["Stop enabled", panel.stop_enabled], ["Stop epoch", panel.stop_epoch], ["Stop reason", panel.stop_reason],
    ["Active runs", panel.active_runs], ["Cancellable tasks", panel.cancellable_tasks],
    ["Tool calls", panel.tool_count], ["Steps", panel.step_count], ["Outcome", panel.outcome],
    ["Policy decisions", (panel.decisions || []).join(", ")], ["Audit events", panel.event_count]
  ]);
  if (!state.filled) {
    const terms = (state.view && state.view.terms) || {};
    $("approval-run").value = terms.run_id || "";
    $("approval-draft").value = terms.draft_id || "";
    $("approval-catalog").value = terms.catalog_version || "";
    $("approval-total").value = terms.total_minor || "";
    state.filled = true;
  }
}
async function controlAction(path, label) {
  try {
    const result = await api(path + "?reason=" + encodeURIComponent(label), { operator: true, method: "POST" });
    note("status", label + " acknowledged: epoch " + result.stop_epoch);
    await refresh();
  } catch (error) { note("status", label + " failed: " + error.message, true); }
}
async function approvalAction(path, body, target) {
  try {
    const result = await api(path, { operator: true, method: "POST", body: body });
    $(target).textContent = JSON.stringify(result);
    if (path === "/v1/approvals") {
      const record = await api("/v1/approvals/" + encodeURIComponent(result.id), { operator: true });
      $("approval-record").textContent = "status=" + record.status + " expiry=" + record.expiry_at + " terms=" + String(record.terms_json || "");
    }
    await refresh();
  } catch (error) { note(target, "Rejected: " + error.message, true); }
}
$("stop-btn").addEventListener("click", () => controlAction("/v1/control/stop", "dashboard_stop"));
$("resume-btn").addEventListener("click", () => controlAction("/v1/control/resume", "dashboard_resume"));
$("approval-create").addEventListener("click", () => approvalAction("/v1/approvals", {
  run_id: $("approval-run").value, draft_id: $("approval-draft").value,
  draft_revision: Number($("approval-revision").value),
  catalog_version: $("approval-catalog").value,
  total_minor: Number($("approval-total").value),
  currency: "INR"
}, "approval-record"));
$("approval-approve").addEventListener("click", () => approvalAction("/v1/approvals/" + encodeURIComponent($("approval-id").value) + "/approve", {}, "approval-record"));
$("approval-decline").addEventListener("click", () => approvalAction("/v1/approvals/" + encodeURIComponent($("approval-id").value) + "/decline", {}, "approval-record"));
$("activate-btn").addEventListener("click", () => approvalAction("/v1/activations", {
  run_id: $("approval-run").value, draft_id: $("approval-draft").value,
  approval_ref: $("activation-ref").value
}, "activation-result"));
$("export-btn").addEventListener("click", async () => {
  if (!state.selected) return;
  try {
    const text = await api("/v1/runs/" + encodeURIComponent(state.selected) + "/export", { operator: true });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([text], { type: "application/x-ndjson" }));
    link.download = state.selected + ".jsonl";
    link.click(); URL.revokeObjectURL(link.href);
  } catch (error) { note("status", "Export failed: " + error.message, true); }
});
refresh();
setInterval(refresh, POLL_MS);
</script>
</body>
</html>
"""


def dashboard_view(settings: Settings, run_id: str) -> dict[str, Any]:
    """Assemble the operator view from durable state; never from fixture constants."""

    detail = get_run_detail(settings, run_id)
    if detail is None:
        raise ValueError("run_not_found")
    events = list_events(settings.db_path, run_id=run_id, limit=200)
    control = asdict(control_state(settings))
    return {
        "run_id": run_id,
        "card": obligation_card(detail),
        "comparison": comparison_table(detail),
        "timeline": action_timeline(detail, events),
        "panel": side_panel(control, detail, events),
        "terms": approval_defaults(detail),
        "time_utc": utc_now_iso(),
    }


def render_page() -> str:
    """Render an empty shell; all run values are fetched from the real API in-browser."""

    return _PAGE.replace("__POLL_MS__", str(POLL_MS))

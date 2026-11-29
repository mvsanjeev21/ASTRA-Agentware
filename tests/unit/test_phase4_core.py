from __future__ import annotations

import json

from lifeops.cli import build_parser
from lifeops.dashboard import (
    POLL_MS,
    action_timeline,
    approval_defaults,
    comparison_table,
    money,
    obligation_card,
    render_page,
    run_summary,
    side_panel,
)


def test_money_uses_integer_minor_units():
    assert money(960000) == "INR 9,600.00"
    assert money(7) == "INR 0.07"
    assert money("bad") == "-"
    assert money(None) == "-"


def test_run_summary_maps_durable_columns_only():
    row = {
        "id": "run_1",
        "state": "PREPARED",
        "outcome": "cheaper_complete_plan",
        "trigger_type": "notice",
        "created_at": "a",
        "updated_at": "b",
        "secret": "must-not-appear",
    }
    summary = run_summary(row)
    assert summary["id"] == "run_1"
    assert summary["outcome"] == "cheaper_complete_plan"
    assert "secret" not in summary


def test_obligation_card_reads_stored_facts_and_evidence():
    detail = {
        "obligation": {
            "id": "obl_1",
            "contract_id": "contract_1",
            "due_date": "2026-12-15",
            "facts_json": json.dumps(
                {
                    "contract_reference": "REF-42",
                    "provider_id": "demo-provider",
                    "quoted_total_minor": 960000,
                    "renewal_date": "2026-12-15",
                }
            ),
            "evidence_json": json.dumps(
                [
                    {
                        "field_name": "quoted_total_minor",
                        "document_id": "notice_1",
                        "locator": "line 4",
                        "excerpt": "Renewal quote total: INR 9,600.00",
                    }
                ]
            ),
        }
    }
    card = obligation_card(detail)
    assert card["contract_reference"] == "REF-42"
    assert card["quoted_total"] == "INR 9,600.00"
    assert card["sources"][0]["document_id"] == "notice_1"
    assert obligation_card(None)["quoted_total"] == "-"


def test_comparison_table_maps_candidates_rejections_and_evidence():
    detail = {
        "comparison": {
            "catalog_version": "demo-v1",
            "computed_at": "2026-11-28T00:00:00Z",
            "costs_json": json.dumps(
                {
                    "outcome": "cheaper_complete_plan",
                    "reason_code": "cheaper_complete_plan",
                    "renewal_total_minor": 960000,
                    "previous_total_minor": None,
                    "horizon_months": 12,
                    "min_savings_minor": 10000,
                    "selected": {"plan_id": "P2", "total_minor": 660000},
                    "candidates": [
                        {
                            "plan_id": "P2",
                            "total_minor": 660000,
                            "savings_minor": 300000,
                            "speed_mbps": 100,
                            "evidence_ref": "plan:P2",
                        }
                    ],
                }
            ),
            "rejection_reasons_json": json.dumps(
                [{"plan_id": "P1", "reason_code": "incomplete_fees", "uncertain": True}]
            ),
            "evidence_refs_json": json.dumps(["quote:1", "plan:P2"]),
        }
    }
    table = comparison_table(detail)
    assert table["selected_plan_id"] == "P2"
    assert table["selected_total"] == "INR 6,600.00"
    assert table["candidates"][0]["savings"] == "INR 3,000.00"
    assert table["rejections"][0]["uncertain"] is True
    assert table["evidence_refs"] == ["quote:1", "plan:P2"]
    assert comparison_table(None)["outcome"] == "-"


def test_action_timeline_orders_and_redacts_audit_payloads():
    detail = {
        "actions": [
            {
                "created_at": "2026-11-28T00:00:02Z",
                "type": "prepare_switch",
                "state": "VERIFIED",
                "provider_ref": "draft_1",
            }
        ]
    }
    events = [
        {
            "timestamp": "2026-11-28T00:00:01Z",
            "event_type": "action.intent",
            "payload": {"tool": "prepare_switch", "secret": "abc", "payload_sha256": "a" * 64},
        }
    ]
    timeline = action_timeline(detail, events)
    assert [item["kind"] for item in timeline] == ["audit", "action"]
    assert "secret" not in timeline[0]["detail"]
    assert timeline[1]["detail"] == "draft_1"


def test_approval_defaults_come_from_run_state_and_leave_revision_to_operator():
    detail = {
        "id": "run_1",
        "actions": [{"type": "prepare_switch", "provider_ref": "draft_9"}],
        "comparison": {
            "catalog_version": "demo-v1",
            "costs_json": json.dumps({"selected": {"total_minor": 660000}}),
        },
    }
    terms = approval_defaults(detail)
    assert terms == {
        "run_id": "run_1",
        "draft_id": "draft_9",
        "catalog_version": "demo-v1",
        "total_minor": "660000",
    }
    assert "draft_revision" not in terms


def test_side_panel_maps_control_and_policy_decisions():
    events = [
        {
            "event_type": "policy.decision",
            "payload": {"decision": "allow", "reason_code": "allowlisted"},
        },
        {"event_type": "action.result", "payload": {"result_status": "dispatched"}},
    ]
    panel = side_panel(
        {"stop_enabled": True, "stop_epoch": 3, "stop_reason": "operator_stop"},
        {"step_count": 4, "outcome": "PREPARED", "actions": [{"id": "a"}]},
        events,
    )
    assert panel["stop_epoch"] == 3
    assert panel["stop_reason"] == "operator_stop"
    assert panel["decisions"] == ["allow"]
    assert panel["event_count"] == 2


def test_render_page_polls_real_api_without_embedding_secrets_or_fixtures():
    page = render_page()
    assert str(POLL_MS) in page
    assert "/v1/dashboard/" in page
    assert "/v1/control/stop" in page
    assert "X-Operator-Token" in page
    assert "test-operator-token" not in page
    assert "DEMO-BB-2026-001" not in page


def test_demo_cli_subcommands_are_parsed():
    args = build_parser().parse_args(["demo", "ingest", "notice.txt", "--source-id", "x", "--run"])
    assert args.func.__name__ == "_ingest"
    assert args.run is True

    status_args = build_parser().parse_args(["demo", "run-status", "--run-id", "run_1"])
    assert status_args.func.__name__ == "_status"
    assert status_args.run_id == "run_1"

    reset_args = build_parser().parse_args(["demo", "reset", "--yes"])
    assert reset_args.func.__name__ == "_reset_demo"
    assert reset_args.yes is True

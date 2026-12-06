from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from territory_command_center.data_model import build_canonical_accounts
from territory_command_center.reconciliation import build_reconciliation_checks
from territory_command_center.sales_history import annual_tier, build_action_queues, history_amount_display, history_path, load_sales_history


def _analysis_rows() -> list[dict]:
    base = {
        "source_account": "", "territory": "", "account_status": "", "status_reason": "",
        "pct_of_2025_attained": 0, "projected_vs_2025_pct": 0,
        "history_2024_2025": "REPORTED", "source_type": "TEST", "source_note": "",
        "evidence_source": "TEST", "included_in_provisional_total": "YES",
    }
    return [
        {**base, "account": "CURRENT", "state": "CA", "current_shipping_master": "YES", "scope_class": "CURRENT SHIPPING MASTER", "sales_2024": 9000, "tier_2024": "A", "sales_2025": 6000, "tier_2025": "B", "sales_2026_ytd": 2000, "tier_2026_ytd": "C", "straight_line_2026_projection": 4000, "trend": "PROJECTED BEHIND", "recommended_action": "PROTECT / DIAGNOSE DECLINE"},
        {**base, "account": "SUPPLEMENTAL", "state": "NC", "current_shipping_master": "NO", "scope_class": "CONFIRMED JIMMY — OUT OF CURRENT REPORT/MASTER", "sales_2024": 0, "tier_2024": "NO SALES", "sales_2025": 0, "tier_2025": "NO SALES", "sales_2026_ytd": 30000, "tier_2026_ytd": "A", "straight_line_2026_projection": 45000, "trend": "2026 ACTIVE — PRIOR YEARS UNKNOWN", "recommended_action": "RECONCILE"},
        {**base, "account": "LAPSED", "state": "AZ", "current_shipping_master": "NO", "scope_class": "HISTORICAL — NOT IN CURRENT MASTER", "sales_2024": 4000, "tier_2024": "B", "sales_2025": 5000, "tier_2025": "B", "sales_2026_ytd": 0, "tier_2026_ytd": "NO SALES", "straight_line_2026_projection": 0, "trend": "LAPSED — 2025 BUYER / ZERO 2026", "recommended_action": "REACTIVATION REVIEW"},
    ]


def _write_history(root: Path) -> Path:
    normalized = root / "normalized"
    normalized.mkdir()
    analysis = normalized / "analysis.csv"
    summary = normalized / "summary.json"
    pd.DataFrame(_analysis_rows()).to_csv(analysis, index=False)
    summary.write_text(json.dumps({
        "status": "SUCCESS", "as_of": "2026-08-24", "provisional_2026_ytd": 32000,
        "confirmed_2026_ytd": 32000, "queue_counts": {"lapsed": 1, "reactivated_or_new": 1, "growth": 0, "decline": 1, "dormant": 0},
    }), encoding="utf-8")
    manifest = root / "CURRENT_ANALYSIS.json"
    manifest.write_text(json.dumps({
        "analysis_csv": "normalized/analysis.csv", "analysis_summary": "normalized/summary.json",
        "confirmed_2026_ytd": 32000, "dashboard_integrated": True,
    }), encoding="utf-8")
    return manifest


def test_history_replaces_stale_ledger_and_adds_confirmed_supplemental(tmp_path):
    history, summary = load_sales_history(_write_history(tmp_path))
    master = pd.DataFrame([{
        "Office Account": "CURRENT", "ACT Contact ID": "current", "Recommended Tier": "C",
        "YTD Sales": 1000, "Route Eligible": "YES", "Account Role": "Field Account",
        "ACT Company": "Current", "Match Status": "AUTO",
    }])
    ledger = pd.DataFrame([{"Account": "CURRENT", "Running Total": 1500, "Current Tier": "C"}])
    groups = {"San Diego": [{"id": "current", "company": "Current", "businessAddress": {"state": "CA"}}]}

    accounts = build_canonical_accounts(master, ledger, groups, history)
    current = accounts[accounts["is_current"]].set_index("account")

    assert set(current.index) == {"CURRENT", "SUPPLEMENTAL"}
    assert current.loc["CURRENT", "current_sales"] == 2000
    assert current.loc["CURRENT", "status_code"] == "B"
    assert current.loc["CURRENT", "tier_path"] == "A → B → C → B"
    assert bool(current.loc["CURRENT", "historical_protection"])
    assert current.loc["SUPPLEMENTAL", "current_sales"] == 30000
    assert bool(current.loc["SUPPLEMENTAL", "is_supplemental"])
    assert current["current_sales"].sum() == 32000

    checks = build_reconciliation_checks(accounts, master, ledger, history, summary, approved_satellite_ids=set())
    assert set(checks["status"]) == {"PASS"}


def test_action_queues_match_locked_trend_contract(tmp_path):
    history, _summary = load_sales_history(_write_history(tmp_path))
    queues = build_action_queues(history)

    assert queues["Lapsed"]["account"].tolist() == ["LAPSED"]
    assert queues["Reactivated / New"]["account"].tolist() == ["SUPPLEMENTAL"]
    assert queues["Decline"]["account"].tolist() == ["CURRENT"]


def test_locked_tier_boundaries_and_unknown_prior_history():
    assert [annual_tier(value) for value in [0, 0.01, 2999.99, 3000, 7999.99, 8000]] == [
        "NO SALES", "C", "C", "B", "B", "A",
    ]
    row = pd.Series({
        "history_2024_2025": "UNKNOWN — NOT IN SUPPLIED REPORT",
        "tier_2024": "NO SALES", "tier_2025": "NO SALES",
        "tier_2026_ytd": "C", "projected_tier_2026": "C", "sales_2026_ytd": 1234.56,
    })
    assert history_path(row) == "UNKNOWN → UNKNOWN → C → C"
    assert history_amount_display(row, "sales_2024") == "UNKNOWN"
    assert history_amount_display(row, "sales_2025") == "UNKNOWN"
    assert history_amount_display(row, "sales_2026_ytd") == "$1,234.56"


def test_missing_canonical_manifest_fails_closed(tmp_path):
    with pytest.raises(RuntimeError, match="canonical sales-history manifest is missing"):
        load_sales_history(tmp_path / "CURRENT_ANALYSIS.json")


def test_manifest_must_explicitly_mark_dashboard_integrated(tmp_path):
    manifest = _write_history(tmp_path)
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["dashboard_integrated"] = False
    manifest.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(RuntimeError, match="dashboard_integrated=true"):
        load_sales_history(manifest)

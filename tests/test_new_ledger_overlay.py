from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path

import pandas as pd

from territory_command_center.data_model import build_canonical_accounts
from territory_command_center.new_ledger_overlay import apply_new_ledger_current, load_new_ledger_overlay
from territory_command_center.reconciliation import build_reconciliation_checks
from territory_command_center.sales_history import annual_tier


def _write_overlay_sources(root: Path) -> tuple[Path, Path, Path]:
    new_accounts = root / "new_accounts.csv"
    transactions = root / "transactions.csv"
    report_state = root / "current_report_state.json"
    new_accounts.write_text(
        "account,opening_balance,address,city,state,zip,notes\n"
        "VISTA VERDE SMOKE SHOP,0.00,1200 sample valley rd,escondido,CA,92025,new\n"
        "PINEBROOK CIGARS,0.00,77 Sample Shore Dr,Wilmington,NC,28401,new\n",
        encoding="utf-8",
    )
    with transactions.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["account", "subtotal", "discount", "order_date", "source_file", "core", "soga", "flav", "disc", "bulk"])
        writer.writeheader()
        writer.writerow({"account": "VISTA VERDE SMOKE SHOP", "subtotal": "697.80", "discount": "105.00", "order_date": "2026-09-03", "source_file": "a.pdf", "core": "592.80", "soga": "0", "flav": "0", "disc": "0", "bulk": "0"})
        writer.writerow({"account": "PINEBROOK CIGARS", "subtotal": "298.80", "discount": "0.00", "order_date": "2026-08-24", "source_file": "b.pdf", "core": "298.80", "soga": "0", "flav": "0", "disc": "0", "bulk": "0"})
    report_state.write_text(json.dumps({"as_of_date": "2026-09-08"}), encoding="utf-8")
    return new_accounts, transactions, report_state


def _history_frame(*rows: dict) -> pd.DataFrame:
    return pd.DataFrame(list(rows))


def test_new_ledger_overlay_promotes_o_to_current_c_and_adds_unmapped_accounts(tmp_path):
    new_accounts, transactions, report_state = _write_overlay_sources(tmp_path)
    history = _history_frame({
        "account": "VISTA VERDE SMOKE SHOP",
        "sales_2024": 0.0,
        "sales_2025": 0.0,
        "history_2024_2025": "REPORTED",
    })
    overlay = load_new_ledger_overlay(new_accounts, transactions, report_state, history)
    assert overlay["sales"] == 891.6
    assert {row["account"] for row in overlay["accounts"]} == {"VISTA VERDE SMOKE SHOP", "PINEBROOK CIGARS"}
    assert all(row["projected_tier_2026"] == "C" for row in overlay["accounts"])
    by_trend = {row["account"]: row["trend"] for row in overlay["accounts"]}
    assert by_trend["VISTA VERDE SMOKE SHOP"] == "REACTIVATED VS 2025"
    assert by_trend["PINEBROOK CIGARS"] == "2026 ACTIVE — PRIOR YEARS UNKNOWN"

    master = pd.DataFrame([{
        "Office Account": "CURRENT", "ACT Contact ID": "current", "Recommended Tier": "B",
        "YTD Sales": 5000, "Route Eligible": "YES", "Account Role": "Field Account",
        "ACT Company": "Current", "Match Status": "AUTO",
    }])
    ledger = pd.DataFrame([{"Account": "CURRENT", "Running Total": 5000, "Current Tier": "B"}])
    groups = {
        "San Diego": [
            {
                "id": "vistaverde-id",
                "company": "vista verde smoke shop",
                "idStatus": "Customer",
                "businessAddress": {
                    "line1": "1200 sample valley rd suite 12",
                    "city": "escondido",
                    "state": "CA",
                    "postalCode": "92025",
                    "latitude": 33.1192,
                    "longitude": -117.0864,
                },
            }
        ]
    }
    accounts = build_canonical_accounts(master, ledger, groups)
    accounts = apply_new_ledger_current(accounts, overlay, groups)
    current = accounts[accounts["is_current"]].set_index("account")

    assert "vista verde smoke shop" not in set(accounts.loc[~accounts["is_current"].astype(bool), "account"])
    assert current.loc["VISTA VERDE SMOKE SHOP", "status_code"] == "C"
    assert current.loc["VISTA VERDE SMOKE SHOP", "territory"] == "Southern California"
    assert current.loc["VISTA VERDE SMOKE SHOP", "current_sales"] == 592.8
    assert bool(current.loc["VISTA VERDE SMOKE SHOP", "is_supplemental"])
    assert bool(current.loc["VISTA VERDE SMOKE SHOP", "route_eligible"])
    assert current.loc["VISTA VERDE SMOKE SHOP", "recommended_action"] == "C ROTATION — FIELD STOP, NOT EVERY TRIP"
    assert not bool(current.loc["PINEBROOK CIGARS", "route_eligible"])
    assert current.loc["VISTA VERDE SMOKE SHOP", "act_contact_id"] == "vistaverde-id"
    assert current.loc["VISTA VERDE SMOKE SHOP", "trend"] == "REACTIVATED VS 2025"
    assert current.loc["PINEBROOK CIGARS", "trend"] == "2026 ACTIVE — PRIOR YEARS UNKNOWN"
    assert current.loc["PINEBROOK CIGARS", "status_code"] == "C"
    assert current.loc["PINEBROOK CIGARS", "territory"] == "Ungrouped / Other"
    assert current.loc["PINEBROOK CIGARS", "current_sales"] == 298.8
    assert current.loc["PINEBROOK CIGARS", "account_role"] == "Call-only — phone coverage, not a field stop"
    assert current.loc["VISTA VERDE SMOKE SHOP", "account_role"] != current.loc["PINEBROOK CIGARS", "account_role"]
    assert int(accounts["is_current"].sum()) == 3


def test_new_ledger_overlay_trend_uses_history_not_account_name(tmp_path):
    new_accounts, transactions, report_state = _write_overlay_sources(tmp_path)
    overlay = load_new_ledger_overlay(new_accounts, transactions, report_state)
    by_name = {row["account"]: row["trend"] for row in overlay["accounts"]}
    assert by_name["VISTA VERDE SMOKE SHOP"] == "2026 ACTIVE — PRIOR YEARS UNKNOWN"
    assert by_name["PINEBROOK CIGARS"] == "2026 ACTIVE — PRIOR YEARS UNKNOWN"

    reactivated = load_new_ledger_overlay(
        new_accounts, transactions, report_state,
        _history_frame({
            "account": "VISTA VERDE SMOKE SHOP",
            "sales_2024": 0.0,
            "sales_2025": 0.0,
            "history_2024_2025": "REPORTED",
        }),
    )
    by_name = {row["account"]: row["trend"] for row in reactivated["accounts"]}
    assert by_name["VISTA VERDE SMOKE SHOP"] == "REACTIVATED VS 2025"
    assert by_name["PINEBROOK CIGARS"] == "2026 ACTIVE — PRIOR YEARS UNKNOWN"

    compared = load_new_ledger_overlay(
        new_accounts, transactions, report_state,
        _history_frame({
            "account": "VISTA VERDE SMOKE SHOP",
            "sales_2024": 0.0,
            "sales_2025": 400.0,
            "history_2024_2025": "REPORTED",
        }),
    )
    by_name = {row["account"]: row["trend"] for row in compared["accounts"]}
    assert by_name["VISTA VERDE SMOKE SHOP"] == "ALREADY ABOVE FULL-YEAR 2025"

    unknown_positive = load_new_ledger_overlay(
        new_accounts, transactions, report_state,
        _history_frame({
            "account": "VISTA VERDE SMOKE SHOP",
            "sales_2024": 0.0,
            "sales_2025": 400.0,
            "history_2024_2025": "UNKNOWN — NOT IN SUPPLIED REPORT",
        }),
    )
    by_name = {row["account"]: row["trend"] for row in unknown_positive["accounts"]}
    assert by_name["VISTA VERDE SMOKE SHOP"] == "2026 ACTIVE — PRIOR YEARS UNKNOWN"


def test_new_ledger_overlay_does_not_duplicate_already_current_accounts(tmp_path):
    new_accounts, transactions, report_state = _write_overlay_sources(tmp_path)
    overlay = load_new_ledger_overlay(new_accounts, transactions, report_state)
    master = pd.DataFrame([{
        "Office Account": "PINEBROOK CIGARS", "ACT Contact ID": "pinebrook", "Recommended Tier": "C",
        "YTD Sales": 298.8, "Route Eligible": "YES", "Account Role": "Field Account",
        "ACT Company": "Pinebrook Cigars", "Match Status": "AUTO",
    }])
    ledger = pd.DataFrame([{"Account": "PINEBROOK CIGARS", "Running Total": 298.8, "Current Tier": "C"}])
    accounts = build_canonical_accounts(master, ledger, {})
    accounts = apply_new_ledger_current(accounts, overlay, {})
    pinebrook = accounts[accounts["account"].map(lambda value: str(value).upper()) == "PINEBROOK CIGARS"]
    assert len(pinebrook) == 1
    assert pinebrook.iloc[0]["account_key"] == "pinebrook"


def test_new_ledger_overlay_sales_reconcile_when_summary_includes_overlay_total(tmp_path):
    new_accounts, transactions, report_state = _write_overlay_sources(tmp_path)
    overlay = load_new_ledger_overlay(new_accounts, transactions, report_state)
    master = pd.DataFrame([{
        "Office Account": "CURRENT", "ACT Contact ID": "current", "Recommended Tier": "B",
        "YTD Sales": 2000, "Route Eligible": "YES", "Account Role": "Field",
        "ACT Company": "Current", "Match Status": "AUTO",
    }])
    ledger = pd.DataFrame([{"Account": "CURRENT", "Running Total": 2000, "Current Tier": "B"}])
    history = pd.DataFrame([
        {
            "account": "CURRENT", "account_norm": "CURRENT", "state": "CA",
            "current_shipping_master": "YES", "scope_class": "CURRENT SHIPPING MASTER",
            "sales_2024": 2000, "tier_2024": "C", "sales_2025": 2000, "tier_2025": "C",
            "sales_2026_ytd": 2000, "tier_2026_ytd": "C", "straight_line_2026_projection": 4000,
            "projected_tier_2026": "B", "trend": "PROJECTED BEHIND",
            "recommended_action": "PROTECT", "included_in_provisional_total": "YES",
            "history_2024_2025": "REPORTED", "source_type": "TEST", "evidence_source": "TEST",
        }
    ])
    accounts = apply_new_ledger_current(build_canonical_accounts(master, ledger, {}, history), overlay, {})
    summary = {"confirmed_2026_ytd": 2000, "new_ledger_current_sales": overlay["sales"]}
    checks = build_reconciliation_checks(accounts, master, ledger, history, summary, approved_satellite_ids=set())
    assert set(checks["status"]) == {"PASS"}
    assert annual_tier(592.8) == "C"
    assert date.fromisoformat("2026-09-08")

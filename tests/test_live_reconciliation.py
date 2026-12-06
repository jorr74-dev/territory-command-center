"""Opt-in integration gate: live private sources must reconcile to a locked canonical handoff.

This test binds the whole pipeline (Shipping master + ledger + ACT group cache +
canonical sales history + new-ledger overlay + geocode overrides) to locked,
operator-private totals.  The real source files, account identities and locked
dollar values are never committed, so the public repository carries only the
test logic.  It is skipped unless the operator supplies:

    TCC_LIVE_RECONCILIATION_EXPECTATIONS=<path to a private JSON file>

(and normally ``TCC_PRIVATE_IDENTITIES`` so the account-specific rules match the
live data).  The JSON provides source paths and every locked expectation; see
``_REQUIRED_KEYS`` below for the schema.
"""
from __future__ import annotations

import csv
import json
import os
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from territory_command_center.data_model import build_canonical_accounts
from territory_command_center.geocode_overrides import apply_geocode_overrides, load_geocode_overrides
from territory_command_center.metrics import build_territory_scorecards
from territory_command_center.new_ledger_overlay import apply_new_ledger_current, load_new_ledger_overlay
from territory_command_center.reconciliation import build_reconciliation_checks
from territory_command_center.sales_history import build_action_queues, load_sales_history
from territory_command_center.sources import load_cached_group_contacts, load_master_and_ledger


EXPECTATIONS_ENV = "TCC_LIVE_RECONCILIATION_EXPECTATIONS"
_REQUIRED_KEYS = {
    # source locations
    "master_path", "ledger_path", "group_cache_dir", "sales_history_manifest", "geocode_overrides_path",
    # locked canonical handoff
    "base_sales", "master_rows", "current_accounts", "provisional_2024_full_year", "provisional_2025_full_year",
    "straight_line_2026_projection", "check_count", "queue_counts", "tier_counts", "required_groups",
    # overlay fixture identities (accounts outside the Shipping master)
    "surviving_account",           # {"name", "opening_balance", "address", "city", "state", "zip", "order_gross", "act_contact_id"}
    "call_only_new_accounts",      # three names: phone-coverage accounts with no prior history
    "field_stop_account",          # {"name", "name_fragment", "act_contact_id", "territory", "trend"}
    "linked_call_only_account",    # {"name", "act_contact_id"} supplemental account with reviewed coordinates
    "superseded_account",          # legacy alias that must not be current
}


def _expectations() -> dict:
    location = os.getenv(EXPECTATIONS_ENV, "").strip()
    if not location:
        pytest.skip(f"live private sources not configured ({EXPECTATIONS_ENV} is unset)")
    path = Path(location)
    if not path.exists():
        pytest.skip(f"live private expectations file is not present: {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    missing = sorted(_REQUIRED_KEYS - set(payload))
    assert not missing, f"private expectations file is missing keys: {missing}"
    return payload


@pytest.fixture
def expectations() -> dict:
    return _expectations()


@pytest.fixture
def locked_overlay_sources(tmp_path, expectations):
    # Freeze only the evolving overlay; retain the real locked handoff integration.
    survivor = expectations["surviving_account"]
    survivor_name = survivor["name"]
    call_only = list(expectations["call_only_new_accounts"])
    field_stop = expectations["field_stop_account"]["name"]
    assert len(call_only) == 3
    names = [call_only[0], call_only[1], field_stop, call_only[2]]
    new_accounts = tmp_path / "new_accounts.csv"
    with new_accounts.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["account", "opening_balance", "address", "city", "state", "zip"])
        writer.writeheader()
        for name in names:
            writer.writerow({"account": name, "opening_balance": "0.00"})
        # Surviving identity: live opening balance + ledger orders.
        writer.writerow({"account": survivor_name, "opening_balance": survivor["opening_balance"], "address": survivor["address"],
                         "city": survivor["city"], "state": survivor["state"], "zip": survivor["zip"]})
    # Two discounted field-stop orders exercise aggregation, not one-row copying.
    orders = [(names[0], "850.00", "50.00"), (names[1], "298.80", "0.00"),
              (names[2], "400.00", "50.00"), (names[2], "347.80", "105.00"),
              (names[3], "700.80", "0.00"), (survivor_name, survivor["order_gross"], "0.00")]
    expected = {name: sum((Decimal(gross) - Decimal(discount) for account, gross, discount in orders if account == name), Decimal("0.00")) for name in names}
    expected[survivor_name] = Decimal(survivor["opening_balance"]) + Decimal(survivor["order_gross"])
    transactions = tmp_path / "transactions.csv"
    with transactions.open("w", encoding="utf-8", newline="") as handle:
        fields = ["account", "subtotal", "discount", "order_date", "source_file", "core", "soga", "flav", "disc", "bulk"]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for index, (name, gross, discount) in enumerate(orders):
            writer.writerow({"account": name, "subtotal": gross, "discount": discount,
                             "order_date": "2026-09-03", "source_file": f"fixture-{index}.pdf",
                             "core": str(Decimal(gross) - Decimal(discount)),
                             "soga": "0.00", "flav": "0.00", "disc": "0.00", "bulk": "0.00"})
    report_state = tmp_path / "current_report_state.json"
    report_state.write_text(json.dumps({"as_of_date": "2026-09-08"}), encoding="utf-8")
    return new_accounts, transactions, report_state, expected


def test_live_sources_reconcile_to_locked_canonical_handoff(locked_overlay_sources, expectations):
    new_accounts, transactions, report_state, expected_sales = locked_overlay_sources
    survivor = expectations["surviving_account"]
    survivor_name = survivor["name"]
    field_stop = expectations["field_stop_account"]
    linked = expectations["linked_call_only_account"]
    call_only_new = list(expectations["call_only_new_accounts"])
    expected_overlay_total = sum(expected_sales.values(), Decimal("0.00"))
    expected_current_total = Decimal(str(expectations["base_sales"])) + expected_overlay_total
    master, ledger = load_master_and_ledger(Path(expectations["master_path"]), Path(expectations["ledger_path"]))
    groups = load_cached_group_contacts(Path(expectations["group_cache_dir"]))
    history, summary = load_sales_history(Path(expectations["sales_history_manifest"]))
    overlay = load_new_ledger_overlay(new_accounts, transactions, report_state, history)
    accounts = build_canonical_accounts(master, ledger, groups, history)
    accounts = apply_new_ledger_current(accounts, overlay, groups)
    accounts = apply_geocode_overrides(accounts, load_geocode_overrides(Path(expectations["geocode_overrides_path"])))
    summary = {**summary, "new_ledger_current_sales": overlay["sales"]}
    scorecards = build_territory_scorecards(accounts).set_index("territory")
    checks = build_reconciliation_checks(accounts, master, ledger, history, summary)
    queues = build_action_queues(history)

    assert accounts["account_key"].is_unique
    assert len(master) == expectations["master_rows"]
    assert Decimal(str(overlay["sales"])) == expected_overlay_total
    assert {row["account"].upper(): Decimal(str(row["sales_2026_ytd"])) for row in overlay["accounts"]} == expected_sales
    assert int(accounts["is_current"].sum()) == expectations["current_accounts"]
    assert set(groups) >= set(expectations["required_groups"])
    assert accounts.loc[~accounts["is_current"], "current_sales"].eq(0).all()
    assert round(accounts.loc[accounts["is_current"], "current_sales"].sum(), 2) == float(expected_current_total)
    assert int(scorecards.loc["All Territories", "current_accounts"]) == expectations["current_accounts"]
    assert round(float(scorecards.loc["All Territories", "current_sales"]), 2) == float(expected_current_total)
    assert summary["provisional_2024_full_year"] == expectations["provisional_2024_full_year"]
    assert summary["provisional_2025_full_year"] == expectations["provisional_2025_full_year"]
    assert summary["straight_line_2026_projection"] == expectations["straight_line_2026_projection"]
    assert set(checks["status"]) == {"PASS"}
    assert len(checks) == expectations["check_count"]
    assert checks.set_index("check").loc["Approved satellite identity coverage", "observed"] == 0
    assert {name: len(rows) for name, rows in queues.items()} == expectations["queue_counts"]
    assert accounts.loc[accounts["is_current"], "status_code"].value_counts().to_dict() == expectations["tier_counts"]
    assert int(scorecards.loc["Southern California", "current_accounts"]) == accounts.query("territory == 'Southern California' and is_current")["account_key"].nunique()
    call_only = accounts.set_index("account").loc[[linked["name"], survivor_name, *call_only_new]]
    assert call_only["is_supplemental"].astype(bool).all()
    assert (~call_only["route_eligible"].astype(bool)).all()
    assert call_only.loc[[linked["name"], survivor_name], "latitude"].notna().all()
    assert call_only.loc[linked["name"], "act_contact_id"] == linked["act_contact_id"]
    assert call_only.loc[survivor_name, "act_contact_id"] == survivor["act_contact_id"]
    for name in call_only_new:
        assert call_only.loc[name, "account_role"] == "Call-only — phone coverage, not a field stop"
    assert call_only.loc[survivor_name, "state"] == survivor["state"]
    assert Decimal(str(call_only.loc[survivor_name, "current_sales"])) == expected_sales[survivor_name]
    assert expectations["superseded_account"] not in set(accounts.loc[accounts["is_current"], "account"])
    new_rows = accounts.set_index("account").loc[sorted(set(expected_sales) - {survivor_name})]
    assert new_rows["is_current"].astype(bool).all()
    assert new_rows["status_code"].eq("C").all()
    assert new_rows["is_supplemental"].astype(bool).all()
    stop = field_stop["name"]
    assert bool(new_rows.loc[stop, "route_eligible"])
    assert new_rows.loc[stop, "recommended_action"] == "C ROTATION — FIELD STOP, NOT EVERY TRIP"
    assert pd.notna(new_rows.loc[stop, "latitude"])
    assert float(new_rows.loc[stop, "current_sales"]) == float(expected_sales[stop])
    assert new_rows.loc[stop, "territory"] == field_stop["territory"]
    assert new_rows.loc[stop, "act_contact_id"] == field_stop["act_contact_id"]
    assert new_rows.loc[stop, "trend"] == field_stop["trend"]
    for name in call_only_new:
        assert new_rows.loc[name, "trend"] == "2026 ACTIVE — PRIOR YEARS UNKNOWN"
    fragment = field_stop.get("name_fragment") or stop
    assert not accounts.loc[~accounts["is_current"].astype(bool), "account"].str.contains(fragment, case=False, na=False, regex=False).any()

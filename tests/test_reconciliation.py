from __future__ import annotations

import pandas as pd
import pytest

from territory_command_center.data_model import CONFIRMED_CHAIN_SATELLITE_IDS
from territory_command_center.reconciliation import build_reconciliation_checks


@pytest.mark.parametrize("damage", ["none", "remove", "duplicate", "misidentity", "not_current", "all_removed"])
def test_approved_satellite_identity_authority(damage):
    parent = {"account_key": "parent", "is_current": True, "current_sales": 100.0,
              "status_code": "A", "route_eligible": True, "match_status": "AUTO"}
    satellites = [dict(parent, account_key=key, current_sales=0.0,
                       match_status="USER_CONFIRMED_SATELLITE")
                  for key in sorted(CONFIRMED_CHAIN_SATELLITE_IDS)]
    if damage == "remove":
        satellites.pop()
    elif damage == "duplicate":
        satellites[-1] = satellites[0].copy()
    elif damage == "misidentity":
        satellites[-1]["account_key"] = "unapproved"
    elif damage == "not_current":
        satellites[-1]["is_current"] = False
    elif damage == "all_removed":
        satellites = []
    checks = build_reconciliation_checks(
        pd.DataFrame([parent, *satellites]),
        pd.DataFrame([{"Office Account": "Parent"}]),
        pd.DataFrame([{"Running Total": 100.0}]),
    ).set_index("check")
    assert checks.loc["Current account membership", "expected"] == 1 + len(CONFIRMED_CHAIN_SATELLITE_IDS)
    if damage == "none":
        assert checks["status"].eq("PASS").all()
    else:
        assert checks.loc["Approved satellite identity coverage", "status"] == "FAIL"


def test_reconciliation_fails_when_confirmed_satellite_is_not_current():
    accounts = pd.DataFrame(
        [
            {
                "account_key": "parent", "is_current": True, "current_sales": 100.0,
                "status_code": "A", "route_eligible": False, "match_status": "AUTO",
            },
            {
                "account_key": "satellite", "is_current": False, "current_sales": 0.0,
                "status_code": "A", "route_eligible": True,
                "match_status": "USER_CONFIRMED_SATELLITE",
            },
        ]
    )
    master = pd.DataFrame([{"Office Account": "Parent"}])
    ledger = pd.DataFrame([{"Account": "Parent", "Running Total": 100.0}])

    checks = build_reconciliation_checks(
        accounts, master, ledger, approved_satellite_ids={"satellite"},
    ).set_index("check")

    assert checks.loc["Current account membership", "status"] == "FAIL"
    assert checks.loc["Current account membership", "observed"] == 1
    assert checks.loc["Current account membership", "expected"] == 2


def test_reconciliation_exposes_exact_differences_instead_of_silent_failure():
    accounts = pd.DataFrame(
        [
            {"account_key": "a", "is_current": True, "current_sales": 100.0, "status_code": "A", "route_eligible": True},
            {"account_key": "o", "is_current": False, "current_sales": 5.0, "status_code": "O", "route_eligible": False},
        ]
    )
    master = pd.DataFrame([{"Office Account": "A"}, {"Office Account": "Missing"}])
    ledger = pd.DataFrame([{"Account": "A", "Running Total": 120.0}])

    checks = build_reconciliation_checks(
        accounts, master, ledger, approved_satellite_ids=set(),
    ).set_index("check")

    assert checks.loc["Current account membership", "status"] == "FAIL"
    assert checks.loc["Current account membership", "difference"] == -1
    assert checks.loc["Current sales", "status"] == "FAIL"
    assert checks.loc["Current sales", "difference"] == -20.0
    assert checks.loc["Opportunity sales isolation", "status"] == "FAIL"
    assert checks.loc["A/B/C/NO SALES tier coverage", "status"] == "PASS"
    assert checks.loc["Route eligibility partition", "status"] == "PASS"

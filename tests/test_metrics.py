from __future__ import annotations

import pandas as pd

from territory_command_center.metrics import build_territory_scorecards


def test_scorecards_count_unique_accounts_and_never_double_count_flex_sales():
    accounts = pd.DataFrame(
        [
            {"account_key": "bo", "territory": "Southern California", "status_code": "A", "is_current": True, "current_sales": 20000.0, "route_eligible": True},
            {"account_key": "sd", "territory": "Southern California", "status_code": "B", "is_current": True, "current_sales": 5500.0, "route_eligible": True},
            {"account_key": "prospect", "territory": "Southern California", "status_code": "O", "is_current": False, "current_sales": 0.0, "route_eligible": False},
            {"account_key": "phx", "territory": "Phoenix", "status_code": "C", "is_current": True, "current_sales": 1000.0, "route_eligible": True},
        ]
    )

    actual = build_territory_scorecards(accounts).set_index("territory")

    socal = actual.loc["Southern California"]
    assert socal["universe_accounts"] == 3
    assert socal["current_accounts"] == 2
    assert socal["opportunities"] == 1
    assert socal["current_sales"] == 25500.0
    assert socal["tier_a"] == 1
    assert socal["tier_b"] == 1
    assert socal["tier_c"] == 0
    assert socal["active_penetration_pct"] == 66.7
    assert socal["route_ready"] == 2

    all_book = actual.loc["All Territories"]
    assert all_book["universe_accounts"] == 4
    assert all_book["current_accounts"] == 3
    assert all_book["current_sales"] == 26500.0

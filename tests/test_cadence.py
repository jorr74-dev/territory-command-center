from __future__ import annotations

import pandas as pd

from territory_command_center.cadence import (
    recommended_opportunity_slots,
    select_trip_accounts,
    sync_recommended_opportunity_slots,
)


def test_trip_selection_protects_ab_and_rotates_c_accounts_deterministically():
    accounts = pd.DataFrame(
        [
            {"account_key": "a", "account": "A", "status_code": "A", "is_current": True, "route_eligible": True, "current_sales": 10000.0},
            {"account_key": "b", "account": "B", "status_code": "B", "is_current": True, "route_eligible": True, "current_sales": 5000.0},
            {"account_key": "c1", "account": "C1", "status_code": "C", "is_current": True, "route_eligible": True, "current_sales": 2000.0},
            {"account_key": "c2", "account": "C2", "status_code": "C", "is_current": True, "route_eligible": True, "current_sales": 1000.0},
            {"account_key": "o", "account": "O", "status_code": "O", "is_current": False, "route_eligible": False, "current_sales": 0.0},
        ]
    )

    cycle_zero = select_trip_accounts(accounts, max_stops=3, cycle_index=0)
    cycle_one = select_trip_accounts(accounts, max_stops=3, cycle_index=1)

    assert set(cycle_zero["account_key"]) >= {"a", "b"}
    assert set(cycle_one["account_key"]) >= {"a", "b"}
    assert len(cycle_zero) == 3
    assert len(cycle_one) == 3
    assert set(cycle_zero["account_key"]) != set(cycle_one["account_key"])
    assert not cycle_zero["account_key"].eq("o").any()
    assert set(cycle_zero["selection_reason"]) >= {"A account — protected", "B account — regular coverage"}


def test_required_account_is_kept_even_when_normal_capacity_is_full():
    accounts = pd.DataFrame(
        [
            {"account_key": "a", "account": "A", "status_code": "A", "is_current": True, "route_eligible": True, "current_sales": 10000.0},
            {"account_key": "o", "account": "Opportunity", "status_code": "O", "is_current": False, "route_eligible": False, "current_sales": 0.0},
        ]
    )

    selected = select_trip_accounts(accounts, max_stops=1, required_keys={"o"})

    assert selected["account_key"].tolist() == ["o"]
    assert selected.iloc[0]["selection_reason"] == "Required appointment/manual inclusion"


def test_overdue_c_account_beats_normal_rotation_order():
    accounts = pd.DataFrame(
        [
            {"account_key": "a", "account": "A", "status_code": "A", "is_current": True, "route_eligible": True, "current_sales": 10000.0, "coverage_state": "COVERED", "coverage_debt_days": 0},
            {"account_key": "c-covered", "account": "Covered C", "status_code": "C", "is_current": True, "route_eligible": True, "current_sales": 2000.0, "coverage_state": "COVERED", "coverage_debt_days": 0},
            {"account_key": "c-overdue", "account": "Overdue C", "status_code": "C", "is_current": True, "route_eligible": True, "current_sales": 1000.0, "coverage_state": "OVERDUE", "coverage_debt_days": 45},
        ]
    )

    selected = select_trip_accounts(accounts, max_stops=2, cycle_index=0)

    assert selected["account_key"].tolist() == ["a", "c-overdue"]
    assert selected.iloc[1]["selection_reason"] == "C account — overdue coverage"


def test_historical_ab_current_c_is_protected_before_ordinary_c_rotation():
    accounts = pd.DataFrame(
        [
            {"account_key": "a", "account": "A", "status_code": "A", "is_current": True, "route_eligible": True, "current_sales": 10000.0, "historical_protection": True},
            {"account_key": "former-b", "account": "Former B", "status_code": "C", "is_current": True, "route_eligible": True, "current_sales": 2000.0, "historical_protection": True},
            {"account_key": "ordinary-c", "account": "Ordinary C", "status_code": "C", "is_current": True, "route_eligible": True, "current_sales": 2500.0, "historical_protection": False},
            {"account_key": "historical-only", "account": "Historical only", "status_code": "C", "is_current": False, "route_eligible": False, "current_sales": 0.0, "historical_protection": True},
        ]
    )

    selected = select_trip_accounts(accounts, max_stops=2)

    assert selected["account_key"].tolist() == ["a", "former-b"]
    assert selected.iloc[1]["selection_reason"] == "Historical A/B — protect/recover"
    assert "historical-only" not in set(selected["account_key"])


def test_supplemental_current_account_cannot_enter_normal_trip_selection():
    accounts = pd.DataFrame([
        {"account_key": "shipping", "account": "Shipping", "status_code": "B", "is_current": True, "is_supplemental": False, "route_eligible": True, "current_sales": 5000.0},
        {"account_key": "supplemental", "account": "Supplemental", "status_code": "A", "is_current": True, "is_supplemental": True, "route_eligible": False, "current_sales": 30000.0},
    ])

    selected = select_trip_accounts(accounts, max_stops=2)

    assert selected["account_key"].tolist() == ["shipping"]


def test_route_eligible_overlay_c_rotates_into_trip_not_every_stop():
    accounts = pd.DataFrame([
        {"account_key": "shipping-a", "account": "Shipping A", "status_code": "A", "is_current": True, "is_supplemental": False, "route_eligible": True, "current_sales": 10000.0, "historical_protection": False},
        {"account_key": "vistaverde", "account": "VISTA VERDE SMOKE SHOP", "status_code": "C", "is_current": True, "is_supplemental": True, "route_eligible": True, "current_sales": 592.8, "historical_protection": False},
        {"account_key": "pinebrook", "account": "PINEBROOK CIGARS", "status_code": "C", "is_current": True, "is_supplemental": True, "route_eligible": False, "current_sales": 298.8, "historical_protection": False},
    ])

    selected = select_trip_accounts(accounts, max_stops=2)

    assert selected["account_key"].tolist() == ["shipping-a", "vistaverde"]
    assert selected.iloc[1]["selection_reason"] == "C account — rotational coverage"
    assert "pinebrook" not in set(selected["account_key"])


def test_chain_satellites_are_field_stops_and_do_not_duplicate_parent_sales():
    accounts = pd.DataFrame([
        {"account_key": "field-a", "account": "Field A", "status_code": "A", "is_current": True, "is_supplemental": False, "route_eligible": True, "current_sales": 10000.0},
        {"account_key": "satellite", "account": "Cigars on Elm", "status_code": "A", "is_current": True, "is_supplemental": False, "route_eligible": True, "match_status": "USER_CONFIRMED_SATELLITE", "current_sales": 0.0},
        {"account_key": "gulfside", "account": "Gulfside", "status_code": "B", "is_current": True, "is_supplemental": True, "route_eligible": False, "current_sales": 2540.30},
    ])

    selected = select_trip_accounts(accounts, max_stops=3)

    assert selected["account_key"].tolist() == ["field-a", "satellite"]


def test_opportunity_slots_prefer_mapped_accounts_over_unroutable_rows():
    accounts = pd.DataFrame([
        {"account_key": "current", "account": "Current", "status_code": "B", "is_current": True, "route_eligible": True, "current_sales": 5000.0, "latitude": 33.0, "longitude": -117.0},
        {"account_key": "o-missing", "account": "A Missing", "status_code": "O", "is_current": False, "route_eligible": False, "current_sales": 0.0, "latitude": None, "longitude": None},
        {"account_key": "o-mapped", "account": "Z Mapped", "status_code": "O", "is_current": False, "route_eligible": False, "current_sales": 0.0, "latitude": 33.1, "longitude": -117.1},
    ])

    selected = select_trip_accounts(accounts, max_stops=2, opportunity_slots=1)

    assert selected["account_key"].tolist() == ["current", "o-mapped"]


def test_full_route_opportunity_default_fills_the_actual_capacity_shortage():
    assert recommended_opportunity_slots(current_route_count=0, capacity=20) == 20
    assert recommended_opportunity_slots(current_route_count=7, capacity=20) == 13
    assert recommended_opportunity_slots(current_route_count=25, capacity=20) == 0

    accounts = pd.DataFrame([
        {
            "account_key": f"o-{index}", "account": f"Opportunity {index}", "status_code": "O",
            "is_current": False, "route_eligible": False, "current_sales": 0.0,
            "latitude": 32.0 + index / 100.0, "longitude": -117.0,
        }
        for index in range(20)
    ])
    selected = select_trip_accounts(
        accounts,
        max_stops=20,
        opportunity_slots=recommended_opportunity_slots(current_route_count=0, capacity=20),
    )
    assert len(selected) == 20


def test_dynamic_opportunity_default_tracks_capacity_until_user_overrides():
    session: dict[str, object] = {}
    assert sync_recommended_opportunity_slots(
        session, key="slots", current_route_count=7, capacity=20,
    ) == 13
    assert sync_recommended_opportunity_slots(
        session, key="slots", current_route_count=7, capacity=25,
    ) == 18

    session["slots"] = 4
    assert sync_recommended_opportunity_slots(
        session, key="slots", current_route_count=7, capacity=30,
    ) == 4

    session["slots"] = 99
    assert sync_recommended_opportunity_slots(
        session, key="slots", current_route_count=7, capacity=20,
    ) == 20

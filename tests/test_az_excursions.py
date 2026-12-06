from __future__ import annotations

import pandas as pd

from territory_command_center.az_excursions import (
    AZ_NM,
    AZ_ONLY,
    AZ_VEGAS,
    classify_home_week_excursion,
    excursion_anchors,
    plan_arizona_home_week,
    planner_choices,
    split_home_week_capacity,
    finalize_trip_selection,
)
from territory_command_center.forward_calendar import build_forward_calendar
from territory_command_center.territory_sync import (
    build_synced_territory_calendar,
    classify_territory_title,
)


def _account(**overrides) -> dict:
    row = {
        "account_key": "k",
        "account": "Account",
        "territory": "Phoenix",
        "status_code": "B",
        "current_sales": 4000.0,
        "is_current": True,
        "route_eligible": True,
    }
    row.update(overrides)
    return row


def test_az_nm_sunday_title_is_arizona_home_with_nm_excursion():
    assert classify_territory_title("AZ/NM MNO345") == "Arizona"
    assert classify_home_week_excursion("AZ/NM MNO345") == AZ_NM


def test_plain_az_and_dedicated_nm_titles_stay_distinct():
    assert classify_territory_title("AZ") == "Arizona"
    assert classify_home_week_excursion("AZ") == AZ_ONLY
    assert classify_territory_title("NM MNO345") == "New Mexico"
    assert classify_home_week_excursion("NM MNO345") == AZ_ONLY


def test_vegas_overlay_titles_stay_arizona_home_weeks():
    assert classify_territory_title("AZ/Vegas") == "Arizona"
    assert classify_home_week_excursion("AZ/Vegas") == AZ_VEGAS
    assert classify_territory_title("AZ/Nica Tour Sample Lounge") == "Nicaragua"


def test_planner_offers_exactly_the_three_home_week_choices():
    assert [choice[0] for choice in planner_choices()] == [AZ_ONLY, AZ_VEGAS, AZ_NM]


def test_home_week_capacity_keeps_four_days_and_splits_excursions():
    assert split_home_week_capacity(AZ_ONLY) == {
        "field_days": 4,
        "arizona_days": 4,
        "excursion_days": 0,
        "arizona_stops": 20,
        "excursion_stops": 0,
    }
    vegas = split_home_week_capacity(AZ_VEGAS, stops_per_day=5)
    assert vegas["field_days"] == 4
    assert vegas["arizona_days"] == 2
    assert vegas["excursion_days"] == 2
    assert vegas["arizona_stops"] == 10
    assert vegas["excursion_stops"] == 10


def test_vegas_plan_locks_silver_spur_and_does_not_consume_an_out_week():
    accounts = pd.DataFrame(
        [
            _account(account_key="phx-a", account="Phoenix A", status_code="A", current_sales=9000),
            _account(account_key="phx-b", account="Phoenix B", status_code="B", current_sales=4000),
            _account(account_key="tc", account="Silver Spur Cigar Lounge", territory="Ungrouped / Other", status_code="C", current_sales=500),
            _account(account_key="nm-1", account="Albuquerque Shop", territory="New Mexico", status_code="B", current_sales=3500),
            _account(account_key="vegas-o", account="Las Vegas Prospect", territory="Ungrouped / Other", status_code="O", current_sales=0, is_current=False),
        ]
    )

    plan = plan_arizona_home_week(accounts, AZ_VEGAS, opportunity_slots=3)

    assert plan["mode"] == AZ_VEGAS
    assert plan["consumes_out_week"] is False
    assert plan["anchors"] == excursion_anchors(AZ_VEGAS)
    assert "tc" in set(plan["selected"]["account_key"])
    assert "nm-1" not in set(plan["selected"]["account_key"])
    vegas_rows = plan["selected"][plan["selected"]["excursion_leg"].eq("Las Vegas")]
    assert set(vegas_rows["account_key"]) >= {"tc"}
    assert (vegas_rows["account_key"].eq("tc") | vegas_rows["status_code"].eq("O")).all()


def test_nm_plan_uses_new_mexico_current_accounts_for_two_days_only():
    accounts = pd.DataFrame(
        [
            _account(account_key="phx-a", account="Phoenix A", status_code="A", current_sales=9000),
            _account(account_key="nm-a", account="NM A", territory="New Mexico", status_code="A", current_sales=9000),
            _account(account_key="nm-b", account="NM B", territory="New Mexico", status_code="B", current_sales=3500),
            _account(account_key="nm-c", account="NM C", territory="New Mexico", status_code="C", current_sales=800),
        ]
    )

    plan = plan_arizona_home_week(accounts, AZ_NM)

    assert plan["capacity"]["excursion_days"] == 2
    nm_rows = plan["selected"][plan["selected"]["excursion_leg"].eq("New Mexico")]
    assert set(nm_rows["account_key"]) <= {"nm-a", "nm-b", "nm-c"}
    assert "nm-a" in set(nm_rows["account_key"])
    assert plan["anchors"]["end_label"] == "ABQ airport"


def test_sync_treats_az_nm_as_home_week_unless_override_forces_historical_out():
    tasks = [
        {
            "id": "nm-title",
            "startTime": "2026-08-09T19:00:00+00:00",
            "activityTypeName": "To-do",
            "subject": "AZ/NM MNO345",
        }
    ]
    calendar, issues = build_synced_territory_calendar(tasks, overrides={}, fallback=pd.DataFrame())
    row = calendar.iloc[0]
    assert issues.empty
    assert row["primary_territory"] == "Arizona"
    assert row["rhythm_state"] == "BACK / HOME"
    assert row["excursion"] == AZ_NM

    overridden, _ = build_synced_territory_calendar(
        tasks,
        overrides={"2026-08-09": {"primary_territory": "New Mexico", "reason": "Historical Albuquerque week"}},
        fallback=pd.DataFrame(),
    )
    assert overridden.iloc[0]["primary_territory"] == "New Mexico"
    assert overridden.iloc[0]["rhythm_state"] == "OUT"
    assert overridden.iloc[0]["excursion"] == AZ_ONLY


def test_forward_calendar_never_projects_a_dedicated_new_mexico_out_week():
    booked = pd.DataFrame(
        [
            {"week_of": "2026-08-16", "primary_territory": "Northern California", "rhythm_state": "OUT", "raw_title": "Norcal", "overlay": "", "excursion": AZ_ONLY},
            {"week_of": "2026-08-23", "primary_territory": "Arizona", "rhythm_state": "BACK / HOME", "raw_title": "AZ", "overlay": "", "excursion": AZ_ONLY},
            {"week_of": "2026-08-30", "primary_territory": "San Diego", "rhythm_state": "OUT", "raw_title": "San Diego", "overlay": "", "excursion": AZ_ONLY},
            {"week_of": "2026-09-06", "primary_territory": "Arizona", "rhythm_state": "BACK / HOME", "raw_title": "AZ", "overlay": "", "excursion": AZ_ONLY},
            {"week_of": "2026-09-13", "primary_territory": "Colorado", "rhythm_state": "OUT", "raw_title": "Colo", "overlay": "", "excursion": AZ_ONLY},
            {"week_of": "2026-09-20", "primary_territory": "Los Angeles", "rhythm_state": "OUT", "raw_title": "LA", "overlay": "", "excursion": AZ_ONLY},
            {"week_of": "2026-09-27", "primary_territory": "Arizona", "rhythm_state": "BACK / HOME", "raw_title": "AZ", "overlay": "", "excursion": AZ_ONLY},
        ]
    )
    result = build_forward_calendar(
        booked,
        coverage=pd.DataFrame(),
        schedule=pd.DataFrame(),
        as_of=pd.Timestamp("2026-08-22").date(),
        through=pd.Timestamp("2026-11-15").date(),
    )
    projected = result[result["plan_status"].eq("PROJECTED")]
    assert "New Mexico" not in set(projected["primary_territory"])
    home = result[result["primary_territory"].eq("Arizona")]
    assert set(home["excursion"]) <= {AZ_ONLY, AZ_VEGAS, AZ_NM}
    assert set(home["rhythm_state"]) == {"BACK / HOME"}


def test_finalize_keeps_excursion_roster_instead_of_reselecting():
    accounts = pd.DataFrame(
        [
            _account(account_key="phx-a", account="Phoenix A", status_code="A", current_sales=9000),
            _account(account_key="phx-b", account="Phoenix B", status_code="B", current_sales=4000),
            _account(account_key="tc", account="Silver Spur Cigar Lounge", territory="Ungrouped / Other", status_code="C", current_sales=500),
            _account(account_key="vegas-o", account="Desert Prospect", territory="Ungrouped / Other", city="Las Vegas", state="NV", status_code="O", current_sales=0, is_current=False),
            _account(account_key="ungrouped-leak", account="Random Ungrouped", territory="Ungrouped / Other", status_code="B", current_sales=3500),
        ]
    )

    selected = finalize_trip_selection(
        accounts,
        mode=AZ_VEGAS,
        days=4,
        stops_per_day=5,
        cycle_index=0,
        opportunity_slots=0,
        required_keys=set(),
    )

    keys = set(selected["account_key"])
    assert "tc" in keys
    assert "vegas-o" in keys
    assert "ungrouped-leak" not in keys
    assert selected.loc[selected["account_key"].eq("tc"), "excursion_leg"].iloc[0] == "Las Vegas"


def test_vegas_plan_uses_las_vegas_zone_opportunities():
    accounts = pd.DataFrame(
        [
            _account(account_key="phx-a", account="Phoenix A", status_code="A", current_sales=9000),
            _account(account_key="tc", account="Silver Spur Cigar Lounge", territory="Las Vegas", status_code="C", current_sales=2360.75),
            _account(account_key="vegas-o", account="Solara", territory="Las Vegas", city="Las Vegas", state="NV", status_code="O", current_sales=0, is_current=False),
            _account(account_key="phx-o", account="Phoenix Prospect", territory="Phoenix", status_code="O", current_sales=0, is_current=False),
        ]
    )

    plan = plan_arizona_home_week(accounts, AZ_VEGAS, opportunity_slots=8)
    vegas_rows = plan["selected"][plan["selected"]["excursion_leg"].eq("Las Vegas")]
    assert set(vegas_rows["account_key"]) >= {"tc", "vegas-o"}
    assert "phx-o" not in set(vegas_rows["account_key"])


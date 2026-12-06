from __future__ import annotations

from datetime import date

import pandas as pd

from territory_command_center.forward_calendar import (
    build_forward_calendar,
    infer_rhythm_anchor,
)


def _booked_calendar() -> pd.DataFrame:
    weeks = [
        ("2026-08-16", "Northern California", "OUT"),
        ("2026-08-23", "Arizona", "BACK / HOME"),
        ("2026-08-30", "San Diego", "OUT"),
        ("2026-09-06", "Arizona", "BACK / HOME"),
        ("2026-09-13", "Colorado", "OUT"),
        ("2026-09-20", "Los Angeles", "OUT"),
        ("2026-09-27", "Arizona", "BACK / HOME"),
    ]
    return pd.DataFrame(
        [
            {
                "week_of": week,
                "primary_territory": territory,
                "rhythm_state": rhythm,
                "raw_title": territory,
                "overlay": "",
                "expenses": "",
            }
            for week, territory, rhythm in weeks
        ]
    )


def test_infer_rhythm_anchor_finds_latest_exact_seven_week_sequence():
    assert infer_rhythm_anchor(_booked_calendar()) == date(2026, 8, 16)


def test_forward_calendar_preserves_booked_weeks_and_rotates_standard_road_regions():
    result = build_forward_calendar(
        _booked_calendar(),
        coverage=pd.DataFrame(),
        schedule=pd.DataFrame(),
        as_of=date(2026, 8, 22),
        through=date(2026, 11, 15),
    ).set_index("week_of")

    assert result.loc["2026-08-23", "plan_status"] == "BOOKED"
    assert result.loc["2026-08-23", "primary_territory"] == "Arizona"
    expected = {
        "2026-10-04": "Northern California",
        "2026-10-11": "Arizona",
        "2026-10-18": "San Diego",
        "2026-10-25": "Arizona",
        "2026-11-01": "Colorado",
        "2026-11-08": "Los Angeles",
        "2026-11-15": "Arizona",
    }
    assert result.loc[list(expected), "primary_territory"].to_dict() == expected
    assert set(result.loc[list(expected), "plan_status"]) == {"PROJECTED"}
    assert result.loc["2026-10-04", "trip_start"] == "2026-10-06"
    assert result.loc["2026-10-04", "trip_end"] == "2026-10-09"


def test_forward_calendar_adds_due_accounts_meetings_and_rhythm_exceptions():
    calendar = _booked_calendar()
    calendar.loc[calendar["week_of"] == "2026-09-06", ["primary_territory", "rhythm_state"]] = ["New Mexico", "OUT"]
    coverage = pd.DataFrame(
        [
            {"account_key": "nc-due", "territory": "Northern California", "coverage_state": "OVERDUE", "next_due_date": "2026-09-01"},
            {"account_key": "nc-later", "territory": "Northern California", "coverage_state": "COVERED", "next_due_date": "2026-12-01"},
            {"account_key": "sd-never", "territory": "Southern California", "coverage_state": "NO VERIFIED VISIT", "next_due_date": ""},
        ]
    )
    schedule = pd.DataFrame(
        [
            {"activity_id": "m1", "territory": "Northern California", "local_date": "2026-10-06", "is_field_appointment": True, "is_cleared": False},
            {"activity_id": "c1", "territory": "Northern California", "local_date": "2026-10-07", "is_field_appointment": False, "is_cleared": False},
        ]
    )

    result = build_forward_calendar(
        calendar,
        coverage=coverage,
        schedule=schedule,
        as_of=date(2026, 8, 22),
        through=date(2026, 10, 11),
    ).set_index("week_of")

    assert bool(result.loc["2026-09-06", "rhythm_exception"]) is True
    assert result.loc["2026-10-04", "due_accounts"] == 1
    assert result.loc["2026-10-04", "fixed_meetings"] == 1
    assert result.loc["2026-08-30", "due_accounts"] == 1


def test_forward_calendar_flags_major_holiday_collision_weeks_without_silently_moving_them():
    result = build_forward_calendar(
        _booked_calendar(),
        coverage=pd.DataFrame(),
        schedule=pd.DataFrame(),
        as_of=date(2026, 8, 22),
        through=date(2026, 12, 31),
    ).set_index("week_of")

    assert result.loc["2026-11-22", "holiday_collision"] == "Thanksgiving"
    assert result.loc["2026-12-20", "holiday_collision"] == "Christmas Day"
    assert result.loc["2026-12-27", "holiday_collision"] == "New Year's Day"
    assert result.loc["2026-11-22", "primary_territory"] == "Northern California"


def test_forward_calendar_splits_southern_california_due_counts_by_route_zone():
    coverage = pd.DataFrame(
        [
            {"account_key": "la", "territory": "Southern California", "route_zones": ("L.A.",), "coverage_state": "OVERDUE", "next_due_date": "2026-08-01"},
            {"account_key": "sd", "territory": "Southern California", "route_zones": ("San Diego",), "coverage_state": "OVERDUE", "next_due_date": "2026-08-01"},
            {"account_key": "flex", "territory": "Southern California", "route_zones": ("L.A.", "San Diego"), "coverage_state": "OVERDUE", "next_due_date": "2026-08-01"},
        ]
    )

    result = build_forward_calendar(
        _booked_calendar(),
        coverage=coverage,
        schedule=pd.DataFrame(),
        as_of=date(2026, 8, 22),
        through=date(2026, 9, 27),
    ).set_index("week_of")

    assert result.loc["2026-08-30", "due_accounts"] == 2
    assert result.loc["2026-09-20", "due_accounts"] == 2


def test_christmas_and_new_year_are_home_vacation_weeks_that_pause_the_rotation():
    result = build_forward_calendar(
        _booked_calendar(),
        coverage=pd.DataFrame(),
        schedule=pd.DataFrame(),
        as_of=date(2026, 8, 22),
        through=date(2027, 1, 31),
    ).set_index("week_of")

    assert result.loc["2026-12-20", ["plan_status", "rhythm_state", "primary_territory"]].tolist() == ["VACATION", "BACK / HOME", "Arizona"]
    assert result.loc["2026-12-27", ["plan_status", "rhythm_state", "primary_territory"]].tolist() == ["VACATION", "BACK / HOME", "Arizona"]
    assert result.loc["2027-01-03", "primary_territory"] == "Colorado"
    assert result.loc["2027-01-10", "primary_territory"] == "Los Angeles"
    assert result.loc["2027-01-17", "rhythm_state"] == "BACK / HOME"

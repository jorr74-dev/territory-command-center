from __future__ import annotations

from datetime import date

import pandas as pd
from openpyxl import Workbook

from territory_command_center.coverage import (
    build_coverage_status,
    build_territory_cadence_summary,
    build_weekly_coverage_rhythm,
    extract_visit_history,
    load_weekly_territory_calendar,
    revisit_interval_summary,
)


def _accounts() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"account_key": "a", "account": "Alpha", "territory": "Phoenix", "status_code": "A", "state": "AZ", "is_current": True, "current_sales": 10000},
            {"account_key": "b", "account": "Bravo", "territory": "Phoenix", "status_code": "B", "state": "AZ", "is_current": True, "current_sales": 5000},
            {"account_key": "c", "account": "Charlie", "territory": "Tucson", "status_code": "C", "state": "AZ", "is_current": True, "current_sales": 1000},
            {"account_key": "opp", "account": "Opportunity", "territory": "Phoenix", "status_code": "O", "state": "AZ", "is_current": False, "current_sales": 0},
        ]
    )


def test_visit_history_requires_explicit_in_person_language_and_keeps_note_evidence():
    notes = {
        "a": [
            {"id": "visit-old", "displayDate": "2026-07-01T17:00:00+00:00", "noteText": "\ufeffMet with Adam and took an order."},
            {"id": "phone", "displayDate": "2026-08-10T17:00:00+00:00", "noteText": "Spoke with Adam and set apt."},
            {"id": "visit-new", "displayDate": "2026-08-20T17:00:00+00:00", "noteText": "stopped by and saw Adam at the shop."},
        ],
        "b": [
            {"id": "scheduled", "displayDate": "2026-08-21T17:00:00+00:00", "noteText": "Meeting scheduled for next week."},
        ],
    }

    visits = extract_visit_history(notes, _accounts())

    assert visits["note_id"].tolist() == ["visit-old", "visit-new"]
    assert visits["account_key"].tolist() == ["a", "a"]
    assert visits["visit_date"].tolist() == ["2026-07-01", "2026-08-20"]
    assert visits.iloc[-1]["evidence"] == "stopped by and saw Adam at the shop."


def test_coverage_status_tracks_last_visit_due_state_and_debt_without_counting_opportunities():
    visits = pd.DataFrame(
        [
            {"account_key": "a", "visit_date": "2026-08-01"},
            {"account_key": "b", "visit_date": "2026-06-01"},
        ]
    )

    status = build_coverage_status(
        _accounts(),
        visits,
        as_of=date(2026, 8, 22),
        cadence_days={"A": 30, "B": 60, "C": 90},
    ).set_index("account_key")

    assert set(status.index) == {"a", "b", "c"}
    assert status.loc["a", "last_visit_date"] == "2026-08-01"
    assert status.loc["a", "coverage_state"] == "DUE ≤30D"
    assert status.loc["a", "coverage_debt_days"] == 0
    assert status.loc["b", "coverage_state"] == "OVERDUE"
    assert status.loc["b", "coverage_debt_days"] == 22
    assert status.loc["c", "coverage_state"] == "NO VERIFIED VISIT"


def test_supplemental_current_accounts_are_not_field_cadence_targets():
    accounts = pd.DataFrame([
        {"account_key": "shipping", "account": "Shipping", "status_code": "B", "is_current": True, "is_supplemental": False, "territory": "Phoenix", "current_sales": 5000.0},
        {"account_key": "supplemental", "account": "Supplemental", "status_code": "A", "is_current": True, "is_supplemental": True, "territory": "Ungrouped / Other", "current_sales": 30000.0},
    ])

    actual = build_coverage_status(
        accounts, pd.DataFrame(), as_of=date(2026, 8, 24), cadence_days={"A": 42, "B": 42, "C": 42}
    )

    assert actual["account_key"].tolist() == ["shipping"]


def test_call_only_and_non_route_accounts_are_not_field_cadence_targets():
    accounts = pd.DataFrame([
        {"account_key": "field", "account": "Field", "status_code": "B", "is_current": True, "is_supplemental": False, "route_eligible": True, "match_status": "AUTO", "territory": "Phoenix", "current_sales": 5000.0},
        {"account_key": "satellite", "account": "Satellite", "status_code": "A", "is_current": True, "is_supplemental": False, "route_eligible": True, "match_status": "USER_CONFIRMED_SATELLITE", "territory": "Colorado", "current_sales": 0.0},
        {"account_key": "gulfside", "account": "Gulfside", "status_code": "B", "is_current": True, "is_supplemental": True, "route_eligible": False, "match_status": "SUPPLEMENTAL_CONFIRMED", "territory": "Ungrouped / Other", "current_sales": 2540.30},
        {"account_key": "wy", "account": "Wyoming", "status_code": "A", "is_current": True, "is_supplemental": False, "route_eligible": False, "match_status": "UNMATCHED", "territory": "Ungrouped / Other", "current_sales": 6890.20},
    ])

    actual = build_coverage_status(
        accounts, pd.DataFrame(), as_of=date(2026, 8, 24), cadence_days={"A": 42, "B": 42, "C": 42}
    )

    assert set(actual["account_key"]) == {"field", "satellite"}


def test_route_eligible_overlay_field_stop_is_a_cadence_target():
    accounts = pd.DataFrame([
        {"account_key": "field", "account": "Field", "status_code": "B", "is_current": True, "is_supplemental": False, "route_eligible": True, "match_status": "AUTO", "territory": "Southern California", "current_sales": 5000.0},
        {"account_key": "vistaverde", "account": "VISTA VERDE SMOKE SHOP", "status_code": "C", "is_current": True, "is_supplemental": True, "route_eligible": True, "match_status": "NEW_LEDGER_CONFIRMED", "territory": "Southern California", "current_sales": 592.8},
        {"account_key": "pinebrook", "account": "PINEBROOK CIGARS", "status_code": "C", "is_current": True, "is_supplemental": True, "route_eligible": False, "match_status": "NEW_LEDGER_CONFIRMED", "territory": "Ungrouped / Other", "current_sales": 298.8},
    ])

    actual = build_coverage_status(
        accounts, pd.DataFrame(), as_of=date(2026, 8, 24), cadence_days={"A": 42, "B": 42, "C": 42}
    )

    assert set(actual["account_key"]) == {"field", "vistaverde"}


def test_territory_summary_converts_cadence_to_field_days_and_normal_four_day_trips():
    visits = pd.DataFrame(
        [
            {"account_key": "a", "visit_date": "2026-08-01"},
            {"account_key": "b", "visit_date": "2026-06-01"},
        ]
    )
    status = build_coverage_status(
        _accounts(),
        visits,
        as_of=date(2026, 8, 22),
        cadence_days={"A": 90, "B": 180, "C": 365},
    )

    summary = build_territory_cadence_summary(status, accounts_per_day=5, field_days_per_trip=4).set_index("territory")

    assert summary.loc["Phoenix", "annual_visit_target"] == 8
    assert summary.loc["Phoenix", "annual_field_days"] == 2
    assert summary.loc["Phoenix", "normal_four_day_trips"] == 1
    assert summary.loc["Tucson", "annual_visit_target"] == 1


def test_weekly_rhythm_distinguishes_road_weeks_from_back_home_weeks():
    visits = pd.DataFrame(
        [
            {"visit_date": "2026-01-06", "account_key": "a", "territory": "Phoenix"},
            {"visit_date": "2026-01-13", "account_key": "b", "territory": "Southern California"},
            {"visit_date": "2026-01-27", "account_key": "c", "territory": "Colorado"},
        ]
    )

    rhythm = build_weekly_coverage_rhythm(visits, as_of=date(2026, 1, 28))

    assert rhythm["week_of"].tolist() == ["2026-01-05", "2026-01-12", "2026-01-19", "2026-01-26"]
    assert rhythm["rhythm_state"].tolist() == ["BACK / HOME", "OUT", "BACK / HOME", "OUT"]
    assert rhythm["accounts_visited"].tolist() == [1, 1, 0, 1]


def test_revisit_interval_summary_measures_actual_year_to_date_spacing():
    visits = pd.DataFrame(
        [
            {"visit_date": "2026-01-06", "account_key": "a"},
            {"visit_date": "2026-02-17", "account_key": "a"},
            {"visit_date": "2026-03-31", "account_key": "a"},
            {"visit_date": "2026-01-10", "account_key": "b"},
            {"visit_date": "2026-03-07", "account_key": "b"},
        ]
    )

    result = revisit_interval_summary(visits, year=2026)

    assert result == {"interval_count": 3, "median_days": 42.0, "p25_days": 42.0, "p75_days": 49.0}


def test_weekly_territory_calendar_uses_corrected_primary_not_raw_arizona_title(tmp_path):
    path = tmp_path / "territory.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "WeeklyLog"
    sheet["B3"] = date(2026, 8, 15)
    sheet.append([])
    sheet.append([])
    sheet.append(["Sunday", "Week ending", "ISO", "Month", "ACT title (raw)", "Primary territory", "Overlay"])
    sheet.append([date(2026, 4, 5), None, None, None, "AZ", "Philadelphia", "ACT Sunday said AZ"])
    sheet.append([date(2026, 4, 12), None, None, None, "AZ", "Arizona", "Home"])
    sheet.append([date(2026, 4, 19), None, None, None, "AZ/Nica", "Nicaragua", "ACT Sunday said AZ"])
    workbook.save(path)

    weeks, metadata = load_weekly_territory_calendar(path)

    assert metadata["as_of"] == "2026-08-15"
    assert weeks["rhythm_state"].tolist() == ["OUT", "BACK / HOME", "OUT"]
    assert weeks["primary_territory"].tolist() == ["Pennsylvania", "Arizona", "Nicaragua"]
    assert int((weeks["rhythm_state"] == "OUT").sum()) == 2

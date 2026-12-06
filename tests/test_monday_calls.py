from __future__ import annotations

from datetime import date

import pandas as pd

from territory_command_center.monday_calls import build_monday_call_queue


def test_monday_call_queue_combines_next_week_planning_three_week_followup_and_existing_overflow():
    forward = pd.DataFrame(
        [
            {"week_of": "2026-08-02", "primary_territory": "Los Angeles"},
            {"week_of": "2026-08-23", "primary_territory": "Arizona"},
            {"week_of": "2026-08-30", "primary_territory": "San Diego"},
        ]
    )
    accounts = pd.DataFrame(
        [
            {"account_key": "la", "account": "LA Account", "territory": "Southern California", "route_zones": ("L.A.",), "is_current": True, "status_code": "A", "current_sales": 1000},
            {"account_key": "sd", "account": "SD Account", "territory": "Southern California", "route_zones": ("San Diego",), "is_current": True, "status_code": "B", "current_sales": 800},
            {"account_key": "flex", "account": "Flex Account", "territory": "Southern California", "route_zones": ("L.A.", "San Diego"), "is_current": True, "status_code": "C", "current_sales": 400},
            {"account_key": "co", "account": "CO Account", "territory": "Colorado", "route_zones": ("Colorado",), "is_current": True, "status_code": "B", "current_sales": 700},
        ]
    )
    schedule = pd.DataFrame(
        [
            {"activity_id": "call-la", "activity_type": "Call", "account_key": "la", "account": "LA Account", "territory": "Southern California", "local_date": "2026-08-24", "local_time": "09:00", "subject": "Follow up", "is_cleared": False},
            {"activity_id": "call-flex", "activity_type": "Call", "account_key": "flex", "account": "Flex Account", "territory": "Southern California", "local_date": "2026-08-24", "local_time": "09:10", "subject": "Plan", "is_cleared": False},
            {"activity_id": "call-co", "activity_type": "Call", "account_key": "co", "account": "CO Account", "territory": "Colorado", "local_date": "2026-08-24", "local_time": "09:20", "subject": "Backlog", "is_cleared": False},
        ]
    )

    queue, metadata = build_monday_call_queue(
        forward,
        accounts=accounts,
        schedule=schedule,
        monday=date(2026, 8, 24),
    )

    assert metadata == {
        "monday": "2026-08-24",
        "next_week": "2026-08-30",
        "planning_territory": "San Diego",
        "followup_week": "2026-08-02",
        "followup_territory": "Los Angeles",
        "scheduled_calls": 3,
        "recommended_targets": 3,
        "overlap_targets": 1,
        "unscheduled_targets": 1,
        "overflow_calls": 1,
    }
    by_key = queue.set_index("account_key")
    assert by_key.loc["la", "call_reason"] == "3-WEEK FOLLOW-UP"
    assert by_key.loc["flex", "call_reason"] == "NEXT-WEEK PLANNING + 3-WEEK FOLLOW-UP"
    assert by_key.loc["co", "call_reason"] == "EXISTING OVERFLOW / BACKLOG"
    assert by_key.loc["sd", "queue_status"] == "UNSCHEDULED TARGET"


def test_monday_call_queue_uses_arizona_for_repeated_home_week_overlap():
    forward = pd.DataFrame(
        [
            {"week_of": "2026-08-02", "primary_territory": "Arizona"},
            {"week_of": "2026-08-30", "primary_territory": "Arizona"},
        ]
    )
    accounts = pd.DataFrame(
        [
            {"account_key": "phx", "account": "Phoenix Account", "territory": "Phoenix", "route_zones": ("Phoenix",), "is_current": True, "status_code": "A", "current_sales": 1000},
            {"account_key": "tuc", "account": "Tucson Account", "territory": "Tucson", "route_zones": ("Tucson",), "is_current": True, "status_code": "B", "current_sales": 500},
        ]
    )

    queue, metadata = build_monday_call_queue(
        forward,
        accounts=accounts,
        schedule=pd.DataFrame(),
        monday=date(2026, 8, 24),
    )

    assert metadata["planning_territory"] == "Arizona"
    assert metadata["followup_territory"] == "Arizona"
    assert set(queue["call_reason"]) == {"NEXT-WEEK PLANNING + 3-WEEK FOLLOW-UP"}
    assert metadata["recommended_targets"] == 2
    assert metadata["overlap_targets"] == 2


def test_arizona_call_scope_excludes_out_of_master_supplemental_accounts():
    forward = pd.DataFrame([
        {"week_of": "2026-08-02", "primary_territory": "Arizona"},
        {"week_of": "2026-08-30", "primary_territory": "Arizona"},
    ])
    accounts = pd.DataFrame([
        {"account_key": "phoenix", "account": "Phoenix", "territory": "Phoenix", "route_zones": ("Phoenix",), "is_current": True, "is_supplemental": False, "status_code": "B", "current_sales": 5000.0},
        {"account_key": "oakhaven", "account": "Oakhaven", "territory": "Ungrouped / Other", "route_zones": tuple(), "is_current": True, "is_supplemental": True, "status_code": "A", "current_sales": 30000.0},
    ])

    queue, _metadata = build_monday_call_queue(
        forward, accounts=accounts, schedule=pd.DataFrame(), monday=date(2026, 8, 24)
    )

    assert queue["account_key"].tolist() == ["phoenix"]


def test_socal_call_scope_includes_route_eligible_overlay_field_stop():
    forward = pd.DataFrame([
        {"week_of": "2026-08-02", "primary_territory": "San Diego"},
        {"week_of": "2026-08-30", "primary_territory": "San Diego"},
    ])
    accounts = pd.DataFrame([
        {"account_key": "current-sd", "account": "Current SD", "territory": "Southern California", "route_zones": ("San Diego",), "is_current": True, "is_supplemental": False, "route_eligible": True, "status_code": "B", "current_sales": 5000.0},
        {"account_key": "vistaverde", "account": "VISTA VERDE SMOKE SHOP", "territory": "Southern California", "route_zones": ("San Diego",), "is_current": True, "is_supplemental": True, "route_eligible": True, "status_code": "C", "current_sales": 592.8},
        {"account_key": "pinebrook", "account": "PINEBROOK CIGARS", "territory": "Ungrouped / Other", "route_zones": tuple(), "is_current": True, "is_supplemental": True, "route_eligible": False, "status_code": "C", "current_sales": 298.8},
    ])

    queue, _metadata = build_monday_call_queue(
        forward, accounts=accounts, schedule=pd.DataFrame(), monday=date(2026, 8, 24)
    )

    assert set(queue["account_key"]) == {"current-sd", "vistaverde"}
    assert "pinebrook" not in set(queue["account_key"])


def test_arizona_call_scope_keeps_home_extras_and_drops_non_home_ungrouped():
    forward = pd.DataFrame([
        {"week_of": "2026-08-02", "primary_territory": "Arizona"},
        {"week_of": "2026-08-30", "primary_territory": "Arizona"},
    ])
    accounts = pd.DataFrame([
        {"account_key": "phoenix", "account": "Phoenix", "territory": "Phoenix", "route_zones": ("Phoenix",), "is_current": True, "is_supplemental": False, "status_code": "B", "current_sales": 5000.0, "state": "AZ", "shipping_state": "AZ"},
        {"account_key": "tc", "account": "Silver Spur", "territory": "Ungrouped / Other", "route_zones": tuple(), "is_current": True, "is_supplemental": False, "status_code": "B", "current_sales": 2360.75, "state": "NV", "shipping_state": "NV"},
        {"account_key": "wy", "account": "Prairie Leaf (WY)", "territory": "Ungrouped / Other", "route_zones": tuple(), "is_current": True, "is_supplemental": False, "status_code": "A", "current_sales": 6890.20, "state": "WY", "shipping_state": "WY"},
        {"account_key": "satellite", "account": "Cigars on Elm", "territory": "Colorado", "route_zones": ("Colorado",), "is_current": True, "is_supplemental": False, "status_code": "A", "current_sales": 0.0, "state": "CO", "shipping_state": ""},
    ])

    queue, _metadata = build_monday_call_queue(
        forward, accounts=accounts, schedule=pd.DataFrame(), monday=date(2026, 8, 24)
    )

    assert set(queue["account_key"]) == {"phoenix", "tc"}


def test_arizona_call_scope_keeps_las_vegas_current_and_drops_vegas_opportunities():
    forward = pd.DataFrame([
        {"week_of": "2026-08-02", "primary_territory": "Arizona"},
        {"week_of": "2026-08-30", "primary_territory": "Arizona"},
    ])
    accounts = pd.DataFrame([
        {"account_key": "phoenix", "account": "Phoenix", "territory": "Phoenix", "route_zones": ("Phoenix",), "is_current": True, "is_supplemental": False, "status_code": "B", "current_sales": 5000.0, "state": "AZ", "shipping_state": "AZ"},
        {"account_key": "tc", "account": "Silver Spur", "territory": "Las Vegas", "route_zones": ("Las Vegas",), "is_current": True, "is_supplemental": False, "status_code": "C", "current_sales": 2360.75, "state": "NV", "shipping_state": "NV"},
        {"account_key": "vegas-o", "account": "Neon Mesa Cigars", "territory": "Las Vegas", "route_zones": ("Las Vegas",), "is_current": False, "is_supplemental": False, "status_code": "O", "current_sales": 0.0, "state": "NV", "shipping_state": ""},
    ])

    queue, _metadata = build_monday_call_queue(
        forward, accounts=accounts, schedule=pd.DataFrame(), monday=date(2026, 8, 24)
    )

    assert set(queue["account_key"]) == {"phoenix", "tc"}


def test_holiday_call_day_uses_tuesday_but_retains_unmoved_monday_calls():
    forward = pd.DataFrame([
        {"week_of": "2026-08-16", "primary_territory": "Northern California"},
        {"week_of": "2026-09-13", "primary_territory": "Colorado"},
    ])
    accounts = pd.DataFrame([
        {"account_key": "co", "account": "Colorado", "territory": "Colorado", "is_current": True, "status_code": "A", "current_sales": 1000},
        {"account_key": "nc", "account": "NorCal", "territory": "Northern California", "is_current": True, "status_code": "B", "current_sales": 500},
    ])
    schedule = pd.DataFrame([
        {"activity_id": "unmoved", "activity_type": "Call", "account_key": "co", "local_date": "2026-09-07", "local_time": "09:00", "is_cleared": False},
        {"activity_id": "tuesday", "activity_type": "Call", "account_key": "nc", "local_date": "2026-09-08", "local_time": "09:10", "is_cleared": False},
        {"activity_id": "cleared", "activity_type": "Call", "account_key": "co", "local_date": "2026-09-07", "local_time": "09:30", "is_cleared": True},
    ])
    original = schedule.copy(deep=True)
    queue, metadata = build_monday_call_queue(forward, accounts=accounts, schedule=schedule, monday=date(2026, 9, 7))
    assert metadata.get("effective_call_date") == "2026-09-08"
    assert metadata["holiday"] == "Labor Day"
    assert metadata["unmoved_monday_calls"] == 1
    assert metadata["effective_day_scheduled_calls"] == 1
    assert metadata["next_week"] == "2026-09-13"
    assert metadata["followup_week"] == "2026-08-16"
    assert set(queue["activity_id"]) == {"unmoved", "tuesday"}
    assert queue.set_index("activity_id").loc["unmoved", "scheduled_date"] == "2026-09-07"
    assert queue["proposed_date"].eq("2026-09-08").all()
    pd.testing.assert_frame_equal(schedule, original)


def test_call_queue_uses_one_arizona_clock_not_customer_timezones():
    forward = pd.DataFrame([
        {"week_of": "2026-08-23", "primary_territory": "Northern California"},
        {"week_of": "2026-09-20", "primary_territory": "Colorado"},
    ])
    accounts = pd.DataFrame([
        {"account_key": "co", "account": "Colorado", "territory": "Colorado", "is_current": True, "status_code": "A", "current_sales": 1000},
        {"account_key": "az", "account": "Arizona", "territory": "Phoenix", "is_current": True, "status_code": "B", "current_sales": 500},
    ])
    schedule = pd.DataFrame([
        {"activity_id": "co-call", "activity_type": "Call", "account_key": "co", "local_date": "2026-09-14", "local_time": "10:00 AM", "start_utc": "2026-09-14T16:00:00Z", "is_cleared": False},
        {"activity_id": "az-call", "activity_type": "Call", "account_key": "az", "local_date": "2026-09-14", "local_time": "10:00 AM", "start_utc": "2026-09-14T17:00:00Z", "is_cleared": False},
        {"activity_id": "late-co", "activity_type": "Call", "account_key": "co", "local_date": "2026-09-15", "local_time": "12:30 AM", "start_utc": "2026-09-15T06:30:00Z", "is_cleared": False},
    ])
    original = schedule.copy(deep=True)
    queue, metadata = build_monday_call_queue(forward, accounts=accounts, schedule=schedule, monday=date(2026, 9, 14))
    times = queue.set_index("activity_id")["local_time"].to_dict()
    assert times == {"co-call": "09:00 AM", "az-call": "10:00 AM", "late-co": "11:30 PM"}
    assert queue["scheduled_date"].eq("2026-09-14").all()
    assert metadata["scheduled_calls"] == 3
    pd.testing.assert_frame_equal(schedule, original)


def test_arizona_call_scope_includes_kingsley_satellites_with_marco():
    forward = pd.DataFrame([
        {"week_of": "2026-08-02", "primary_territory": "Arizona"},
        {"week_of": "2026-08-30", "primary_territory": "Arizona"},
    ])
    accounts = pd.DataFrame([
        {"account_key": "marco", "account": "Kingsley Central", "territory": "Phoenix", "route_zones": ("Phoenix",), "is_current": True, "is_supplemental": False, "status_code": "A", "current_sales": 12480.50, "state": "AZ", "match_status": "AUTO"},
        {"account_key": "peoria", "account": "Kingsley Peoria", "territory": "Phoenix", "route_zones": ("Phoenix",), "is_current": True, "is_supplemental": False, "status_code": "A", "current_sales": 0.0, "state": "AZ", "match_status": "USER_CONFIRMED_SATELLITE", "recommended_action": "SAME CADENCE — ORDERS THROUGH MARCO / CENTRAL"},
    ])

    queue, _metadata = build_monday_call_queue(
        forward, accounts=accounts, schedule=pd.DataFrame(), monday=date(2026, 8, 24)
    )

    assert set(queue["account_key"]) == {"marco", "peoria"}

from __future__ import annotations

from datetime import time

import pandas as pd

from territory_command_center.call_day_optimizer import (
    analyze_scheduled_slots,
    cadence_span_minutes,
    optimize_call_day,
)


def _queue() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"account_key": "both", "account": "Both", "queue_status": "UNSCHEDULED TARGET", "call_reason": "NEXT-WEEK PLANNING + 3-WEEK FOLLOW-UP", "status_code": "C", "current_sales": 100, "local_time": ""},
            {"account_key": "next", "account": "Next", "queue_status": "ACT SCHEDULED", "call_reason": "NEXT-WEEK PLANNING", "status_code": "B", "current_sales": 500, "local_time": "08:00 AM"},
            {"account_key": "follow", "account": "Follow", "queue_status": "ACT SCHEDULED", "call_reason": "3-WEEK FOLLOW-UP", "status_code": "A", "current_sales": 1000, "local_time": "08:10 AM"},
            {"account_key": "overflow-a", "account": "Overflow A", "queue_status": "ACT SCHEDULED", "call_reason": "EXISTING OVERFLOW / BACKLOG", "status_code": "A", "current_sales": 2000, "local_time": "08:30 AM"},
            {"account_key": "overflow-c", "account": "Overflow C", "queue_status": "ACT SCHEDULED", "call_reason": "EXISTING OVERFLOW / BACKLOG", "status_code": "C", "current_sales": 200, "local_time": "08:40 AM"},
        ]
    )


def test_optimizer_prioritizes_systematic_rotation_then_high_value_overflow_inside_capacity():
    plan, metadata = optimize_call_day(_queue(), start=time(8, 0), end=time(9, 0))

    assert metadata == {"slot_capacity": 4, "queue_count": 5, "kept_or_added": 4, "deferred": 1}
    assert plan.loc[:3, "account_key"].tolist() == ["both", "next", "follow", "overflow-a"]
    assert plan.loc[:3, "recommended_action"].tolist() == ["ADD MONDAY", "KEEP MONDAY", "KEEP MONDAY", "KEEP MONDAY"]
    assert plan.loc[:3, "proposed_time"].tolist() == ["08:00 AM", "08:10 AM", "08:30 AM", "08:40 AM"]
    assert plan.loc[4, "recommended_action"] == "DEFER / REVIEW"
    assert plan.loc[4, "proposed_time"] == ""


def test_slot_analysis_detects_duplicate_and_off_pattern_calls():
    queue = pd.DataFrame(
        [
            {"queue_status": "ACT SCHEDULED", "local_time": "08:00 AM"},
            {"queue_status": "ACT SCHEDULED", "local_time": "08:00 AM"},
            {"queue_status": "ACT SCHEDULED", "local_time": "08:20 AM"},
            {"queue_status": "UNSCHEDULED TARGET", "local_time": ""},
        ]
    )

    result = analyze_scheduled_slots(queue)

    assert result == {
        "scheduled_calls": 3,
        "duplicate_slot_calls": 1,
        "off_pattern_calls": 1,
        "earliest_time": "08:00 AM",
        "latest_time": "08:20 AM",
        "actual_span_minutes": 30,
    }


def test_cadence_span_accounts_for_twenty_minute_breaks_each_hour():
    assert cadence_span_minutes(59) == 880

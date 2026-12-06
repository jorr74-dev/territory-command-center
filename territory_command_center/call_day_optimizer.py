from __future__ import annotations

from datetime import datetime, time
from typing import Any

import pandas as pd


_SLOT_MINUTES = (0, 10, 30, 40)
_REASON_RANK = {
    "NEXT-WEEK PLANNING + 3-WEEK FOLLOW-UP": 0,
    "NEXT-WEEK PLANNING": 1,
    "3-WEEK FOLLOW-UP": 2,
    "EXISTING OVERFLOW / BACKLOG": 3,
}
_TIER_RANK = {"A": 0, "B": 1, "C": 2, "O": 3}


def _minutes(value: time) -> int:
    return value.hour * 60 + value.minute


def _parse_time(value: Any) -> int | None:
    text = str(value or "").strip()
    if not text:
        return None
    for pattern in ("%I:%M %p", "%H:%M"):
        try:
            parsed = datetime.strptime(text, pattern)
            return parsed.hour * 60 + parsed.minute
        except ValueError:
            continue
    return None


def _format_minutes(value: int) -> str:
    return datetime.strptime(f"{value // 60:02d}:{value % 60:02d}", "%H:%M").strftime("%I:%M %p")


def cadence_span_minutes(call_count: int) -> int:
    """Return elapsed span for 10-minute calls at :00/:10/:30/:40."""
    if call_count <= 0:
        return 0
    hour, position = divmod(call_count - 1, len(_SLOT_MINUTES))
    return hour * 60 + _SLOT_MINUTES[position] + 10


def _call_slots(start: time, end: time) -> list[int]:
    start_minutes = _minutes(start)
    end_minutes = _minutes(end)
    if end_minutes <= start_minutes:
        raise ValueError("Call-day end must be after start")
    slots: list[int] = []
    first_hour = start_minutes // 60
    last_hour = end_minutes // 60
    for hour in range(first_hour, last_hour + 1):
        for minute in _SLOT_MINUTES:
            slot = hour * 60 + minute
            if slot >= start_minutes and slot + 10 <= end_minutes:
                slots.append(slot)
    return slots


def optimize_call_day(queue: pd.DataFrame, *, start: time, end: time) -> tuple[pd.DataFrame, dict[str, int]]:
    """Fit the highest-leverage calls into a practical read-only Monday window."""
    slots = _call_slots(start, end)
    if queue.empty:
        return queue.copy(), {"slot_capacity": len(slots), "queue_count": 0, "kept_or_added": 0, "deferred": 0}
    plan = queue.copy()
    plan["_reason_rank"] = plan["call_reason"].map(_REASON_RANK).fillna(4)
    plan["_tier_rank"] = plan["status_code"].map(_TIER_RANK).fillna(4)
    plan["_scheduled_rank"] = plan["queue_status"].map({"ACT SCHEDULED": 0, "UNSCHEDULED TARGET": 1}).fillna(2)
    plan = plan.sort_values(
        ["_reason_rank", "_tier_rank", "current_sales", "_scheduled_rank", "account"],
        ascending=[True, True, False, True, True],
        kind="stable",
    ).reset_index(drop=True)
    actions: list[str] = []
    proposed_times: list[str] = []
    for index, row in plan.iterrows():
        if index < len(slots):
            actions.append("KEEP MONDAY" if row["queue_status"] == "ACT SCHEDULED" else "ADD MONDAY")
            proposed_times.append(_format_minutes(slots[index]))
        else:
            actions.append("DEFER / REVIEW")
            proposed_times.append("")
    plan["recommended_action"] = actions
    plan["proposed_time"] = proposed_times
    plan = plan.drop(columns=["_reason_rank", "_tier_rank", "_scheduled_rank"])
    kept = min(len(plan), len(slots))
    metadata = {
        "slot_capacity": len(slots),
        "queue_count": len(plan),
        "kept_or_added": kept,
        "deferred": len(plan) - kept,
    }
    return plan, metadata


def analyze_scheduled_slots(queue: pd.DataFrame) -> dict[str, Any]:
    """Audit existing ACT Call times for collisions and cadence violations."""
    if queue.empty or not {"queue_status", "local_time"}.issubset(queue.columns):
        return {
            "scheduled_calls": 0,
            "duplicate_slot_calls": 0,
            "off_pattern_calls": 0,
            "earliest_time": "",
            "latest_time": "",
            "actual_span_minutes": 0,
        }
    scheduled = queue[queue["queue_status"].eq("ACT SCHEDULED")].copy()
    parsed = scheduled["local_time"].map(_parse_time)
    valid = parsed.dropna().astype(int)
    duplicate_calls = int(valid.value_counts().sub(1).clip(lower=0).sum()) if not valid.empty else 0
    off_pattern = int((~valid.mod(60).isin(_SLOT_MINUTES)).sum()) if not valid.empty else 0
    earliest = int(valid.min()) if not valid.empty else None
    latest = int(valid.max()) if not valid.empty else None
    return {
        "scheduled_calls": len(scheduled),
        "duplicate_slot_calls": duplicate_calls,
        "off_pattern_calls": off_pattern,
        "earliest_time": _format_minutes(earliest) if earliest is not None else "",
        "latest_time": _format_minutes(latest) if latest is not None else "",
        "actual_span_minutes": latest + 10 - earliest if earliest is not None and latest is not None else 0,
    }

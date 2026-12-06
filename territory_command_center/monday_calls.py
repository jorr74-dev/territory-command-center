from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pandas as pd

from .forward_calendar import _holiday_collision


def _to_date(value: Any) -> date | None:
    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.date()


def _route_zone_contains(value: Any, target: str) -> bool:
    zones = set(value) if isinstance(value, (list, tuple, set)) else {str(value)}
    return target in zones


ARIZONA_HOME_STATES = {"AZ", "NV"}


def _arizona_home_mask(current: pd.DataFrame) -> pd.Series:
    grouped = current["territory"].isin(["Phoenix", "Tucson", "Las Vegas"])
    extras = current["territory"].eq("Ungrouped / Other")
    if extras.any():
        state = current.get("state", pd.Series("", index=current.index)).fillna("").astype(str).str.upper()
        shipping_state = current.get("shipping_state", pd.Series("", index=current.index)).fillna("").astype(str).str.upper()
        extras = extras & (state.isin(ARIZONA_HOME_STATES) | shipping_state.isin(ARIZONA_HOME_STATES))
    return grouped | extras


def _account_scope(accounts: pd.DataFrame, primary: str) -> pd.DataFrame:
    if accounts.empty:
        return accounts.copy()
    current = accounts[accounts["is_current"].astype(bool)].copy()
    supplemental = current.get("is_supplemental", pd.Series(False, index=current.index)).fillna(False).astype(bool)
    if "route_eligible" in current.columns:
        current = current[~supplemental | current["route_eligible"].fillna(False).astype(bool)]
    else:
        current = current[~supplemental]
    if primary in {"Los Angeles", "San Diego"}:
        current = current[current["territory"].eq("Southern California")]
        if "route_zones" in current.columns:
            target = "L.A." if primary == "Los Angeles" else "San Diego"
            current = current[current["route_zones"].map(lambda value: _route_zone_contains(value, target))]
        return current
    if primary == "Arizona":
        return current[_arizona_home_mask(current)]
    return current[current["territory"].eq(primary)]


def _reason(account_key: str, planning_keys: set[str], followup_keys: set[str]) -> str:
    planning = account_key in planning_keys
    followup = account_key in followup_keys
    if planning and followup:
        return "NEXT-WEEK PLANNING + 3-WEEK FOLLOW-UP"
    if planning:
        return "NEXT-WEEK PLANNING"
    if followup:
        return "3-WEEK FOLLOW-UP"
    return "EXISTING OVERFLOW / BACKLOG"


def build_monday_call_queue(
    forward_plan: pd.DataFrame,
    *,
    accounts: pd.DataFrame,
    schedule: pd.DataFrame,
    monday: date,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Reconcile Monday ACT Calls with next-week and three-week account scopes."""
    if monday.weekday() != 0:
        raise ValueError("Call-day date must be a Monday")
    holiday = _holiday_collision(monday, monday)
    effective_date = monday + timedelta(days=1) if holiday else monday
    required = {"week_of", "primary_territory"}
    if forward_plan.empty or not required.issubset(forward_plan.columns):
        raise ValueError("Forward plan must contain week_of and primary_territory")
    plan = forward_plan.copy()
    plan["_week"] = plan["week_of"].map(_to_date)
    plan = plan.dropna(subset=["_week"]).set_index("_week")
    current_week = monday - timedelta(days=1)
    next_week = current_week + timedelta(days=7)
    followup_week = current_week - timedelta(days=21)
    if next_week not in plan.index or followup_week not in plan.index:
        raise ValueError("Forward plan does not cover next week and the three-week follow-up week")
    planning_territory = str(plan.loc[next_week, "primary_territory"])
    followup_territory = str(plan.loc[followup_week, "primary_territory"])
    planning_accounts = _account_scope(accounts, planning_territory)
    followup_accounts = _account_scope(accounts, followup_territory)
    planning_keys = set(planning_accounts["account_key"].astype(str))
    followup_keys = set(followup_accounts["account_key"].astype(str))
    target_keys = planning_keys | followup_keys

    if schedule.empty or not {"activity_type", "local_date", "is_cleared"}.issubset(schedule.columns):
        calls = pd.DataFrame()
    else:
        # A call book is Jimmy's Arizona-local day, not one clock per customer.
        schedule = schedule.copy()
        if "start_utc" in schedule.columns:
            operator_starts = pd.to_datetime(schedule["start_utc"], errors="coerce", utc=True).dt.tz_convert("America/Phoenix")
            valid_starts = operator_starts.notna()
            schedule.loc[valid_starts, "local_date"] = operator_starts[valid_starts].dt.strftime("%Y-%m-%d")
            schedule.loc[valid_starts, "local_time"] = operator_starts[valid_starts].dt.strftime("%I:%M %p")
        call_dates = pd.to_datetime(schedule["local_date"], errors="coerce").dt.date
        calls = schedule[
            schedule["activity_type"].astype(str).str.casefold().eq("call")
            & call_dates.isin({monday, effective_date})
            & ~schedule["is_cleared"].astype(bool)
        ].copy()
    account_lookup = accounts.drop_duplicates("account_key").set_index(accounts["account_key"].astype(str), drop=False) if not accounts.empty else pd.DataFrame()
    rows: list[dict[str, Any]] = []
    scheduled_keys: set[str] = set()
    for call in calls.itertuples(index=False):
        account_key = str(getattr(call, "account_key", "") or "")
        if account_key:
            scheduled_keys.add(account_key)
        account_row = account_lookup.loc[account_key] if account_key and account_key in account_lookup.index else None
        rows.append(
            {
                "queue_status": "ACT SCHEDULED",
                "call_reason": _reason(account_key, planning_keys, followup_keys),
                "local_time": str(getattr(call, "local_time", "") or ""),
                "scheduled_date": str(getattr(call, "local_date", "") or ""),
                "proposed_date": effective_date.isoformat(),
                "account_key": account_key,
                "account": str(getattr(call, "account", "") or "Unmatched ACT call"),
                "territory": str(getattr(call, "territory", "") or "Unmatched / Review"),
                "status_code": str(account_row["status_code"] if account_row is not None else "O"),
                "current_sales": float(account_row["current_sales"] if account_row is not None else 0.0),
                "subject": str(getattr(call, "subject", "") or ""),
                "activity_id": str(getattr(call, "activity_id", "") or ""),
            }
        )
    target_accounts = pd.concat([planning_accounts, followup_accounts], ignore_index=True).drop_duplicates("account_key")
    for account in target_accounts.itertuples(index=False):
        account_key = str(account.account_key)
        if account_key in scheduled_keys:
            continue
        rows.append(
            {
                "queue_status": "UNSCHEDULED TARGET",
                "call_reason": _reason(account_key, planning_keys, followup_keys),
                "local_time": "",
                "scheduled_date": "",
                "proposed_date": effective_date.isoformat(),
                "account_key": account_key,
                "account": str(account.account),
                "territory": str(account.territory),
                "status_code": str(account.status_code),
                "current_sales": float(account.current_sales),
                "subject": "",
                "activity_id": "",
            }
        )
    queue = pd.DataFrame(rows)
    if not queue.empty:
        queue["_scheduled_rank"] = queue["queue_status"].map({"ACT SCHEDULED": 0, "UNSCHEDULED TARGET": 1}).fillna(2)
        queue["_tier_rank"] = queue["status_code"].map({"A": 0, "B": 1, "C": 2, "O": 3}).fillna(4)
        queue = queue.sort_values(
            ["_scheduled_rank", "local_time", "_tier_rank", "current_sales", "account"],
            ascending=[True, True, True, False, True],
            kind="stable",
        ).drop(columns=["_scheduled_rank", "_tier_rank"]).reset_index(drop=True)
    overflow_calls = int(
        (queue["queue_status"].eq("ACT SCHEDULED") & queue["call_reason"].eq("EXISTING OVERFLOW / BACKLOG")).sum()
    ) if not queue.empty else 0
    metadata = {
        "monday": monday.isoformat(),
        "next_week": next_week.isoformat(),
        "planning_territory": planning_territory,
        "followup_week": followup_week.isoformat(),
        "followup_territory": followup_territory,
        "scheduled_calls": len(calls),
        "recommended_targets": len(target_keys),
        "overlap_targets": len(planning_keys & followup_keys),
        "unscheduled_targets": len(target_keys - scheduled_keys),
        "overflow_calls": overflow_calls,
    }
    if holiday:
        metadata.update({
            "holiday": holiday,
            "effective_call_date": effective_date.isoformat(),
            "unmoved_monday_calls": int(calls["local_date"].map(_to_date).eq(monday).sum()) if not calls.empty else 0,
            "effective_day_scheduled_calls": int(calls["local_date"].map(_to_date).eq(effective_date).sum()) if not calls.empty else 0,
        })
    return queue, metadata

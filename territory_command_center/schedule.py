from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import json
import pandas as pd


SCHEDULE_COLUMNS = [
    "activity_id",
    "activity_type",
    "subject",
    "account_key",
    "account",
    "territory",
    "status_code",
    "local_date",
    "local_time",
    "timezone",
    "start_utc",
    "end_utc",
    "is_field_appointment",
    "is_cleared",
    "match_status",
]

_STATE_TIMEZONES = {
    "CA": "America/Los_Angeles",
    "CO": "America/Denver",
    "NM": "America/Denver",
    "AZ": "America/Phoenix",
    "TX": "America/Chicago",
    "SC": "America/New_York",
    "NC": "America/New_York",
}


def _parse_utc(value: Any) -> datetime | None:
    text = str(value or "").strip().replace("Z", "+00:00")
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _timezone_for(state: str) -> str:
    return _STATE_TIMEZONES.get(str(state or "").strip().upper(), "America/Phoenix")


def load_cached_tasks(path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if not path.exists():
        return [], {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    tasks = payload.get("tasks") if isinstance(payload, dict) else None
    if not isinstance(tasks, list):
        raise ValueError(f"Invalid ACT schedule cache: {path}")
    return [row for row in tasks if isinstance(row, dict)], payload


def normalize_schedule(
    tasks: list[dict[str, Any]],
    accounts: pd.DataFrame,
    *,
    now_utc: datetime | None = None,
) -> pd.DataFrame:
    """Normalize upcoming ACT tasks and match them to canonical accounts."""
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    account_map = {
        str(row.account_key): row._asdict()
        for row in accounts.itertuples(index=False)
    }
    act_alias: dict[str, str] = {}
    if "act_contact_id" in accounts.columns:
        for row in accounts.itertuples(index=False):
            contact_id = str(getattr(row, "act_contact_id", "") or "").strip()
            if contact_id and contact_id not in account_map:
                act_alias[contact_id] = str(row.account_key)
    rows: list[dict[str, Any]] = []
    for task in tasks:
        start = _parse_utc(task.get("startTime"))
        if start is None or start < now:
            continue
        end = _parse_utc(task.get("endTime"))
        contact_ids = [
            str(contact.get("id") or "").strip()
            for contact in (task.get("contacts") or [])
            if isinstance(contact, dict)
        ]
        matched_key = next((key for key in contact_ids if key in account_map), "")
        if not matched_key:
            matched_key = next((act_alias[key] for key in contact_ids if key in act_alias), "")
        account = account_map.get(matched_key, {})
        timezone_name = _timezone_for(str(account.get("state") or ""))
        local_start = start.astimezone(ZoneInfo(timezone_name))
        activity_type = str(task.get("activityTypeName") or "").strip()
        rows.append(
            {
                "activity_id": str(task.get("id") or "").strip(),
                "activity_type": activity_type,
                "subject": str(task.get("subject") or "").strip(),
                "account_key": matched_key or (contact_ids[0] if contact_ids else ""),
                "account": str(account.get("account") or task.get("scheduledWithCompany") or task.get("subject") or "Unmatched ACT task"),
                "territory": str(account.get("territory") or "Unmatched / Review"),
                "status_code": str(account.get("status_code") or "Review"),
                "local_date": local_start.date().isoformat(),
                "local_time": local_start.strftime("%I:%M %p"),
                "timezone": timezone_name,
                "start_utc": start.isoformat(),
                "end_utc": end.isoformat() if end else "",
                "is_field_appointment": activity_type.lower() == "meeting",
                "is_cleared": bool(task.get("isCleared")),
                "match_status": "MATCHED" if matched_key else "UNMATCHED",
            }
        )
    if not rows:
        return pd.DataFrame(columns=SCHEDULE_COLUMNS)
    return pd.DataFrame(rows, columns=SCHEDULE_COLUMNS).sort_values(
        ["start_utc", "account", "activity_id"], kind="stable"
    ).reset_index(drop=True)


def build_daily_capacity(schedule: pd.DataFrame, *, target_accounts: int | None = None) -> pd.DataFrame:
    """Use four stops for Arizona-only home days, five otherwise, or an explicit target."""
    if target_accounts is not None and target_accounts < 1:
        raise ValueError("target_accounts must be at least 1")
    if schedule.empty:
        return pd.DataFrame(columns=["local_date", "locked_meetings", "target_accounts", "open_slots", "over_capacity"])
    meetings = schedule[
        schedule["is_field_appointment"].astype(bool)
        & ~schedule["is_cleared"].astype(bool)
    ]
    if meetings.empty:
        return pd.DataFrame(columns=["local_date", "locked_meetings", "target_accounts", "open_slots", "over_capacity"])
    counts = meetings.groupby("local_date", sort=True)["activity_id"].nunique().rename("locked_meetings").reset_index()
    if target_accounts is not None:
        counts["target_accounts"] = int(target_accounts)
    elif "territory" in meetings.columns:
        daily_targets = meetings.groupby("local_date")["territory"].agg(
            lambda values: 4 if values.fillna("").isin({"Phoenix", "Tucson", "Arizona"}).all() else 5
        )
        counts["target_accounts"] = counts["local_date"].map(daily_targets).astype(int)
    else:
        counts["target_accounts"] = 5
    counts["open_slots"] = (counts["target_accounts"] - counts["locked_meetings"]).clip(lower=0)
    counts["over_capacity"] = (counts["locked_meetings"] - counts["target_accounts"]).clip(lower=0)
    return counts


def appointment_locks_for_trip(
    schedule: pd.DataFrame,
    *,
    territory: str,
    trip_dates: list[str],
) -> tuple[dict[str, str], pd.DataFrame]:
    """Return exact account/date locks for matched open field meetings."""
    if schedule.empty:
        return {}, schedule.copy()
    dates = {str(value) for value in trip_dates}
    meetings = schedule[
        schedule["territory"].eq(territory)
        & schedule["local_date"].isin(dates)
        & schedule["is_field_appointment"].astype(bool)
        & ~schedule["is_cleared"].astype(bool)
        & schedule["match_status"].eq("MATCHED")
        & schedule["account_key"].astype(str).ne("")
    ].copy()
    sort_columns = [column for column in ["local_date", "start_utc", "account_key"] if column in meetings.columns]
    meetings = meetings.sort_values(sort_columns, kind="stable")
    locks: dict[str, str] = {}
    for row in meetings.itertuples(index=False):
        key = str(row.account_key)
        day = str(row.local_date)
        if key in locks and locks[key] != day:
            raise ValueError(f"Account {key} has field meetings on multiple trip dates")
        locks[key] = day
    meetings = meetings.drop_duplicates(["account_key", "local_date"], keep="first")
    return locks, meetings.reset_index(drop=True)

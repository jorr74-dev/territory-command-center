from __future__ import annotations

import json
import math
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
from openpyxl import load_workbook

from .territory_sync import canonical_territory_name


_VISIT_PATTERN = re.compile(r"^(?:i\s+)?(?:met\s+with|visited|stopped\s+(?:by|in)|saw)\b", re.IGNORECASE)
_STATE_TIMEZONES = {
    "CA": "America/Los_Angeles",
    "CO": "America/Denver",
    "NM": "America/Denver",
    "AZ": "America/Phoenix",
}


def load_cached_notes(path: Path) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    if not path.exists():
        return {}, {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    by_contact = payload.get("notes_by_contact") if isinstance(payload, dict) else None
    if not isinstance(by_contact, dict):
        raise ValueError(f"Invalid ACT note cache: {path}")
    cleaned = {
        str(contact_id): [row for row in rows if isinstance(row, dict)]
        for contact_id, rows in by_contact.items()
        if isinstance(rows, list)
    }
    return cleaned, payload


def load_weekly_territory_calendar(path: Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Load corrected Sunday territory markers from the annual source workbook."""
    columns = ["week_of", "raw_title", "primary_territory", "overlay", "expenses", "rhythm_state"]
    if not path.exists():
        return pd.DataFrame(columns=columns), {}
    workbook = load_workbook(path, data_only=True, read_only=True)
    if "WeeklyLog" not in workbook.sheetnames:
        raise ValueError(f"WeeklyLog sheet missing from {path}")
    sheet = workbook["WeeklyLog"]
    as_of_value = sheet["B3"].value
    as_of = as_of_value.date() if isinstance(as_of_value, datetime) else as_of_value
    header_row = next(
        (row for row in range(1, sheet.max_row + 1) if str(sheet.cell(row, 1).value or "").strip() == "Sunday"),
        None,
    )
    if header_row is None:
        raise ValueError(f"Sunday header missing from {path}")
    rows: list[dict[str, Any]] = []
    for row in range(header_row + 1, sheet.max_row + 1):
        sunday_value = sheet.cell(row, 1).value
        sunday = sunday_value.date() if isinstance(sunday_value, datetime) else sunday_value
        if not isinstance(sunday, date):
            continue
        primary = canonical_territory_name(str(sheet.cell(row, 6).value or "").strip())
        if not primary:
            continue
        rows.append(
            {
                "week_of": sunday.isoformat(),
                "raw_title": str(sheet.cell(row, 5).value or "").strip(),
                "primary_territory": primary,
                "overlay": str(sheet.cell(row, 7).value or "").strip(),
                "expenses": str(sheet.cell(row, 13).value or "").strip(),
                "rhythm_state": "BACK / HOME" if primary == "Arizona" else "OUT",
            }
        )
    metadata = {"as_of": as_of.isoformat() if isinstance(as_of, date) else "", "source": str(path)}
    return pd.DataFrame(rows, columns=columns), metadata


def _clean_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").replace("\ufeff", " ")).strip()


def _parse_datetime(value: Any) -> datetime | None:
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


_SYNTHETIC_KEY_PREFIXES = ("shipping:", "supplemental:")
_BLANK_CONTACT_IDS = {"", "nan", "none", "<na>", "nat", "null"}


def clean_contact_id(value: Any) -> str:
    """Return a usable ACT contact ID, or "" for missing/blank/NaN values."""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    return "" if text.lower() in _BLANK_CONTACT_IDS else text


def _supplemental_aliases(accounts: pd.DataFrame, direct_keys: set[str]) -> dict[str, str]:
    """Map linked ACT contact IDs to their unique supplemental account_key.

    Aliases that collide with a direct account_key, or are shared by several
    supplemental accounts, are ambiguous and dropped (fail closed).
    """
    if "act_contact_id" not in accounts.columns:
        return {}
    owners: dict[str, set[str]] = {}
    for key, alias in zip(accounts["account_key"].astype(str), accounts["act_contact_id"]):
        alias = clean_contact_id(alias)
        if key.startswith("supplemental:") and alias:
            owners.setdefault(alias, set()).add(key)
    return {
        alias: next(iter(keys))
        for alias, keys in owners.items()
        if len(keys) == 1 and alias not in direct_keys
    }


def note_refresh_contact_ids(accounts: pd.DataFrame) -> list[str]:
    """Unique ACT contact IDs to refresh notes for: direct current keys plus linked supplemental aliases."""
    current = accounts[accounts["is_current"].fillna(False).astype(bool)]
    aliases = current["act_contact_id"] if "act_contact_id" in current.columns else pd.Series(index=current.index, dtype=object)
    ids: dict[str, None] = {}
    for key, alias in zip(current["account_key"], aliases):
        key_text = clean_contact_id(key)
        if key_text and not key_text.startswith(_SYNTHETIC_KEY_PREFIXES):
            ids[key_text] = None
        elif key_text.startswith("supplemental:"):
            alias_text = clean_contact_id(alias)
            if alias_text and not alias_text.startswith(_SYNTHETIC_KEY_PREFIXES):
                ids[alias_text] = None
    return list(ids)


def extract_visit_history(
    notes_by_contact: dict[str, list[dict[str, Any]]],
    accounts: pd.DataFrame,
) -> pd.DataFrame:
    """Extract only notes with explicit in-person visit language."""
    account_map = {
        str(row.account_key): row._asdict()
        for row in accounts.itertuples(index=False)
    }
    aliases = _supplemental_aliases(accounts, set(account_map))
    seen_notes: set[tuple[str, str]] = set()
    rows: list[dict[str, Any]] = []
    for contact_id, notes in notes_by_contact.items():
        account_key = str(contact_id)
        if account_key not in account_map:
            account_key = aliases.get(clean_contact_id(contact_id), "")
        account = account_map.get(account_key)
        if not account:
            continue
        timezone_name = _STATE_TIMEZONES.get(str(account.get("state") or "").upper(), "America/Phoenix")
        for note in notes:
            evidence = _clean_text(note.get("noteText") or note.get("text"))
            if not _VISIT_PATTERN.search(evidence):
                continue
            display = _parse_datetime(note.get("displayDate"))
            if display is None:
                continue
            note_id = str(note.get("id") or "").strip()
            if note_id:
                if (account_key, note_id) in seen_notes:
                    continue
                seen_notes.add((account_key, note_id))
            local_display = display.astimezone(ZoneInfo(timezone_name))
            rows.append(
                {
                    "note_id": note_id,
                    "account_key": account_key,
                    "account": str(account.get("account") or ""),
                    "territory": str(account.get("territory") or ""),
                    "status_code": str(account.get("status_code") or ""),
                    "visit_date": local_display.date().isoformat(),
                    "visit_time": local_display.strftime("%I:%M %p"),
                    "timezone": timezone_name,
                    "evidence": evidence,
                }
            )
    columns = ["note_id", "account_key", "account", "territory", "status_code", "visit_date", "visit_time", "timezone", "evidence"]
    if not rows:
        return pd.DataFrame(columns=columns)
    return pd.DataFrame(rows, columns=columns).sort_values(
        ["visit_date", "note_id"], kind="stable"
    ).reset_index(drop=True)


def build_coverage_status(
    accounts: pd.DataFrame,
    visits: pd.DataFrame,
    *,
    as_of: date,
    cadence_days: dict[str, int],
) -> pd.DataFrame:
    """Build objective coverage age plus explicit, adjustable cadence assumptions."""
    for tier in ("A", "B", "C"):
        if int(cadence_days.get(tier, 0)) < 1:
            raise ValueError(f"Cadence for tier {tier} must be at least 1 day")
    current = accounts[
        accounts["is_current"].astype(bool)
        & accounts["status_code"].isin(["A", "B", "C"])
    ].drop_duplicates("account_key").copy()
    if "route_eligible" in current.columns:
        current = current[current["route_eligible"].fillna(False).astype(bool)]
    elif "is_supplemental" in current.columns:
        current = current[~current["is_supplemental"].fillna(False).astype(bool)]
    latest: dict[str, date] = {}
    if not visits.empty and {"account_key", "visit_date"}.issubset(visits.columns):
        parsed = visits.copy()
        parsed["_visit"] = pd.to_datetime(parsed["visit_date"], errors="coerce").dt.date
        parsed = parsed.dropna(subset=["_visit"])
        latest = parsed.groupby("account_key")["_visit"].max().to_dict()

    rows: list[dict[str, Any]] = []
    for account in current.itertuples(index=False):
        tier = str(account.status_code)
        target = int(cadence_days[tier])
        last_visit = latest.get(str(account.account_key))
        if last_visit is None:
            last_visit_text = ""
            days_since: int | None = None
            next_due_text = ""
            state = "NO VERIFIED VISIT"
            debt = target
        else:
            days_since = (as_of - last_visit).days
            next_due = last_visit + pd.Timedelta(days=target)
            days_until = (next_due - as_of).days
            last_visit_text = last_visit.isoformat()
            next_due_text = next_due.isoformat()
            debt = max(0, -days_until)
            if days_until < 0:
                state = "OVERDUE"
            elif days_until <= 30:
                state = "DUE ≤30D"
            else:
                state = "COVERED"
        rows.append(
            {
                "account_key": str(account.account_key),
                "account": str(account.account),
                "territory": str(account.territory),
                "route_zones": getattr(account, "route_zones", ()),
                "status_code": tier,
                "current_sales": float(account.current_sales),
                "last_visit_date": last_visit_text,
                "days_since_visit": days_since,
                "cadence_days": target,
                "next_due_date": next_due_text,
                "coverage_state": state,
                "coverage_debt_days": debt,
                "annual_visit_target": math.ceil(365 / target),
            }
        )
    if not rows:
        return pd.DataFrame()
    priority = {"NO VERIFIED VISIT": 0, "OVERDUE": 1, "DUE ≤30D": 2, "COVERED": 3}
    result = pd.DataFrame(rows)
    result["_priority"] = result["coverage_state"].map(priority)
    return result.sort_values(
        ["_priority", "coverage_debt_days", "current_sales", "account"],
        ascending=[True, False, False, True],
        kind="stable",
    ).drop(columns="_priority").reset_index(drop=True)


def build_territory_cadence_summary(
    coverage: pd.DataFrame,
    *,
    accounts_per_day: int = 5,
    field_days_per_trip: int = 4,
) -> pd.DataFrame:
    if accounts_per_day < 1 or field_days_per_trip < 1:
        raise ValueError("Capacity assumptions must be positive")
    if coverage.empty:
        return pd.DataFrame()
    rows: list[dict[str, Any]] = []
    for territory, group in coverage.groupby("territory", sort=True):
        annual_visits = int(group["annual_visit_target"].sum())
        annual_field_days = math.ceil(annual_visits / accounts_per_day)
        rows.append(
            {
                "territory": territory,
                "current_accounts": len(group),
                "no_verified_visit": int((group["coverage_state"] == "NO VERIFIED VISIT").sum()),
                "overdue": int((group["coverage_state"] == "OVERDUE").sum()),
                "due_30d": int((group["coverage_state"] == "DUE ≤30D").sum()),
                "annual_visit_target": annual_visits,
                "annual_field_days": annual_field_days,
                "normal_four_day_trips": math.ceil(annual_field_days / field_days_per_trip),
            }
        )
    return pd.DataFrame(rows)


def build_weekly_coverage_rhythm(
    visits: pd.DataFrame,
    *,
    as_of: date,
    territory_calendar: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Render year-to-date OUT versus BACK/HOME weeks from visit evidence."""
    columns = ["week_of", "rhythm_state", "accounts_visited", "field_days", "territories"]
    parsed = visits.copy()
    if parsed.empty or "visit_date" not in parsed.columns:
        parsed = pd.DataFrame(columns=["_visit", "account_key", "territory"])
    else:
        parsed["_visit"] = pd.to_datetime(parsed["visit_date"], errors="coerce").dt.date
        parsed = parsed.dropna(subset=["_visit"])
    if territory_calendar is not None and not territory_calendar.empty:
        calendar = territory_calendar.copy()
        calendar["_week"] = pd.to_datetime(calendar["week_of"], errors="coerce").dt.date
        calendar = calendar[
            calendar["_week"].notna()
            & calendar["_week"].map(lambda value: value.year == as_of.year and value <= as_of)
        ].sort_values("_week", kind="stable")
        rows: list[dict[str, Any]] = []
        for _, marker in calendar.iterrows():
            week = marker["_week"]
            end = week + timedelta(days=7)
            group = parsed[(parsed["_visit"] >= week) & (parsed["_visit"] < end)]
            rows.append(
                {
                    "week_of": week.isoformat(),
                    "rhythm_state": str(marker["rhythm_state"]),
                    "accounts_visited": int(group["account_key"].nunique()) if "account_key" in group.columns else 0,
                    "field_days": int(group["_visit"].nunique()),
                    "territories": str(marker["primary_territory"]),
                }
            )
        return pd.DataFrame(rows, columns=columns)

    first_day = date(as_of.year, 1, 1)
    first_monday = first_day + timedelta(days=(7 - first_day.weekday()) % 7)
    last_monday = as_of - timedelta(days=as_of.weekday())
    if last_monday < first_monday:
        return pd.DataFrame(columns=columns)
    home_territories = {"Phoenix", "Tucson", "Las Vegas", "Ungrouped / Other"}
    rows: list[dict[str, Any]] = []
    week = first_monday
    while week <= last_monday:
        end = week + timedelta(days=7)
        group = parsed[(parsed["_visit"] >= week) & (parsed["_visit"] < end)]
        territories = sorted({str(value) for value in group.get("territory", pd.Series(dtype=str)).dropna() if str(value)})
        is_out = any(territory not in home_territories for territory in territories)
        rows.append(
            {
                "week_of": week.isoformat(),
                "rhythm_state": "OUT" if is_out else "BACK / HOME",
                "accounts_visited": int(group["account_key"].nunique()) if "account_key" in group.columns else 0,
                "field_days": int(group["_visit"].nunique()),
                "territories": ", ".join(territories),
            }
        )
        week = end
    return pd.DataFrame(rows, columns=columns)


def revisit_interval_summary(visits: pd.DataFrame, *, year: int) -> dict[str, float | int]:
    """Summarize actual within-account visit gaps for one calendar year."""
    if visits.empty or not {"account_key", "visit_date"}.issubset(visits.columns):
        return {"interval_count": 0, "median_days": 0.0, "p25_days": 0.0, "p75_days": 0.0}
    parsed = visits.copy()
    parsed["_visit"] = pd.to_datetime(parsed["visit_date"], errors="coerce")
    parsed = parsed[parsed["_visit"].dt.year.eq(year)].dropna(subset=["_visit"])
    gaps: list[float] = []
    for _, group in parsed.sort_values("_visit").groupby("account_key"):
        dates = group["_visit"].drop_duplicates().sort_values()
        gaps.extend(dates.diff().dropna().dt.days.astype(float).tolist())
    if not gaps:
        return {"interval_count": 0, "median_days": 0.0, "p25_days": 0.0, "p75_days": 0.0}
    series = pd.Series(gaps, dtype="float64")
    return {
        "interval_count": len(gaps),
        "median_days": float(series.median()),
        "p25_days": float(series.quantile(0.25)),
        "p75_days": float(series.quantile(0.75)),
    }

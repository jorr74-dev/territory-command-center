from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pandas as pd

from .az_excursions import AZ_ONLY, classify_home_week_excursion


RHYTHM_PATTERN = ("OUT", "BACK / HOME", "OUT", "BACK / HOME", "OUT", "OUT", "BACK / HOME")
REGULAR_ROAD_ROTATION = ("Northern California", "San Diego", "Colorado", "Los Angeles")


def _to_date(value: Any) -> date | None:
    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.date()


def _sunday_on_or_before(value: date) -> date:
    return value - timedelta(days=(value.weekday() + 1) % 7)


def _nth_weekday(year: int, month: int, weekday: int, occurrence: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (occurrence - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    next_month = date(year + (month == 12), 1 if month == 12 else month + 1, 1)
    last = next_month - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _holiday_collision(week: date, week_end: date) -> str:
    holidays: list[tuple[date, str]] = []
    for year in {week.year, week_end.year}:
        holidays.extend(
            [
                (date(year, 1, 1), "New Year's Day"),
                (_last_weekday(year, 5, 0), "Memorial Day"),
                (date(year, 7, 4), "Independence Day"),
                (_nth_weekday(year, 9, 0, 1), "Labor Day"),
                (_nth_weekday(year, 11, 3, 4), "Thanksgiving"),
                (date(year, 12, 25), "Christmas Day"),
            ]
        )
    return ", ".join(name for holiday, name in sorted(holidays) if week <= holiday <= week_end)


def infer_rhythm_anchor(calendar: pd.DataFrame) -> date:
    """Infer the seven-week rhythm anchor, preferring the latest exact block."""
    if calendar.empty or not {"week_of", "rhythm_state"}.issubset(calendar.columns):
        raise ValueError("A booked weekly calendar is required to infer rhythm")
    parsed = calendar.copy()
    parsed["_week"] = parsed["week_of"].map(_to_date)
    parsed = parsed.dropna(subset=["_week"]).sort_values("_week", kind="stable").reset_index(drop=True)
    for start in range(len(parsed) - len(RHYTHM_PATTERN), -1, -1):
        block = parsed.iloc[start : start + len(RHYTHM_PATTERN)]
        weeks = block["_week"].tolist()
        consecutive = all((weeks[index] - weeks[index - 1]).days == 7 for index in range(1, len(weeks)))
        if consecutive and tuple(block["rhythm_state"]) == RHYTHM_PATTERN:
            return weeks[0]
    base = parsed.iloc[0]["_week"]
    best_offset = 0
    best_score = -1
    for offset in range(len(RHYTHM_PATTERN)):
        score = 0
        for index, row in parsed.iterrows():
            week_index = (row["_week"] - base).days // 7
            expected = RHYTHM_PATTERN[(week_index + offset) % len(RHYTHM_PATTERN)]
            if row["rhythm_state"] == expected:
                score += index + 1
        if score > best_score:
            best_score = score
            best_offset = offset
    return base - timedelta(days=7 * best_offset)


def _coverage_territories(primary: str) -> set[str]:
    if primary in {"Los Angeles", "San Diego"}:
        return {"Southern California"}
    if primary == "Arizona":
        return {"Phoenix", "Tucson", "Las Vegas", "Ungrouped / Other"}
    return {primary}


def _due_count(coverage: pd.DataFrame, *, primary: str, week_end: date) -> int:
    if coverage.empty:
        return 0
    territories = _coverage_territories(primary)
    scoped = coverage[coverage["territory"].isin(territories)].copy()
    if primary in {"Los Angeles", "San Diego"} and "route_zones" in scoped.columns:
        target_zone = "L.A." if primary == "Los Angeles" else "San Diego"
        scoped = scoped[
            scoped["route_zones"].map(
                lambda value: target_zone in (
                    set(value) if isinstance(value, (list, tuple, set)) else {str(value)}
                )
            )
        ]
    if scoped.empty:
        return 0
    due = scoped["coverage_state"].eq("NO VERIFIED VISIT")
    next_due = pd.to_datetime(scoped.get("next_due_date", pd.Series(index=scoped.index, dtype=str)), errors="coerce").dt.date
    due = due | next_due.map(lambda value: bool(pd.notna(value) and value <= week_end))
    return int(due.sum())


def _meeting_count(schedule: pd.DataFrame, *, primary: str, week: date) -> int:
    required = {"territory", "local_date", "is_field_appointment", "is_cleared"}
    if schedule.empty or not required.issubset(schedule.columns):
        return 0
    territories = _coverage_territories(primary)
    dates = pd.to_datetime(schedule["local_date"], errors="coerce").dt.date
    end = week + timedelta(days=7)
    rows = schedule[
        schedule["territory"].isin(territories)
        & dates.map(lambda value: bool(pd.notna(value) and week <= value < end))
        & schedule["is_field_appointment"].astype(bool)
        & ~schedule["is_cleared"].astype(bool)
    ]
    if "activity_id" in rows.columns:
        return int(rows["activity_id"].nunique())
    return len(rows)


def build_forward_calendar(
    territory_calendar: pd.DataFrame,
    *,
    coverage: pd.DataFrame,
    schedule: pd.DataFrame,
    as_of: date,
    through: date,
) -> pd.DataFrame:
    """Preserve booked Sundays and project missing weeks without writing to ACT."""
    if through < as_of:
        raise ValueError("Forward-calendar end must not precede the as-of date")
    anchor = infer_rhythm_anchor(territory_calendar)
    booked = territory_calendar.copy()
    booked["_week"] = booked["week_of"].map(_to_date)
    booked = booked.dropna(subset=["_week"]).sort_values("_week", kind="stable")
    booked_by_week = {row["_week"]: row for _, row in booked.iterrows()}

    start_week = _sunday_on_or_before(as_of)
    end_week = _sunday_on_or_before(through)
    last_rotation_index = -1
    for _, row in booked[booked["_week"] < start_week].iterrows():
        primary = str(row["primary_territory"])
        if primary in REGULAR_ROAD_ROTATION:
            last_rotation_index = REGULAR_ROAD_ROTATION.index(primary)

    rows: list[dict[str, Any]] = []
    week = start_week
    vacation_pause_count = 0
    while week <= end_week:
        expected = RHYTHM_PATTERN[
            (((week - anchor).days // 7) - vacation_pause_count) % len(RHYTHM_PATTERN)
        ]
        week_end = week + timedelta(days=6)
        holiday_collision = _holiday_collision(week, week_end)
        marker = booked_by_week.get(week)
        is_vacation = marker is None and holiday_collision in {"Christmas Day", "New Year's Day"}
        if marker is not None:
            primary = str(marker["primary_territory"])
            rhythm = str(marker["rhythm_state"])
            status = "BOOKED"
            reason = "Existing corrected Sunday territory marker"
            raw_title = str(marker.get("raw_title") or "")
            overlay = str(marker.get("overlay") or "")
            source_status = str(marker.get("source_status") or "ACT BOOKED")
            correction_reason = str(marker.get("correction_reason") or "")
            if primary in REGULAR_ROAD_ROTATION:
                last_rotation_index = REGULAR_ROAD_ROTATION.index(primary)
            excursion = (
                classify_home_week_excursion(raw_title, overlay)
                if rhythm == "BACK / HOME"
                else AZ_ONLY
            )
        elif is_vacation:
            rhythm = "BACK / HOME"
            status = "VACATION"
            raw_title = ""
            overlay = holiday_collision
            source_status = "VACATION POLICY"
            correction_reason = ""
            primary = "Arizona"
            reason = "Normal Christmas/New Year home vacation; road rotation paused"
            excursion = AZ_ONLY
        else:
            rhythm = expected
            status = "PROJECTED"
            raw_title = ""
            overlay = ""
            source_status = "PROJECTED"
            correction_reason = ""
            if rhythm == "BACK / HOME":
                primary = "Arizona"
                reason = "Normal BACK/HOME rhythm week"
                excursion = AZ_ONLY
            else:
                last_rotation_index = (last_rotation_index + 1) % len(REGULAR_ROAD_ROTATION)
                primary = REGULAR_ROAD_ROTATION[last_rotation_index]
                reason = "Normal OUT rhythm + four-region road rotation"
                excursion = AZ_ONLY
        rows.append(
            {
                "week_of": week.isoformat(),
                "week_ending": week_end.isoformat(),
                "plan_status": status,
                "rhythm_state": rhythm,
                "primary_territory": primary,
                "reason": reason,
                "rhythm_exception": False if is_vacation else rhythm != expected,
                "due_accounts": _due_count(coverage, primary=primary, week_end=week_end),
                "fixed_meetings": _meeting_count(schedule, primary=primary, week=week),
                "holiday_collision": holiday_collision,
                "trip_start": (week + timedelta(days=2)).isoformat() if rhythm == "OUT" else "",
                "trip_end": (week + timedelta(days=5)).isoformat() if rhythm == "OUT" else "",
                "raw_title": raw_title,
                "overlay": overlay,
                "source_status": source_status,
                "correction_reason": correction_reason,
                "excursion": excursion,
            }
        )
        if is_vacation:
            vacation_pause_count += 1
        week += timedelta(days=7)
    return pd.DataFrame(rows)

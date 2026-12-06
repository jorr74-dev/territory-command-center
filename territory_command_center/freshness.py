from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

# A daily 05:45 refresh that writes every cache within seconds should never leave
# the four ACT caches more than an hour apart, and never older than ~a day + slack.
DEFAULT_SKEW_HOURS = 1.0
DEFAULT_STALE_HOURS = 30.0


def parse_stamp(value: Any) -> datetime | None:
    """Parse an ISO-8601 refreshed_at stamp; naive stamps are assumed local time."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed


def assess_cache_freshness(
    stamps: dict[str, Any],
    *,
    now: datetime | None = None,
    skew_hours: float = DEFAULT_SKEW_HOURS,
    stale_hours: float = DEFAULT_STALE_HOURS,
) -> dict[str, Any]:
    """Compare the refreshed_at stamps of the ACT caches.

    Returns ``{"ok", "problems", "oldest", "newest", "spread_hours", "parsed"}``.
    ``problems`` is a list of literal, operator-readable sentences. A cache whose
    stamp is missing/unparseable is a problem (a half-finished refresh leaves the
    note cache on yesterday's stamp while groups/schedule carry today's).
    """
    now = now or datetime.now().astimezone()
    if now.tzinfo is None:
        now = now.astimezone()
    parsed: dict[str, datetime | None] = {name: parse_stamp(value) for name, value in stamps.items()}
    problems: list[str] = []
    for name, stamp in parsed.items():
        if stamp is None:
            problems.append(f"{name}: no usable refreshed_at stamp ({stamps.get(name) or 'missing'}).")
    known = {name: stamp for name, stamp in parsed.items() if stamp is not None}
    oldest = newest = None
    spread_hours = 0.0
    if known:
        oldest_name, oldest = min(known.items(), key=lambda item: item[1])
        newest_name, newest = max(known.items(), key=lambda item: item[1])
        spread_hours = (newest - oldest).total_seconds() / 3600
        if spread_hours > skew_hours:
            problems.append(
                f"Caches disagree by {spread_hours:.1f} h: {newest_name} {newest.isoformat(timespec='minutes')} vs "
                f"{oldest_name} {oldest.isoformat(timespec='minutes')} — the last refresh did not finish end-to-end."
            )
        for name, stamp in sorted(known.items(), key=lambda item: item[1]):
            age_hours = (now - stamp).total_seconds() / 3600
            if age_hours > stale_hours:
                problems.append(f"{name} is {age_hours:.0f} h old ({stamp.isoformat(timespec='minutes')}); limit {stale_hours:.0f} h.")
    return {
        "ok": not problems,
        "problems": problems,
        "oldest": oldest.isoformat(timespec="minutes") if oldest else None,
        "newest": newest.isoformat(timespec="minutes") if newest else None,
        "spread_hours": round(spread_hours, 2),
        "parsed": {name: (stamp.isoformat(timespec="seconds") if stamp else None) for name, stamp in parsed.items()},
    }


def freshness_window(now: datetime, stale_hours: float = DEFAULT_STALE_HOURS) -> datetime:
    return now - timedelta(hours=stale_hours)


__all__ = ["assess_cache_freshness", "parse_stamp", "freshness_window", "DEFAULT_SKEW_HOURS", "DEFAULT_STALE_HOURS", "timezone"]

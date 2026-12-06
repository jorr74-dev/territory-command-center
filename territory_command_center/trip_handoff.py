from __future__ import annotations

from datetime import date
from typing import Any, MutableMapping


SOCAL_FIELD_TERRITORIES = {"Los Angeles", "San Diego"}


def apply_trip_handoff(
    session: MutableMapping[str, Any],
    *,
    field_start: date,
    primary: str,
) -> None:
    """Load a calendar/readiness week into Trip Builder without touching ACT."""
    session["trip_start_date"] = field_start
    session["trip_territory"] = "Southern California" if primary in SOCAL_FIELD_TERRITORIES else primary
    if primary in SOCAL_FIELD_TERRITORIES:
        session["trip_route_zone"] = primary
    session["trip_handoff_active"] = True


def resolve_trip_territory(
    selected_territory: str,
    trip_territories: list[str],
    session: MutableMapping[str, Any],
) -> str:
    """Honor an explicit week handoff over the sidebar territory filter."""
    handed_off = str(session.get("trip_territory") or "")
    if session.get("trip_handoff_active") and handed_off in trip_territories:
        return handed_off
    if selected_territory != "All Territories" and selected_territory in trip_territories:
        session["trip_territory"] = selected_territory
        return selected_territory
    if handed_off not in trip_territories:
        session["trip_territory"] = trip_territories[0] if trip_territories else ""
    return str(session.get("trip_territory") or "")

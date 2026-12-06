from __future__ import annotations

from datetime import date

from territory_command_center.trip_handoff import apply_trip_handoff, resolve_trip_territory


def test_handoff_survives_sidebar_territory_filter():
    session: dict[str, object] = {}
    apply_trip_handoff(session, field_start=date(2026, 9, 1), primary="San Diego")

    territory = resolve_trip_territory(
        selected_territory="Phoenix",
        trip_territories=["Colorado", "Phoenix", "Southern California"],
        session=session,
    )

    assert session["trip_start_date"] == date(2026, 9, 1)
    assert session["trip_territory"] == "Southern California"
    assert session["trip_route_zone"] == "San Diego"
    assert territory == "Southern California"


def test_sidebar_still_sets_trip_territory_without_handoff():
    session: dict[str, object] = {}
    territory = resolve_trip_territory(
        selected_territory="Phoenix",
        trip_territories=["Colorado", "Phoenix", "Southern California"],
        session=session,
    )
    assert territory == "Phoenix"
    assert session["trip_territory"] == "Phoenix"

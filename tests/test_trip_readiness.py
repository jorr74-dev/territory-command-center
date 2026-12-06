from __future__ import annotations

import json

import pandas as pd

from territory_command_center.trip_readiness import build_trip_readiness, load_travel_commitments


def _forward() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "week_of": "2026-08-23",
                "plan_status": "BOOKED",
                "rhythm_state": "BACK / HOME",
                "primary_territory": "Arizona",
                "trip_start": "",
                "trip_end": "",
                "fixed_meetings": 0,
                "due_accounts": 10,
                "source_status": "ACT BOOKED",
                "overlay": "",
            },
            {
                "week_of": "2026-08-30",
                "plan_status": "BOOKED",
                "rhythm_state": "OUT",
                "primary_territory": "San Diego",
                "trip_start": "2026-09-01",
                "trip_end": "2026-09-04",
                "fixed_meetings": 4,
                "due_accounts": 9,
                "source_status": "ACT BOOKED",
                "overlay": "ACT typo: San Deigo",
            },
            {
                "week_of": "2026-09-13",
                "plan_status": "PROJECTED",
                "rhythm_state": "OUT",
                "primary_territory": "Colorado",
                "trip_start": "2026-09-15",
                "trip_end": "2026-09-18",
                "fixed_meetings": 0,
                "due_accounts": 14,
                "source_status": "PROJECTED",
                "overlay": "",
            },
        ]
    )


def test_trip_readiness_requires_flight_hotel_and_ground_for_road_week():
    commitments = pd.DataFrame(
        [
            {"week_of": "2026-08-30", "kind": "FLIGHT", "status": "CONFIRMED", "provider": "Airline", "start": "2026-09-01T08:00:00-07:00", "end": "2026-09-01T09:30:00-07:00", "source": "STARRED EMAIL"},
            {"week_of": "2026-08-30", "kind": "HOTEL", "status": "CONFIRMED", "provider": "Hotel", "start": "2026-09-01", "end": "2026-09-04", "source": "STARRED EMAIL"},
            {"week_of": "2026-08-30", "kind": "GROUND", "status": "CONFIRMED", "provider": "Rental", "start": "2026-09-01", "end": "2026-09-04", "source": "STARRED EMAIL"},
        ]
    )

    result = build_trip_readiness(_forward(), commitments=commitments)

    assert result["week_of"].tolist() == ["2026-08-30", "2026-09-13"]
    booked = result.set_index("week_of").loc["2026-08-30"]
    assert booked["flight_status"] == "CONFIRMED"
    assert booked["flight_provider"] == "Airline"
    assert booked["hotel_status"] == "CONFIRMED"
    assert booked["hotel_provider"] == "Hotel"
    assert booked["ground_status"] == "CONFIRMED"
    assert booked["ground_provider"] == "Rental"
    assert booked["overall_status"] == "READY FOR TRIP BUILD"
    assert booked["appointment_status"] == "4 ACT MEETINGS"
    assert booked["event_status"] == "NOT REQUIRED"
    assert booked["event_provider"] == ""


def test_projected_or_missing_travel_never_claims_ready():
    result = build_trip_readiness(_forward(), commitments=pd.DataFrame())

    booked = result.set_index("week_of").loc["2026-08-30"]
    projected = result.set_index("week_of").loc["2026-09-13"]
    assert booked["overall_status"] == "TRAVEL NOT READY"
    assert booked["missing_requirements"] == "FLIGHT / HOTEL / GROUND"
    assert booked["hotel_provider"] == ""
    assert booked["ground_provider"] == ""
    assert projected["overall_status"] == "TERRITORY PROJECTED"


def test_commitment_loader_keeps_operational_fields_and_discards_confirmation_codes(tmp_path):
    path = tmp_path / "travel.json"
    path.write_text(
        json.dumps(
            {
                "refreshed_at": "2026-08-22T20:00:00-07:00",
                "commitments": [
                    {
                        "week_of": "2026-08-30",
                        "kind": "flight",
                        "status": "confirmed",
                        "provider": "Airline",
                        "start": "2026-09-01T08:00:00-07:00",
                        "end": "2026-09-01T09:30:00-07:00",
                        "source": "starred email",
                        "evidence": "Flight receipt subject",
                        "confirmation_code": "DO-NOT-KEEP",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    commitments, metadata = load_travel_commitments(path)

    assert metadata["refreshed_at"] == "2026-08-22T20:00:00-07:00"
    assert "confirmation_code" not in commitments.columns
    assert "commitments" not in metadata
    assert "confirmation_code" not in json.dumps(metadata)
    assert commitments.iloc[0]["kind"] == "FLIGHT"
    assert commitments.iloc[0]["status"] == "CONFIRMED"


def test_overlay_typo_or_pca_note_is_not_an_event():
    forward = _forward()
    forward.loc[forward["week_of"].eq("2026-08-30"), "overlay"] = "Jimmy correction: week before PCA"

    result = build_trip_readiness(forward, commitments=pd.DataFrame())

    booked = result.set_index("week_of").loc["2026-08-30"]
    assert booked["event_status"] == "NOT REQUIRED"
    assert booked["event_provider"] == ""


def test_event_cache_row_confirms_event_without_touching_travel_kinds():
    commitments = pd.DataFrame(
        [
            {
                "week_of": "2026-08-30",
                "kind": "EVENT",
                "status": "CONFIRMED",
                "provider": "PCA",
                "start": "2026-09-01",
                "end": "2026-09-03",
            }
        ]
    )

    result = build_trip_readiness(_forward(), commitments=commitments)
    booked = result.set_index("week_of").loc["2026-08-30"]
    assert booked["event_status"] == "CONFIRMED"
    assert booked["event_provider"] == "PCA"
    assert booked["flight_status"] == "MISSING"
    assert booked["overall_status"] == "TRAVEL NOT READY"


def test_commitment_outside_week_does_not_confirm_travel():
    commitments = pd.DataFrame(
        [
            {
                "week_of": "2026-08-30",
                "kind": "FLIGHT",
                "status": "CONFIRMED",
                "provider": "Airline",
                "start": "2026-07-01T08:00:00-07:00",
                "end": "2026-07-01T09:30:00-07:00",
            },
            {
                "week_of": "2026-08-30",
                "kind": "HOTEL",
                "status": "CONFIRMED",
                "provider": "Hotel",
                "start": "2026-09-01",
                "end": "2026-09-04",
            },
            {
                "week_of": "2026-08-30",
                "kind": "GROUND",
                "status": "CONFIRMED",
                "provider": "Rental",
            },
        ]
    )

    result = build_trip_readiness(_forward(), commitments=commitments)
    booked = result.set_index("week_of").loc["2026-08-30"]
    assert booked["flight_status"] == "MISSING"
    assert booked["flight_provider"] == ""
    assert booked["hotel_status"] == "CONFIRMED"
    assert booked["hotel_provider"] == "Hotel"
    assert booked["ground_status"] == "MISSING"
    assert booked["overall_status"] == "TRAVEL NOT READY"

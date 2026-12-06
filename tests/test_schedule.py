from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd

from territory_command_center.schedule import appointment_locks_for_trip, build_daily_capacity, normalize_schedule


def _accounts() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "account_key": "ca-contact",
                "account": "San Diego Account",
                "territory": "Southern California",
                "status_code": "A",
                "state": "CA",
            },
            {
                "account_key": "az-contact",
                "account": "Phoenix Account",
                "territory": "Phoenix",
                "status_code": "B",
                "state": "AZ",
            },
        ]
    )


def test_normalize_schedule_matches_accounts_and_uses_territory_local_time():
    tasks = [
        {
            "id": "meeting-ca",
            "startTime": "2026-08-25T16:00:00+00:00",
            "endTime": "2026-08-25T17:00:00+00:00",
            "activityTypeName": "Meeting",
            "subject": "Visit Sam",
            "scheduledWithCompany": "Wrong fallback name",
            "contacts": [{"id": "ca-contact"}],
            "isCleared": False,
        },
        {
            "id": "call-az",
            "startTime": "2026-08-25T16:10:00+00:00",
            "endTime": "2026-08-25T16:20:00+00:00",
            "activityTypeName": "Call",
            "subject": "Follow up",
            "scheduledWithCompany": "Phoenix Account",
            "contacts": [{"id": "az-contact"}],
            "isCleared": False,
        },
    ]

    result = normalize_schedule(tasks, _accounts(), now_utc=datetime(2026, 8, 22, tzinfo=timezone.utc))

    ca = result.set_index("activity_id").loc["meeting-ca"]
    assert ca["account"] == "San Diego Account"
    assert ca["territory"] == "Southern California"
    assert ca["local_date"] == "2026-08-25"
    assert ca["local_time"] == "09:00 AM"
    assert ca["timezone"] == "America/Los_Angeles"
    assert bool(ca["is_field_appointment"]) is True

    az = result.set_index("activity_id").loc["call-az"]
    assert az["local_time"] == "09:10 AM"
    assert az["timezone"] == "America/Phoenix"
    assert bool(az["is_field_appointment"]) is False


def test_normalize_schedule_matches_supplemental_accounts_by_reviewed_act_contact_id():
    accounts = pd.DataFrame(
        [
            {
                "account_key": "supplemental:OAKHAVEN CIGAR AND CASK",
                "account": "OAKHAVEN CIGAR AND CASK",
                "territory": "Ungrouped / Other",
                "status_code": "A",
                "state": "SC",
                "is_supplemental": True,
                "route_eligible": False,
                "act_contact_id": "00000000-0000-4000-8000-000000000015",
            }
        ]
    )
    tasks = [
        {
            "id": "call-oakhaven",
            "startTime": "2026-08-31T16:00:00+00:00",
            "endTime": "2026-08-31T16:10:00+00:00",
            "activityTypeName": "Call",
            "subject": "Riley",
            "scheduledWithCompany": "Oakhaven Cigar & Cask",
            "contacts": [{"id": "00000000-0000-4000-8000-000000000015"}],
            "isCleared": False,
        }
    ]

    result = normalize_schedule(tasks, accounts, now_utc=datetime(2026, 8, 22, tzinfo=timezone.utc)).iloc[0]

    assert result["match_status"] == "MATCHED"
    assert result["account_key"] == "supplemental:OAKHAVEN CIGAR AND CASK"
    assert result["account"] == "OAKHAVEN CIGAR AND CASK"
    assert result["status_code"] == "A"
    assert result["timezone"] == "America/New_York"


def test_daily_capacity_counts_only_open_meetings_against_five_account_target():
    schedule = pd.DataFrame(
        [
            {"local_date": "2026-08-25", "activity_id": "m1", "is_field_appointment": True, "is_cleared": False},
            {"local_date": "2026-08-25", "activity_id": "m2", "is_field_appointment": True, "is_cleared": False},
            {"local_date": "2026-08-25", "activity_id": "c1", "is_field_appointment": False, "is_cleared": False},
            {"local_date": "2026-08-25", "activity_id": "old", "is_field_appointment": True, "is_cleared": True},
        ]
    )

    capacity = build_daily_capacity(schedule, target_accounts=5)

    row = capacity.iloc[0]
    assert row["local_date"] == "2026-08-25"
    assert row["locked_meetings"] == 2
    assert row["open_slots"] == 3
    assert row["over_capacity"] == 0


def test_daily_capacity_defaults_to_four_for_arizona_home_days():
    rows = []
    for day, territory in [("2026-09-09", "Phoenix"), ("2026-09-10", "Tucson"), ("2026-09-11", "Southern California")]:
        rows.extend({"local_date": day, "territory": territory, "activity_id": f"{day}-{i}",
                     "is_field_appointment": True, "is_cleared": False} for i in range(4))
    schedule = pd.DataFrame(rows)
    capacity = build_daily_capacity(schedule).set_index("local_date")
    assert capacity["target_accounts"].to_dict() == {"2026-09-09": 4, "2026-09-10": 4, "2026-09-11": 5}
    assert capacity["open_slots"].to_dict() == {"2026-09-09": 0, "2026-09-10": 0, "2026-09-11": 1}
    assert build_daily_capacity(schedule, target_accounts=5)["target_accounts"].eq(5).all()


def test_appointment_locks_select_only_matched_open_meetings_in_trip_window():
    schedule = pd.DataFrame(
        [
            {"account_key": "a", "local_date": "2026-08-25", "territory": "Phoenix", "is_field_appointment": True, "is_cleared": False, "match_status": "MATCHED"},
            {"account_key": "b", "local_date": "2026-08-26", "territory": "Phoenix", "is_field_appointment": False, "is_cleared": False, "match_status": "MATCHED"},
            {"account_key": "c", "local_date": "2026-08-27", "territory": "Tucson", "is_field_appointment": True, "is_cleared": False, "match_status": "MATCHED"},
            {"account_key": "d", "local_date": "2026-08-28", "territory": "Phoenix", "is_field_appointment": True, "is_cleared": True, "match_status": "MATCHED"},
            {"account_key": "e", "local_date": "2026-08-28", "territory": "Phoenix", "is_field_appointment": True, "is_cleared": False, "match_status": "UNMATCHED"},
        ]
    )

    locks, meetings = appointment_locks_for_trip(
        schedule,
        territory="Phoenix",
        trip_dates=["2026-08-25", "2026-08-26", "2026-08-27", "2026-08-28"],
    )

    assert locks == {"a": "2026-08-25"}
    assert meetings["account_key"].tolist() == ["a"]

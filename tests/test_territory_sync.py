from __future__ import annotations

from datetime import date

import pandas as pd

from territory_command_center.territory_sync import (
    build_synced_territory_calendar,
    classify_territory_title,
    load_territory_calendar_cache,
    save_territory_calendar_cache,
)


def test_title_classifier_handles_act_codes_and_typo():
    expected = {
        "AZ": "Arizona",
        "Colo / ABC123": "Colorado",
        "LA / DEF456": "Los Angeles",
        "Norcal/GHI789": "Northern California",
        "San Deigo JKL012": "San Diego",
        "Philly": "Pennsylvania",
        "AZ/NM MNO345": "Arizona",
        "AZ/Nica Tour Sample Lounge 28-1": "Nicaragua",
        "PCA/AZ": "New Orleans",
    }
    assert {title: classify_territory_title(title) for title in expected} == expected
    assert classify_territory_title("[A] Event 5-8") == ""


def test_sync_applies_human_override_over_raw_act_title_and_preserves_provenance():
    tasks = [
        {
            "id": "task-pa",
            "startTime": "2026-04-05T19:00:00+00:00",
            "activityTypeName": "To-do",
            "subject": "AZ",
            "isCleared": True,
        }
    ]
    overrides = {
        "2026-04-05": {
            "primary_territory": "Pennsylvania",
            "reason": "Jimmy confirmed Pennsylvania",
        }
    }

    calendar, issues = build_synced_territory_calendar(
        tasks,
        overrides=overrides,
        fallback=pd.DataFrame(),
    )

    assert issues.empty
    row = calendar.iloc[0]
    assert row["week_of"] == "2026-04-05"
    assert row["raw_title"] == "AZ"
    assert row["primary_territory"] == "Pennsylvania"
    assert row["source_status"] == "LOCALLY CORRECTED"
    assert row["source_task_id"] == "task-pa"
    assert row["correction_reason"] == "Jimmy confirmed Pennsylvania"
    assert row["rhythm_state"] == "OUT"


def test_sync_keeps_workbook_fallback_when_act_marker_is_missing():
    fallback = pd.DataFrame(
        [
            {
                "week_of": "2026-01-04",
                "raw_title": "San Diego",
                "primary_territory": "San Diego",
                "overlay": "",
                "expenses": "receipt evidence",
                "rhythm_state": "OUT",
            }
        ]
    )

    calendar, issues = build_synced_territory_calendar([], overrides={}, fallback=fallback)

    assert issues.empty
    row = calendar.iloc[0]
    assert row["source_status"] == "WORKBOOK FALLBACK"
    assert row["expenses"] == "receipt evidence"


def test_sync_flags_duplicate_sunday_markers_and_uses_override_to_resolve():
    tasks = [
        {"id": "one", "startTime": "2026-05-24T19:00:00+00:00", "activityTypeName": "To-do", "subject": "AZ"},
        {"id": "two", "startTime": "2026-05-24T20:00:00+00:00", "activityTypeName": "To-do", "subject": "Colo"},
    ]
    overrides = {"2026-05-24": {"primary_territory": "New Mexico", "reason": "Confirmed Albuquerque"}}

    calendar, issues = build_synced_territory_calendar(tasks, overrides=overrides, fallback=pd.DataFrame())

    assert len(calendar) == 1
    assert calendar.iloc[0]["primary_territory"] == "New Mexico"
    assert issues.iloc[0]["issue"] == "MULTIPLE ACT SUNDAY MARKERS"
    assert issues.iloc[0]["week_of"] == "2026-05-24"


def test_cache_round_trip_retains_metadata_calendar_and_issues(tmp_path):
    calendar = pd.DataFrame([{"week_of": "2026-08-23", "primary_territory": "Arizona", "rhythm_state": "BACK / HOME"}])
    issues = pd.DataFrame([{"week_of": "2026-08-23", "issue": "TEST"}])
    path = tmp_path / "territory.json"

    save_territory_calendar_cache(
        path,
        calendar,
        issues,
        refreshed_at="2026-08-22T20:00:00-07:00",
        metadata={"baseline_as_of": "2026-08-15"},
    )
    loaded_calendar, loaded_issues, metadata = load_territory_calendar_cache(path)

    assert loaded_calendar.iloc[0]["week_of"] == "2026-08-23"
    assert loaded_calendar.iloc[0]["primary_territory"] == "Arizona"
    assert loaded_calendar.iloc[0]["rhythm_state"] == "BACK / HOME"
    assert loaded_calendar.iloc[0]["excursion"] == "AZ_ONLY"
    assert loaded_issues.to_dict("records") == issues.to_dict("records")
    assert metadata["refreshed_at"] == "2026-08-22T20:00:00-07:00"
    assert metadata["baseline_as_of"] == "2026-08-15"

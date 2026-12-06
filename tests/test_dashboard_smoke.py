from __future__ import annotations

import csv
import json
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import Workbook
from streamlit.testing.v1 import AppTest


@pytest.fixture(autouse=True)
def _sample_field_base(tmp_path, monkeypatch):
    # The San Diego house-base anchor is operator-private and never committed;
    # give the app a fictional one so Trip Builder renders without local files.
    anchor = tmp_path / "sample_field_base.json"
    anchor.write_text(json.dumps({"label": "Sample field base", "latitude": 33.2, "longitude": -117.35}), encoding="utf-8")
    monkeypatch.setenv("TCC_SAN_DIEGO_HOUSE_CONFIG", str(anchor))


def _write_sources(root: Path):
    master = root / "master.xlsx"
    ledger = root / "ledger.xlsx"
    cache = root / "groups"
    cache.mkdir()

    wb = Workbook()
    ws = wb.active
    ws.title = "Master Accounts"
    ws.append([
        "Office Account", "ACT Contact ID", "Recommended Tier", "YTD Sales",
        "Route Eligible", "Account Role", "ACT Company", "ACT Address", "ACT City",
        "ACT State", "ACT ZIP", "Latitude", "Longitude", "Match Status",
    ])
    ws.append(["Current", "current", "A", 10000, "YES", "Field Account", "Current", "1 Main", "San Diego", "CA", "92101", 32.72, -117.16, "AUTO"])
    wb.save(master)

    wb = Workbook()
    ws = wb.active
    ws.title = "Accounts"
    ws.append(["Account", "Running Total", "Current Tier"])
    ws.append(["Current", 11000, "A"])
    wb.save(ledger)

    (cache / "Southern California.json").write_text(json.dumps({
        "zone": "Southern California",
        "refreshed_at": "2026-08-22T12:00:00-07:00",
        "source_group_ids": ["phx"],
        "contacts": [
            {"id": "current", "company": "Current", "idStatus": "Customer", "businessAddress": {"line1": "1 Main", "city": "San Diego", "state": "CA", "postalCode": "92101", "latitude": 32.72, "longitude": -117.16}},
            {"id": "opp", "company": "Opportunity", "idStatus": "Prospect", "businessAddress": {"line1": "2 Main", "city": "Burbank", "state": "CA", "postalCode": "91502", "latitude": 34.18, "longitude": -118.31}},
        ],
    }), encoding="utf-8")
    next_tuesday = date.today() + timedelta(days=(1 - date.today().weekday()) % 7)
    next_monday = date.today() + timedelta(days=(7 - date.today().weekday()) % 7)
    schedule = root / "schedule.json"
    schedule.write_text(json.dumps({
        "refreshed_at": "2026-08-22T17:00:00-07:00",
        "tasks": [
            {
                "id": "meeting-current",
                "startTime": f"{next_tuesday.isoformat()}T16:00:00+00:00",
                "endTime": f"{next_tuesday.isoformat()}T17:00:00+00:00",
                "activityTypeName": "Meeting",
                "subject": "Current appointment",
                "scheduledWithCompany": "Current",
                "contacts": [{"id": "current"}],
                "isCleared": False,
            },
            {
                "id": "call-current",
                "startTime": f"{next_monday.isoformat()}T16:00:00+00:00",
                "endTime": f"{next_monday.isoformat()}T16:10:00+00:00",
                "activityTypeName": "Call",
                "subject": "Current call",
                "scheduledWithCompany": "Current",
                "contacts": [{"id": "current"}],
                "isCleared": False,
            },
        ],
    }), encoding="utf-8")
    notes = root / "notes.json"
    notes.write_text(json.dumps({
        "refreshed_at": "2026-08-22T18:00:00-07:00",
        "notes_by_contact": {
            "current": [{
                "id": "visit-current",
                "displayDate": f"{(date.today() - timedelta(days=10)).isoformat()}T16:00:00+00:00",
                "noteText": "Met with Current and reviewed the account.",
            }],
        },
    }), encoding="utf-8")
    weekly = root / "weekly-territory.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "WeeklyLog"
    ws["B3"] = date.today()
    headers = ["Sunday", "Week ending", "ISO", "Month", "ACT title (raw)", "Primary territory", "Overlay"]
    for column, value in enumerate(headers, start=1):
        ws.cell(5, column, value)
    current_sunday = date.today() - timedelta(days=(date.today().weekday() + 1) % 7)
    ws.cell(6, 1, current_sunday)
    ws.cell(6, 5, "AZ")
    ws.cell(6, 6, "Philadelphia")
    ws.cell(6, 7, "Corrected road marker")
    wb.save(weekly)
    history_root = root / "sales-history"
    normalized = history_root / "normalized"
    normalized.mkdir(parents=True)
    analysis = normalized / "analysis.csv"
    pd.DataFrame([{
        "account": "Current", "source_account": "Current", "state": "CA",
        "current_shipping_master": "YES", "scope_class": "CURRENT SHIPPING MASTER",
        "account_status": "ACTIVE", "status_reason": "Test fixture",
        "sales_2024": 9000, "tier_2024": "A", "sales_2025": 10000, "tier_2025": "A",
        "sales_2026_ytd": 12000, "tier_2026_ytd": "A", "pct_of_2025_attained": 120.0,
        "straight_line_2026_projection": 18610.17, "projected_vs_2025_pct": 86.10,
        "trend": "ALREADY ABOVE FULL-YEAR 2025", "recommended_action": "PROTECT / GROW",
        "history_2024_2025": "REPORTED", "source_type": "TEST", "source_note": "",
        "evidence_source": "TEST", "included_in_provisional_total": "YES",
    }]).to_csv(analysis, index=False)
    summary = normalized / "summary.json"
    summary.write_text(json.dumps({
        "status": "SUCCESS", "as_of": "2026-08-24", "provisional_2024_full_year": 9000,
        "provisional_2025_full_year": 10000, "provisional_2026_ytd": 12000,
        "pct_of_full_2025_attained": 120.0, "straight_line_2026_projection": 18610.17,
        "projected_vs_2025_pct": 86.10, "current_master_matched_2026": 12000,
        "known_exclusions_2026": 0, "queue_counts": {
            "lapsed": 0, "reactivated_or_new": 0, "growth": 1, "decline": 0,
            "dormant": 0, "known_nonrecovery": 0,
        },
    }), encoding="utf-8")
    manifest = history_root / "CURRENT_ANALYSIS.json"
    manifest.write_text(json.dumps({
        "as_of": "2026-08-24", "analysis_csv": "normalized/analysis.csv",
        "analysis_summary": "normalized/summary.json", "confirmed_2026_ytd": 12000,
        "dashboard_integrated": True,
    }), encoding="utf-8")
    competitor_cache = root / "competitor-evidence.json"
    competitor_cache.write_text(json.dumps({
        "metadata": {
            "observed_at": "2026-08-29T15:30:00-07:00",
            "scope": "AZ + CA + CO",
            "source_counts": {"Padron": 1, "Arturo Fuente": 1, "Rocky Patel": 0},
            "evidence_count": 2,
            "source_urls": ["https://padron.test", "https://fuente.test"],
        },
        "evidence": [
            {
                "brand": "Padron", "store_name": "Arizona Prospect", "address": "100 Main St",
                "city": "Phoenix", "state": "AZ", "zip": "85001", "latitude": 33.45,
                "longitude": -112.07, "source_id": "p1", "source_url": "https://padron.test",
                "observed_at": "2026-08-29T15:30:00-07:00",
            },
            {
                "brand": "Arturo Fuente", "store_name": "Arizona Prospect Cigars", "address": "100 N Main Street",
                "city": "Phoenix", "state": "AZ", "zip": "85001", "latitude": 33.4501,
                "longitude": -112.0701, "source_id": "f1", "source_url": "https://fuente.test",
                "observed_at": "2026-08-29T15:30:00-07:00",
            },
        ],
    }), encoding="utf-8")
    wholesaler_targets = root / "wholesaler-targets.json"
    wholesaler_targets.write_text(json.dumps({
        "targets": [{
            "name": "Test Wholesale",
            "city": "Vernon",
            "state": "CA",
            "address": "100 Wholesale Way",
            "latitude": 34.0,
            "longitude": -118.2,
            "territories": ["L.A."],
            "buyers": ["Pat"],
            "reason": "Test named wholesale house",
        }]
    }), encoding="utf-8")
    return master, ledger, cache, schedule, notes, weekly, manifest, competitor_cache, wholesaler_targets


def _write_overlay_fixture(root: Path):
    new_accounts = root / "new_accounts.csv"
    transactions = root / "transactions.csv"
    report_state = root / "current_report_state.json"
    new_accounts.write_text(
        "account,opening_balance,address,city,state,zip,notes\n"
        "VISTA VERDE SMOKE SHOP,0.00,1200 sample valley rd,escondido,CA,92025,new\n"
        "PINEBROOK CIGARS,0.00,77 Sample Shore Dr,Wilmington,NC,28401,new\n",
        encoding="utf-8",
    )
    with transactions.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["account", "subtotal", "discount", "order_date", "source_file", "core", "soga", "flav", "disc", "bulk"])
        writer.writeheader()
        writer.writerow({
            "account": "VISTA VERDE SMOKE SHOP", "subtotal": "697.80", "discount": "105.00",
            "order_date": "2026-09-03", "source_file": "a.pdf", "core": "592.80",
            "soga": "0", "flav": "0", "disc": "0", "bulk": "0",
        })
        writer.writerow({
            "account": "PINEBROOK CIGARS", "subtotal": "298.80", "discount": "0.00",
            "order_date": "2026-08-24", "source_file": "b.pdf", "core": "298.80",
            "soga": "0", "flav": "0", "disc": "0", "bulk": "0",
        })
    report_state.write_text(json.dumps({"as_of_date": "2026-09-08"}), encoding="utf-8")
    return new_accounts, transactions, report_state


def test_dashboard_renders_all_decision_surfaces_without_exception(tmp_path, monkeypatch):
    master, ledger, cache, schedule, notes, weekly, manifest, competitor_cache, wholesaler_targets = _write_sources(tmp_path)
    monkeypatch.setenv("TCC_MASTER_PATH", str(master))
    monkeypatch.setenv("TCC_LEDGER_PATH", str(ledger))
    monkeypatch.setenv("TCC_GROUP_CACHE", str(cache))
    monkeypatch.setenv("TCC_TASK_CACHE", str(schedule))
    monkeypatch.setenv("TCC_NOTE_CACHE", str(notes))
    monkeypatch.setenv("TCC_WEEKLY_TERRITORY_PATH", str(weekly))
    monkeypatch.setenv("TCC_TERRITORY_CACHE", str(tmp_path / "missing-territory-cache.json"))
    monkeypatch.setenv("TCC_TRAVEL_CACHE", str(tmp_path / "missing-travel-cache.json"))
    monkeypatch.setenv("TCC_SALES_HISTORY_MANIFEST", str(manifest))
    monkeypatch.setenv("TCC_COMPETITOR_CACHE", str(competitor_cache))
    monkeypatch.setenv("TCC_WHOLESALER_TARGETS", str(wholesaler_targets))
    monkeypatch.setenv("TCC_NEW_ACCOUNTS_PATH", str(tmp_path / "missing-new-accounts.csv"))
    monkeypatch.setenv("TCC_TRANSACTIONS_PATH", str(tmp_path / "missing-transactions.csv"))
    monkeypatch.setenv("TCC_REPORT_STATE_PATH", str(tmp_path / "missing-report-state.json"))

    app_path = Path(__file__).parents[1] / "app.py"
    at = AppTest.from_file(str(app_path), default_timeout=20).run()

    assert not at.exception
    assert at.title[0].value == "Territory Command Center"
    assert [tab.label for tab in at.tabs] == [
        "Cockpit", "Map", "Accounts", "Sales Trends", "Prospecting", "Coverage", "Forward Calendar", "Trip Readiness", "Monday Calls", "Schedule", "Trip Builder", "Deployment Compare", "Data Quality", "Rep Mode"
    ]
    assert any(metric.label == "Current Sales" and metric.value == "$12,000" for metric in at.metric)
    assert any(metric.label == "2024 Full Year" and metric.value == "$9,000" for metric in at.metric)
    assert any(metric.label == "2026 YTD" and metric.value == "$12,000" for metric in at.metric)
    assert any(metric.label == "Known No-Recovery" and metric.value == "0" for metric in at.metric)
    assert any(metric.label == "Current Accounts" and metric.value == "1" for metric in at.metric)
    assert any(metric.label == "ACT-only (O)" and metric.value == "1" for metric in at.metric)
    assert any(metric.label == "Competitor-backed" and metric.value == "1" for metric in at.metric)
    assert any(metric.label == "Wholesalers" and metric.value == "1" for metric in at.metric)
    assert any(metric.label == "Verified visit notes" and metric.value == "1" for metric in at.metric)
    inputs = {item.label: item.value for item in at.number_input}
    assert inputs["Field days"] == 4
    assert inputs["Maximum stops/day"] == 5
    assert inputs["Compare field days"] == 4
    assert inputs["Compare stops/day"] == 5
    assert inputs["Field cadence days"] == 42
    assert any(item.label == "Trip starts" for item in at.date_input)
    assert any(item.label == "Plan through" for item in at.date_input)
    assert any(item.label == "Call-day Monday" for item in at.date_input)
    assert any(item.label == "Practical start" for item in at.time_input)
    assert any(item.label == "Practical end" for item in at.time_input)
    assert any(item.label == "Load selected week into Trip Builder" for item in at.button)
    assert any(item.label == "Refresh competitor research (AZ + CA + CO)" for item in at.button)
    assert any(item.label == "Export forward calendar" for item in at.get("download_button"))
    assert any(item.label == "Export trip readiness" for item in at.get("download_button"))
    assert any(item.label == "Load readiness week into Trip Builder" for item in at.button)
    assert any(metric.label == "Ready for trip build" and metric.value == "0" for metric in at.metric)
    assert any(item.value == "Wholesale hunt" for item in at.subheader)
    assert any(item.value == "Competitor-backed opportunities" for item in at.subheader)
    assert any(item.value == "ACT-only database cleanup" for item in at.subheader)
    assert not any(item.label == "Export ACT-only cleanup queue" for item in at.get("download_button"))
    assert any("Account-row rounding variance" in item.value for item in at.caption)
    readiness_tables = [frame.value for frame in at.dataframe if "Requirement" in getattr(frame, "value", pd.DataFrame()).columns]
    assert readiness_tables, "Trip Readiness checklist did not render"
    checklist = readiness_tables[0]
    hotel = checklist.loc[checklist["Requirement"].eq("Hotel")].iloc[0]
    ground = checklist.loc[checklist["Requirement"].eq("Ground transport")].iloc[0]
    event = checklist.loc[checklist["Requirement"].eq("Event commitment")].iloc[0]
    assert hotel["Status"] == "MISSING"
    assert str(hotel["Evidence"]) in {"", "nan"}
    assert ground["Status"] == "MISSING"
    assert str(ground["Evidence"]) in {"", "nan"}
    assert event["Status"] == "NOT REQUIRED"
    assert any(
        "Workbook fallback" in item.value or "ACT Sunday sync + local overrides" in item.value or "the Sunday territory source" in item.value
        for item in at.caption
    )
    # Monday queue exports and automatic appointment-lock notices are conditional
    # on the selected Monday/trip dates having matching fixture activities.
    ready_btn = next(item for item in at.button if item.label == "Load readiness week into Trip Builder")
    ready_btn.click().run()
    assert at.session_state["trip_handoff_active"] is True
    assert "trip_start_date" in at.session_state

    class_filter = next(item for item in at.multiselect if item.label == "Account classes")
    class_filter.set_value(["A", "B", "C", "NO SALES", "COMP", "WHOLESALE", "ACT O"]).run()
    assert not at.exception
    assert any(item.label == "Export ACT-only cleanup queue" for item in at.get("download_button"))
    next(item for item in at.date_input if item.key == "call_day_monday").set_value(date(2026, 9, 7)).run()
    assert not at.exception
    assert any("Labor Day" in item.value and "2026-09-08" in item.value for item in at.warning)
    assert any(metric.label == "New ledger (out of master)" and metric.value == "0" for metric in at.metric)
    assert any("New ledger (out of master): 0 accounts" in item.value for item in at.caption)
    markdown = "\n".join(str(item.value) for item in at.markdown)
    assert "new_accounts.csv" in markdown or "missing-new-accounts.csv" in markdown
    assert "transactions.csv" in markdown or "missing-transactions.csv" in markdown
    assert "current_report_state.json" in markdown or "missing-report-state.json" in markdown


def test_dashboard_cockpit_shows_new_ledger_overlay(tmp_path, monkeypatch):
    master, ledger, cache, schedule, notes, weekly, manifest, competitor_cache, wholesaler_targets = _write_sources(tmp_path)
    new_accounts, transactions, report_state = _write_overlay_fixture(tmp_path)
    monkeypatch.setenv("TCC_MASTER_PATH", str(master))
    monkeypatch.setenv("TCC_LEDGER_PATH", str(ledger))
    monkeypatch.setenv("TCC_GROUP_CACHE", str(cache))
    monkeypatch.setenv("TCC_TASK_CACHE", str(schedule))
    monkeypatch.setenv("TCC_NOTE_CACHE", str(notes))
    monkeypatch.setenv("TCC_WEEKLY_TERRITORY_PATH", str(weekly))
    monkeypatch.setenv("TCC_TERRITORY_CACHE", str(tmp_path / "missing-territory-cache.json"))
    monkeypatch.setenv("TCC_TRAVEL_CACHE", str(tmp_path / "missing-travel-cache.json"))
    monkeypatch.setenv("TCC_SALES_HISTORY_MANIFEST", str(manifest))
    monkeypatch.setenv("TCC_COMPETITOR_CACHE", str(competitor_cache))
    monkeypatch.setenv("TCC_WHOLESALER_TARGETS", str(wholesaler_targets))
    monkeypatch.setenv("TCC_NEW_ACCOUNTS_PATH", str(new_accounts))
    monkeypatch.setenv("TCC_TRANSACTIONS_PATH", str(transactions))
    monkeypatch.setenv("TCC_REPORT_STATE_PATH", str(report_state))

    app_path = Path(__file__).parents[1] / "app.py"
    at = AppTest.from_file(str(app_path), default_timeout=20).run()

    assert not at.exception
    assert any(metric.label == "New ledger (out of master)" and metric.value == "2" for metric in at.metric)
    assert any("New ledger (out of master): 2 accounts" in item.value and "$891.60 YTD" in item.value and "2026-09-08" in item.value for item in at.caption)
    assert any(metric.label == "2024 Full Year" and metric.value == "$9,000" for metric in at.metric)
    assert any(metric.label == "2026 YTD" and metric.value == "$12,000" for metric in at.metric)
    overlay_tables = [
        frame.value for frame in at.dataframe
        if "Call-only vs field-current" in getattr(frame, "value", pd.DataFrame()).columns
    ]
    assert overlay_tables, "Cockpit did not render the new-ledger overlay table"
    overlay = overlay_tables[0]
    assert set(overlay["Account"]) == {"VISTA VERDE SMOKE SHOP", "PINEBROOK CIGARS"}
    assert "VISTA VERDE SMOKE SHOP" in overlay["Account"].tolist()
    pinebrook = overlay.loc[overlay["Account"].eq("PINEBROOK CIGARS")].iloc[0]
    vistaverde = overlay.loc[overlay["Account"].eq("VISTA VERDE SMOKE SHOP")].iloc[0]
    assert pinebrook["Call-only vs field-current"] == "Call-only"
    assert vistaverde["Call-only vs field-current"] == "Field-current"
    markdown = "\n".join(str(item.value) for item in at.markdown)
    assert "new_accounts.csv" in markdown
    assert "transactions.csv" in markdown
    assert "current_report_state.json" in markdown


def test_arizona_statewide_uses_real_trip_territory_options(tmp_path, monkeypatch):
    master, ledger, cache, schedule, notes, weekly, manifest, competitor_cache, wholesaler_targets = _write_sources(tmp_path)
    (cache / "Phoenix.json").write_text(json.dumps({
        "zone": "Phoenix", "contacts": [{
            "id": "phoenix-opp", "company": "Phoenix opportunity", "idStatus": "Prospect",
            "businessAddress": {"city": "Phoenix", "state": "AZ"},
        }],
    }), encoding="utf-8")
    (cache / "Tucson.json").write_text(json.dumps({
        "zone": "Tucson", "contacts": [{
            "id": "tucson-opp", "company": "Tucson opportunity", "idStatus": "Prospect",
            "businessAddress": {"city": "Tucson", "state": "AZ"},
        }],
    }), encoding="utf-8")
    monkeypatch.setenv("TCC_MASTER_PATH", str(master))
    monkeypatch.setenv("TCC_LEDGER_PATH", str(ledger))
    monkeypatch.setenv("TCC_GROUP_CACHE", str(cache))
    monkeypatch.setenv("TCC_TASK_CACHE", str(schedule))
    monkeypatch.setenv("TCC_NOTE_CACHE", str(notes))
    monkeypatch.setenv("TCC_WEEKLY_TERRITORY_PATH", str(weekly))
    monkeypatch.setenv("TCC_TERRITORY_CACHE", str(tmp_path / "missing-territory-cache.json"))
    monkeypatch.setenv("TCC_TRAVEL_CACHE", str(tmp_path / "missing-travel-cache.json"))
    monkeypatch.setenv("TCC_SALES_HISTORY_MANIFEST", str(manifest))
    monkeypatch.setenv("TCC_COMPETITOR_CACHE", str(competitor_cache))
    monkeypatch.setenv("TCC_WHOLESALER_TARGETS", str(wholesaler_targets))
    monkeypatch.setenv("TCC_NEW_ACCOUNTS_PATH", str(tmp_path / "missing-new-accounts.csv"))
    monkeypatch.setenv("TCC_TRANSACTIONS_PATH", str(tmp_path / "missing-transactions.csv"))
    monkeypatch.setenv("TCC_REPORT_STATE_PATH", str(tmp_path / "missing-report-state.json"))

    app_path = Path(__file__).parents[1] / "app.py"
    at = AppTest.from_file(str(app_path), default_timeout=20).run()
    territory_filter = next(item for item in at.selectbox if item.label == "Territory")
    territory_filter.set_value("Arizona — Statewide").run()

    assert not at.exception
    trip_territory = next(item for item in at.selectbox if item.label == "Trip territory")
    assert "Arizona — Statewide" not in trip_territory.options
    assert trip_territory.value in trip_territory.options
    assert next(item for item in at.number_input if item.label == "Maximum stops/day").value == 4

    # Explicit settings persist across reruns and are scoped to the territory.
    next(item for item in at.number_input if item.label == "Maximum stops/day").set_value(3).run()
    assert next(item for item in at.number_input if item.label == "Maximum stops/day").value == 3
    next(item for item in at.selectbox if item.label == "Territory").set_value("Southern California").run()
    assert not at.exception
    assert next(item for item in at.number_input if item.label == "Maximum stops/day").value == 5
    next(item for item in at.number_input if item.label == "Maximum stops/day").set_value(6).run()
    next(item for item in at.selectbox if item.label == "Territory").set_value("Arizona — Statewide").run()
    assert not at.exception
    assert next(item for item in at.number_input if item.label == "Maximum stops/day").value == 3
    next(item for item in at.selectbox if item.label == "Territory").set_value("Southern California").run()
    assert next(item for item in at.number_input if item.label == "Maximum stops/day").value == 6
    next(item for item in at.selectbox if item.label == "Territory").set_value("Tucson").run()
    assert not at.exception
    assert next(item for item in at.number_input if item.label == "Maximum stops/day").value == 4


def _competitor_row(brand: str, name: str, address: str, city: str, state: str, latitude: float, longitude: float, source_id: str) -> dict:
    return {
        "brand": brand,
        "store_name": name,
        "address": address,
        "city": city,
        "state": state,
        "zip": "",
        "latitude": latitude,
        "longitude": longitude,
        "source_id": source_id,
        "source_url": f"https://{brand.split()[0].lower()}.test",
        "observed_at": "2026-09-11T20:35:00-07:00",
    }


def test_dashboard_territory_filter_shows_matching_comp_rows_and_hides_others(tmp_path, monkeypatch):
    master, ledger, cache, schedule, notes, weekly, manifest, competitor_cache, wholesaler_targets = _write_sources(tmp_path)
    (cache / "Northern California.json").write_text(json.dumps({
        "zone": "Northern California",
        "contacts": [{"id": "norcal-opp", "company": "NorCal opportunity", "idStatus": "Prospect", "businessAddress": {"city": "San Jose", "state": "CA"}}],
    }), encoding="utf-8")
    (cache / "Colorado.json").write_text(json.dumps({
        "zone": "Colorado",
        "contacts": [{"id": "co-opp", "company": "Colorado opportunity", "idStatus": "Prospect", "businessAddress": {"city": "Denver", "state": "CO"}}],
    }), encoding="utf-8")
    (cache / "Phoenix.json").write_text(json.dumps({
        "zone": "Phoenix",
        "contacts": [{"id": "phx-opp", "company": "Phoenix opportunity", "idStatus": "Prospect", "businessAddress": {"city": "Phoenix", "state": "AZ"}}],
    }), encoding="utf-8")
    competitor_cache.write_text(json.dumps({
        "metadata": {
            "observed_at": "2026-09-11T20:35:00-07:00",
            "scope": "AZ + CA + CO",
            "source_counts": {"Padron": 4, "Arturo Fuente": 3, "Rocky Patel": 2},
            "evidence_count": 8,
            "source_urls": ["https://padron.test", "https://fuente.test", "https://rocky.test"],
        },
        "evidence": [
            _competitor_row("Padron", "Arizona Prospect", "100 Main St", "Phoenix", "AZ", 33.45, -112.07, "p-az"),
            _competitor_row("Arturo Fuente", "Arizona Prospect Cigars", "100 N Main Street", "Phoenix", "AZ", 33.4501, -112.0701, "f-az"),
            _competitor_row("Padron", "San Diego Prospect", "200 Main St", "San Diego", "CA", 32.7157, -117.1611, "p-sd"),
            _competitor_row("Arturo Fuente", "San Diego Prospect Cigars", "200 N Main Street", "San Diego", "CA", 32.7158, -117.1612, "f-sd"),
            _competitor_row("Padron", "San Jose Prospect", "300 Santa Clara St", "San Jose", "CA", 37.3382, -121.8863, "p-sj"),
            _competitor_row("Rocky Patel", "San Jose Prospect Cigars", "300 N Santa Clara Street", "San Jose", "CA", 37.3383, -121.8864, "r-sj"),
            _competitor_row("Arturo Fuente", "Denver Prospect", "1600 Blake St", "Denver", "CO", 39.7392, -104.9903, "f-de"),
            _competitor_row("Rocky Patel", "Denver Prospect - CO", "1600 Blake Street", "Denver", "CO", 39.7393, -104.9904, "r-de"),
        ],
    }), encoding="utf-8")
    monkeypatch.setenv("TCC_MASTER_PATH", str(master))
    monkeypatch.setenv("TCC_LEDGER_PATH", str(ledger))
    monkeypatch.setenv("TCC_GROUP_CACHE", str(cache))
    monkeypatch.setenv("TCC_TASK_CACHE", str(schedule))
    monkeypatch.setenv("TCC_NOTE_CACHE", str(notes))
    monkeypatch.setenv("TCC_WEEKLY_TERRITORY_PATH", str(weekly))
    monkeypatch.setenv("TCC_TERRITORY_CACHE", str(tmp_path / "missing-territory-cache.json"))
    monkeypatch.setenv("TCC_TRAVEL_CACHE", str(tmp_path / "missing-travel-cache.json"))
    monkeypatch.setenv("TCC_SALES_HISTORY_MANIFEST", str(manifest))
    monkeypatch.setenv("TCC_COMPETITOR_CACHE", str(competitor_cache))
    monkeypatch.setenv("TCC_WHOLESALER_TARGETS", str(wholesaler_targets))
    monkeypatch.setenv("TCC_NEW_ACCOUNTS_PATH", str(tmp_path / "missing-new-accounts.csv"))
    monkeypatch.setenv("TCC_TRANSACTIONS_PATH", str(tmp_path / "missing-transactions.csv"))
    monkeypatch.setenv("TCC_REPORT_STATE_PATH", str(tmp_path / "missing-report-state.json"))

    app_path = Path(__file__).parents[1] / "app.py"
    at = AppTest.from_file(str(app_path), default_timeout=20).run()
    assert not at.exception

    def competitor_metric(app):
        return next(metric.value for metric in app.metric if metric.label == "Competitor-backed")

    def prospect_names(app):
        tables = [
            frame.value
            for frame in app.dataframe
            if "Prospect" in getattr(frame, "value", pd.DataFrame()).columns
        ]
        if not tables:
            return []
        return list(tables[0]["Prospect"])

    assert competitor_metric(at) == "4"
    assert set(prospect_names(at)) == {"Arizona Prospect", "San Diego Prospect", "San Jose Prospect", "Denver Prospect"}

    territory_filter = next(item for item in at.selectbox if item.label == "Territory")
    territory_filter.set_value("Southern California").run()
    assert not at.exception
    assert competitor_metric(at) == "1"
    assert prospect_names(at) == ["San Diego Prospect"]

    next(item for item in at.selectbox if item.label == "Territory").set_value("Northern California").run()
    assert not at.exception
    assert competitor_metric(at) == "1"
    assert prospect_names(at) == ["San Jose Prospect"]

    next(item for item in at.selectbox if item.label == "Territory").set_value("Colorado").run()
    assert not at.exception
    assert competitor_metric(at) == "1"
    assert prospect_names(at) == ["Denver Prospect"]

    next(item for item in at.selectbox if item.label == "Territory").set_value("Arizona — Statewide").run()
    assert not at.exception
    assert competitor_metric(at) == "1"
    assert prospect_names(at) == ["Arizona Prospect"]

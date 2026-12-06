from __future__ import annotations

import importlib.util
import json
from datetime import date
from pathlib import Path

import pandas as pd
from streamlit.testing.v1 import AppTest

from territory_command_center.arizona_call_board import (
    HOLD_BLOCK,
    PHOENIX_METRO_BLOCK,
    build_arizona_call_board,
)


def _account(
    *,
    account_key: str,
    account: str,
    territory: str,
    status_code: str,
    city: str = "",
    is_current: bool = True,
    is_supplemental: bool = False,
    route_eligible: bool = True,
    current_sales: float = 1000.0,
    match_status: str = "AUTO",
    state: str = "AZ",
    shipping_state: str = "AZ",
    display_name: str | None = None,
    recommended_action: str = "",
) -> dict:
    row = {
        "account_key": account_key,
        "account": account,
        "territory": territory,
        "route_zones": (territory,) if territory not in {"Ungrouped / Other", "Arizona"} else tuple(),
        "is_current": is_current,
        "is_supplemental": is_supplemental,
        "route_eligible": route_eligible,
        "status_code": status_code,
        "current_sales": current_sales,
        "city": city,
        "state": state,
        "shipping_state": shipping_state,
        "match_status": match_status,
        "recommended_action": recommended_action,
    }
    if display_name is not None:
        row["display_name"] = display_name
    return row


def _write_dashboard_sources(root: Path):
    path = Path(__file__).with_name("test_dashboard_smoke.py")
    spec = importlib.util.spec_from_file_location("tcc_az_board_dashboard_smoke", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module._write_sources(root)


def _write_territory_cache(path: Path, weeks: list[tuple[str, str, str]]) -> None:
    calendar = [
        {
            "week_of": week_of,
            "raw_title": "AZ" if primary == "Arizona" else primary,
            "primary_territory": primary,
            "overlay": "",
            "expenses": "",
            "rhythm_state": rhythm,
            "source_status": "ACT BOOKED",
            "source_task_id": f"week-{week_of}",
            "correction_reason": "",
            "excursion": "AZ_ONLY",
        }
        for week_of, primary, rhythm in weeks
    ]
    path.write_text(json.dumps({"refreshed_at": "2026-08-22T12:00:00-07:00", "calendar": calendar, "issues": []}), encoding="utf-8")


def _patch_dashboard_env(monkeypatch, tmp_path: Path, *, weeks: list[tuple[str, str, str]]) -> None:
    master, ledger, cache, schedule, notes, weekly, manifest, competitor_cache, wholesaler_targets = _write_dashboard_sources(tmp_path)
    territory_cache = tmp_path / "territory-cache.json"
    _write_territory_cache(territory_cache, weeks)
    monkeypatch.setenv("TCC_MASTER_PATH", str(master))
    monkeypatch.setenv("TCC_LEDGER_PATH", str(ledger))
    monkeypatch.setenv("TCC_GROUP_CACHE", str(cache))
    monkeypatch.setenv("TCC_TASK_CACHE", str(schedule))
    monkeypatch.setenv("TCC_NOTE_CACHE", str(notes))
    monkeypatch.setenv("TCC_WEEKLY_TERRITORY_PATH", str(weekly))
    monkeypatch.setenv("TCC_TERRITORY_CACHE", str(territory_cache))
    monkeypatch.setenv("TCC_TRAVEL_CACHE", str(tmp_path / "missing-travel-cache.json"))
    monkeypatch.setenv("TCC_SALES_HISTORY_MANIFEST", str(manifest))
    monkeypatch.setenv("TCC_COMPETITOR_CACHE", str(competitor_cache))
    monkeypatch.setenv("TCC_WHOLESALER_TARGETS", str(wholesaler_targets))
    monkeypatch.setenv("TCC_NEW_ACCOUNTS_PATH", str(tmp_path / "missing-new-accounts.csv"))
    monkeypatch.setenv("TCC_TRANSACTIONS_PATH", str(tmp_path / "missing-transactions.csv"))
    monkeypatch.setenv("TCC_REPORT_STATE_PATH", str(tmp_path / "missing-report-state.json"))


def test_phoenix_metro_includes_abc_and_kingsley_satellite_as_a():
    accounts = pd.DataFrame([
        _account(account_key="marco", account="Kingsley Central", territory="Phoenix", status_code="A", city="Phoenix", current_sales=12480.50, display_name="Marco"),
        _account(
            account_key="peoria",
            account="Kingsley Peoria",
            territory="Phoenix",
            status_code="C",
            city="Peoria",
            current_sales=0.0,
            match_status="USER_CONFIRMED_SATELLITE",
            recommended_action="",
        ),
        _account(account_key="juniper", account="Juniper Smoke", territory="Phoenix", status_code="B", city="Phoenix"),
        _account(account_key="inn", account="Cigar Nook", territory="Phoenix", status_code="C", city="Phoenix"),
    ])

    board, metadata = build_arizona_call_board(accounts)

    assert list(board["account_key"]) == ["marco", "peoria", "juniper", "inn"]
    assert board["board_number"].tolist() == [1, 2, 3, 4]
    assert set(board["board_block"]) == {PHOENIX_METRO_BLOCK}
    assert board.set_index("account_key").loc["peoria", "status_code"] == "A"
    assert metadata["phoenix_metro_current_count"] == 4
    assert metadata["hold_count"] == 0
    assert metadata["field_days"] == 4
    assert metadata["stops_per_day"] == 4
    assert metadata["week_slots"] == 16
    assert metadata["telegram_phoenix"].startswith(PHOENIX_METRO_BLOCK)
    assert "1. [A] Kingsley Central — Phoenix — Marco" in metadata["telegram_phoenix"]
    assert "telegram_block" not in board.columns


def test_tucson_silver_spur_and_prescott_are_hold_with_continuous_numbers():
    accounts = pd.DataFrame([
        _account(account_key="marco", account="Kingsley Central", territory="Phoenix", status_code="A", city="Phoenix", display_name="Marco"),
        _account(account_key="tuc", account="Tucson Account", territory="Tucson", status_code="B", city="Tucson"),
        _account(account_key="prescott", account="Prescott Cigars", territory="Phoenix", status_code="C", city="Prescott"),
        _account(
            account_key="lv-open",
            account="Silver Spur",
            territory="Las Vegas",
            status_code="C",
            city="Las Vegas",
            state="NV",
            shipping_state="NV",
            current_sales=2360.75,
        ),
    ])

    board, metadata = build_arizona_call_board(accounts)
    by_key = board.set_index("account_key")

    assert by_key.loc["marco", "board_block"] == PHOENIX_METRO_BLOCK
    assert by_key.loc["marco", "board_number"] == 1
    assert list(board.loc[board["board_block"].eq(HOLD_BLOCK), "account_key"]) == ["tuc", "prescott", "lv-open"]
    assert list(board.loc[board["board_block"].eq(HOLD_BLOCK), "board_number"]) == [2, 3, 4]
    assert metadata["phoenix_metro_current_count"] == 1
    assert metadata["hold_count"] == 3
    assert metadata["telegram_hold"].startswith(HOLD_BLOCK)
    assert "2. [B] Tucson Account — Tucson" in metadata["telegram_full"]
    assert "3. [C] Prescott Cigars — Prescott" in metadata["telegram_full"]
    assert "4. [C] Silver Spur — Las Vegas" in metadata["telegram_full"]


def test_call_only_ungrouped_wy_and_phoenix_o_are_absent_and_o_is_counted():
    accounts = pd.DataFrame([
        _account(account_key="marco", account="Kingsley Central", territory="Phoenix", status_code="A", city="Phoenix", display_name="Marco"),
        _account(account_key="oakhaven", account="Oakhaven", territory="Ungrouped / Other", status_code="A", is_supplemental=True, route_eligible=False, current_sales=30000.0, state="", shipping_state=""),
        _account(account_key="gulfside", account="Gulfside", territory="Ungrouped / Other", status_code="B", is_supplemental=True, route_eligible=False, current_sales=2540.30, state="", shipping_state=""),
        _account(account_key="wy", account="Prairie Leaf (WY)", territory="Ungrouped / Other", status_code="A", current_sales=6890.20, state="WY", shipping_state="WY"),
        _account(account_key="phx-o", account="Marlowe's Cigar Lounge", territory="Phoenix", status_code="O", city="Phoenix", is_current=False, route_eligible=False, current_sales=0.0),
    ])

    board, metadata = build_arizona_call_board(accounts)

    assert board["account_key"].tolist() == ["marco"]
    assert "oakhaven" not in set(board["account_key"])
    assert "gulfside" not in set(board["account_key"])
    assert "wy" not in set(board["account_key"])
    assert "phx-o" not in set(board["account_key"])
    assert metadata["held_o_count"] == 1
    assert metadata["phoenix_metro_current_count"] == 1
    assert metadata["hold_count"] == 0


def test_person_uses_display_name_then_monday_call_subject_else_blank():
    accounts = pd.DataFrame([
        _account(account_key="marco", account="Kingsley Central", territory="Phoenix", status_code="A", city="Phoenix", display_name="Marco"),
        _account(account_key="named", account="Named Shop", territory="Phoenix", status_code="B", city="Scottsdale"),
        _account(account_key="blank", account="Bob's Cigars", territory="Phoenix", status_code="C", city="Tempe"),
    ])
    schedule = pd.DataFrame([
        {"activity_id": "call-named", "activity_type": "Call", "account_key": "named", "local_date": "2026-08-24", "local_time": "09:00 AM", "subject": "[B] Maria", "is_cleared": False},
        {"activity_id": "call-marco", "activity_type": "Call", "account_key": "marco", "local_date": "2026-08-24", "local_time": "09:10 AM", "subject": "[A] Someone Else", "is_cleared": False},
        {"activity_id": "cleared-blank", "activity_type": "Call", "account_key": "blank", "local_date": "2026-08-24", "local_time": "09:20 AM", "subject": "Invented", "is_cleared": True},
    ])

    board, _metadata = build_arizona_call_board(accounts, schedule=schedule, monday=date(2026, 8, 24))
    people = board.set_index("account_key")["person"].to_dict()

    assert people["marco"] == "Marco"
    assert people["named"] == "Maria"
    assert people["blank"] == ""
    assert "Bob" not in people["blank"]
    assert people["marco"] != "Someone Else"


def test_line_format_is_exact_for_kingsley_marco():
    accounts = pd.DataFrame([
        _account(account_key="marco", account="Kingsley Central", territory="Phoenix", status_code="A", city="Phoenix", display_name="Marco"),
    ])

    board, metadata = build_arizona_call_board(accounts)

    assert board.loc[0, "line"] == "1. [A] Kingsley Central — Phoenix — Marco"
    assert metadata["telegram_full"].splitlines()[1] == "1. [A] Kingsley Central — Phoenix — Marco"


def test_dashboard_arizona_planning_monday_shows_numbered_board(tmp_path, monkeypatch):
    _patch_dashboard_env(
        monkeypatch,
        tmp_path,
        weeks=[
            ("2026-08-02", "Arizona", "BACK / HOME"),
            ("2026-08-09", "Northern California", "OUT"),
            ("2026-08-16", "Arizona", "BACK / HOME"),
            ("2026-08-23", "San Diego", "OUT"),
            ("2026-08-30", "Arizona", "BACK / HOME"),
            ("2026-09-06", "Colorado", "OUT"),
            ("2026-09-13", "Arizona", "BACK / HOME"),
        ],
    )
    app_path = Path(__file__).parents[1] / "app.py"
    at = AppTest.from_file(str(app_path), default_timeout=20).run()
    next(item for item in at.date_input if item.key == "call_day_monday").set_value(date(2026, 8, 24)).run()

    assert not at.exception
    assert any(item.value == "Arizona numbered call board" for item in at.subheader)
    assert any("4 days × 4 stops (10/12/2/4)" in item.value for item in at.caption)
    assert any(item.label == "Export Arizona numbered call board" for item in at.get("download_button"))
    assert any(item.label == "Export Arizona board Telegram text" for item in at.get("download_button"))


def test_dashboard_non_arizona_planning_monday_hides_numbered_board(tmp_path, monkeypatch):
    _patch_dashboard_env(
        monkeypatch,
        tmp_path,
        weeks=[
            ("2026-08-02", "Los Angeles", "OUT"),
            ("2026-08-09", "Arizona", "BACK / HOME"),
            ("2026-08-16", "Northern California", "OUT"),
            ("2026-08-23", "Arizona", "BACK / HOME"),
            ("2026-08-30", "San Diego", "OUT"),
            ("2026-09-06", "Arizona", "BACK / HOME"),
            ("2026-09-13", "Colorado", "OUT"),
        ],
    )
    app_path = Path(__file__).parents[1] / "app.py"
    at = AppTest.from_file(str(app_path), default_timeout=20).run()
    next(item for item in at.date_input if item.key == "call_day_monday").set_value(date(2026, 8, 24)).run()

    assert not at.exception
    assert not any(item.value == "Arizona numbered call board" for item in at.subheader)
    assert not any(item.label == "Export Arizona numbered call board" for item in at.get("download_button"))

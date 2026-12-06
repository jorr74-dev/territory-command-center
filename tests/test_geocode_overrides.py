from __future__ import annotations

import json

import pandas as pd
import pytest

from territory_command_center.geocode_overrides import apply_geocode_overrides, load_geocode_overrides


def test_geocode_overrides_fill_missing_coordinates_and_correct_display_address():
    accounts = pd.DataFrame(
        [
            {
                "account_key": "needs-geocode",
                "address": "4400 Sampelton Blvd",
                "city": "Burbank",
                "state": "CA",
                "zip": "",
                "act_address": "4400 Sampelton Blvd",
                "act_city": "Burbank",
                "act_state": "CA",
                "act_zip": "",
                "latitude": None,
                "longitude": None,
            }
        ]
    )
    overrides = {
        "needs-geocode": {
            "latitude": 34.1800000,
            "longitude": -118.3100000,
            "address": "4400 Sampleton Blvd",
            "act_address": "4400 Sampleton Blvd",
        }
    }

    actual = apply_geocode_overrides(accounts, overrides).iloc[0]

    assert actual["latitude"] == 34.1800000
    assert actual["longitude"] == -118.3100000
    assert actual["address"] == "4400 Sampleton Blvd"
    assert actual["act_address"] == "4400 Sampleton Blvd"


def test_geocode_overrides_attach_reviewed_act_contact_id():
    accounts = pd.DataFrame(
        [
            {
                "account_key": "supplemental:GULFSIDE DEPOT WHOLESALE LP",
                "latitude": None,
                "longitude": None,
                "state": "AZ",
            }
        ]
    )
    overrides = {
        "supplemental:GULFSIDE DEPOT WHOLESALE LP": {
            "latitude": 29.8000,
            "longitude": -95.4000,
            "state": "TX",
            "source_act_contact_id": "00000000-0000-4000-8000-000000000014",
        }
    }

    actual = apply_geocode_overrides(accounts, overrides).iloc[0]

    assert actual["latitude"] == 29.8000
    assert actual["state"] == "TX"
    assert actual["act_contact_id"] == "00000000-0000-4000-8000-000000000014"


def test_geocode_overrides_do_not_replace_existing_source_coordinates():
    accounts = pd.DataFrame(
        [
            {
                "account_key": "already-mapped",
                "address": "1 Main St",
                "city": "Phoenix",
                "state": "AZ",
                "zip": "85001",
                "latitude": 33.45,
                "longitude": -112.07,
            },
            {
                "account_key": "partial-source",
                "address": "2 Main St",
                "city": "Phoenix",
                "state": "AZ",
                "zip": "85002",
                "latitude": 33.46,
                "longitude": None,
            },
        ]
    )
    overrides = {
        "already-mapped": {"latitude": 1.0, "longitude": 2.0},
        "partial-source": {"latitude": 3.0, "longitude": -112.08},
    }

    actual = apply_geocode_overrides(accounts, overrides).set_index("account_key")

    assert actual.loc["already-mapped", "latitude"] == 33.45
    assert actual.loc["already-mapped", "longitude"] == -112.07
    assert actual.loc["partial-source", "latitude"] == 33.46
    assert actual.loc["partial-source", "longitude"] == -112.08


def test_explicit_reviewed_coordinate_replacement_can_correct_bad_source_pin():
    accounts = pd.DataFrame(
        [
            {
                "account_key": "bad-source-pin",
                "latitude": 40.5384,
                "longitude": -105.0547,
            }
        ]
    )
    overrides = {
        "bad-source-pin": {
            "latitude": 40.5666055,
            "longitude": -105.0786398,
            "replace_coordinates": True,
        }
    }

    actual = apply_geocode_overrides(accounts, overrides).iloc[0]

    assert actual["latitude"] == 40.5666055
    assert actual["longitude"] == -105.0786398


def test_load_geocode_overrides_reads_reviewed_mapping(tmp_path):
    path = tmp_path / "geocode_overrides.json"
    path.write_text(
        json.dumps(
            {
                "overrides": {
                    "account-1": {
                        "latitude": 33.1,
                        "longitude": -112.2,
                        "address": "1 Corrected Ave",
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    actual = load_geocode_overrides(path)

    assert actual["account-1"]["latitude"] == 33.1
    assert actual["account-1"]["address"] == "1 Corrected Ave"


def test_load_geocode_overrides_rejects_out_of_range_coordinates(tmp_path):
    path = tmp_path / "geocode_overrides.json"
    path.write_text(
        json.dumps({"overrides": {"bad": {"latitude": 91, "longitude": -112.2}}}),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="bad"):
        load_geocode_overrides(path)


@pytest.mark.parametrize(
    "coordinates",
    [
        {"latitude": True, "longitude": False},
        {"latitude": 33.1},
        {"latitude": "north", "longitude": -112.2},
        {"latitude": float("inf"), "longitude": -112.2},
    ],
)
def test_load_geocode_overrides_rejects_malformed_coordinates(tmp_path, coordinates):
    path = tmp_path / "geocode_overrides.json"
    path.write_text(
        json.dumps({"overrides": {"bad": coordinates}}),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="bad"):
        load_geocode_overrides(path)

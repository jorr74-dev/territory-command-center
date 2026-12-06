from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from territory_command_center.wholesaler_opportunities import (
    build_wholesaler_opportunities,
    load_wholesaler_targets,
    scope_wholesalers,
)


def _accounts(*rows: dict) -> pd.DataFrame:
    return pd.DataFrame(list(rows))


def _target(**overrides: object) -> dict:
    row = {
        "name": "Harbor & Vale",
        "city": "Camarillo",
        "state": "CA",
        "address": "5400 Harbor Court",
        "latitude": 34.2164,
        "longitude": -119.0376,
        "territories": ["L.A."],
        "buyers": ["Jordan"],
        "act_contact_id": "hv-act",
        "reason": "Named SoCal wholesale house",
        "source": "operator",
    }
    row.update(overrides)
    return row


def test_named_wholesaler_publishes_separate_zero_sales_class_and_skips_current():
    targets = [
        _target(),
        _target(
            name="Already Open Distro",
            city="Anaheim",
            act_contact_id="open-act",
            latitude=33.84,
            longitude=-117.91,
        ),
    ]
    accounts = _accounts(
        {
            "account_key": "hv-act",
            "account": "Harbor & Vale",
            "address": "5400 Harbor Court",
            "city": "Camarillo",
            "state": "CA",
            "territory": "L.A.",
            "latitude": 34.2164,
            "longitude": -119.0376,
            "is_current": False,
            "current_sales": 0.0,
            "status_code": "O",
        },
        {
            "account_key": "open-act",
            "account": "Already Open Distro",
            "address": "1 Open St",
            "city": "Anaheim",
            "state": "CA",
            "territory": "L.A.",
            "latitude": 33.84,
            "longitude": -117.91,
            "is_current": True,
            "current_sales": 88000.0,
            "status_code": "A",
        },
    )

    result = build_wholesaler_opportunities(targets, accounts)

    assert list(result["account"]) == ["Harbor & Vale"]
    row = result.iloc[0]
    assert row["status_code"] == "WHOLESALE"
    assert row["record_class"] == "WHOLESALE"
    assert row["current_sales"] == 0.0
    assert bool(row["is_current"]) is False
    assert row["act_o_match"] == "hv-act"
    assert row["account_key"] == "hv-act"
    assert "ACT O MATCH" in row["opportunity_reason"]
    assert row["buyers"] == ("Jordan",)
    assert "COMP" not in set(result["status_code"])


def test_unmatched_named_house_still_publishes_and_territory_scope_hides_socal_in_arizona():
    targets = [_target(act_contact_id="", buyers=["Xander"])]
    result = build_wholesaler_opportunities(targets, _accounts())

    assert len(result) == 1
    assert str(result.iloc[0]["account_key"]).startswith("wholesale:")
    assert result.iloc[0]["act_o_match"] == ""
    assert result.iloc[0]["buyers"] == ("Xander",)

    la = scope_wholesalers(result, "L.A.", "All Arizona regions")
    az = scope_wholesalers(result, "Arizona — Statewide", "All Arizona regions")
    phoenix = scope_wholesalers(result, "Phoenix", "All Arizona regions")
    assert list(la["account"]) == ["Harbor & Vale"]
    assert az.empty
    assert phoenix.empty
    assert list(scope_wholesalers(result, "All Territories", "All Arizona regions")["account"]) == ["Harbor & Vale"]


def test_explicit_act_target_id_survives_when_contact_is_outside_cached_groups():
    targets = [_target(act_contact_id="known-act-id")]
    result = build_wholesaler_opportunities(targets, _accounts())

    assert result.iloc[0]["account_key"] == "known-act-id"
    assert result.iloc[0]["act_o_match"] == "known-act-id"
    assert "ACT TARGET" in result.iloc[0]["opportunity_reason"]


def test_la_tagged_socal_house_is_visible_under_southern_california():
    targets = [_target(act_contact_id="", territories=["L.A."])]
    result = build_wholesaler_opportunities(targets, _accounts())

    assert result.iloc[0]["territories"] == ("L.A.",)
    assert list(scope_wholesalers(result, "Southern California")["account"]) == ["Harbor & Vale"]
    assert list(scope_wholesalers(result, "L.A.")["account"]) == ["Harbor & Vale"]
    assert list(scope_wholesalers(result, "San Diego")["account"]) == []
    assert list(scope_wholesalers(result, "Phoenix")["account"]) == []


def test_vegas_named_house_scopes_to_las_vegas_not_california():
    targets = [
        _target(
            name="Mirage Mesa Wholesale",
            city="Las Vegas",
            state="NV",
            address="6000 Sample St #4",
            latitude=36.1700,
            longitude=-115.1400,
            territories=["Las Vegas"],
            buyers=[],
            act_contact_id="",
        )
    ]
    result = build_wholesaler_opportunities(targets, _accounts())
    assert list(scope_wholesalers(result, "Las Vegas")["account"]) == ["Mirage Mesa Wholesale"]
    assert list(scope_wholesalers(result, "Southern California")["account"]) == []
    assert list(scope_wholesalers(result, "Northern California")["account"]) == []


def test_phoenix_named_house_scopes_to_phoenix_and_arizona_statewide():
    targets = [
        _target(
            name="Dune Wholesale West",
            city="Phoenix",
            state="AZ",
            address="3300 N. Sample Ave.",
            latitude=33.4500000,
            longitude=-112.0700000,
            territories=["Phoenix"],
            buyers=[],
            act_contact_id="",
        )
    ]
    result = build_wholesaler_opportunities(targets, _accounts())
    assert list(scope_wholesalers(result, "Phoenix")["account"]) == ["Dune Wholesale West"]
    assert list(scope_wholesalers(result, "Arizona — Statewide")["account"]) == ["Dune Wholesale West"]
    assert list(scope_wholesalers(result, "Southern California")["account"]) == []
    assert list(scope_wholesalers(result, "Tucson")["account"]) == []


def test_new_mexico_named_house_scopes_to_new_mexico_only():
    targets = [
        _target(
            name="High Desert Distributors",
            city="Albuquerque",
            state="NM",
            address="8700 Sample Park Dr",
            latitude=35.0800,
            longitude=-106.6500,
            territories=["New Mexico"],
            buyers=["Robin"],
            act_contact_id="",
        )
    ]
    result = build_wholesaler_opportunities(targets, _accounts())
    assert list(scope_wholesalers(result, "New Mexico")["account"]) == ["High Desert Distributors"]
    assert list(scope_wholesalers(result, "Phoenix")["account"]) == []
    assert list(scope_wholesalers(result, "Southern California")["account"]) == []


def test_colorado_named_house_scopes_to_colorado_only():
    targets = [
        _target(
            name="Front Range Wholesale Cigars",
            city="Englewood",
            state="CO",
            address="6300 S Sample Cir",
            latitude=39.6500000,
            longitude=-104.9900000,
            territories=["Colorado"],
            buyers=["Casey Holt"],
            act_contact_id="",
        )
    ]
    result = build_wholesaler_opportunities(targets, _accounts())
    assert list(scope_wholesalers(result, "Colorado")["account"]) == ["Front Range Wholesale Cigars"]
    assert list(scope_wholesalers(result, "Las Vegas")["account"]) == []
    assert list(scope_wholesalers(result, "Southern California")["account"]) == []


def test_production_target_facts_include_audited_corrections():
    config_path = Path(__file__).resolve().parents[1] / "config" / "wholesaler_targets.json"
    targets = {row["name"]: row for row in load_wholesaler_targets(config_path)}

    assert targets["Harbor & Vale"]["address"] == "5400 Harbour Court"
    assert targets["Marlin-Trent"]["act_contact_id"] == "00000000-0000-4000-8000-000000000019"
    assert targets["Marlin-Trent"]["address"] == "1600 Example Blvd"
    assert targets["Pacific Crest International (CA)"]["address"] == "1400 Sample Circle, Suite #104"
    assert targets["Pacific Crest International (CA)"]["buyers"] == ["Quinn Brooks"]
    assert targets["High Desert Distributors"]["address"] == "8700 Sample Park Dr NE, Suite F"
    assert targets["Front Range Wholesale Cigars"]["territories"] == ["Colorado"]
    assert {
        "The Leaf Hub",
        "LeafBros USA",
        "Keystone Tobacco Wholesale Division",
        "Brisa Cigars",
        "Global Leaf Group",
    }.issubset(targets)


def test_load_wholesaler_targets_validates_and_missing_file_is_empty(tmp_path: Path):
    missing = tmp_path / "absent.json"
    assert load_wholesaler_targets(missing) == []

    path = tmp_path / "wholesalers.json"
    path.write_text(
        '{"targets": [{"name": "H&V", "city": "Camarillo", "state": "CA", "address": "1 St", "latitude": 34.2, "longitude": -118.8, "territories": ["L.A."]}]}',
        encoding="utf-8",
    )
    loaded = load_wholesaler_targets(path)
    assert loaded[0]["name"] == "H&V"

    bad = tmp_path / "bad.json"
    bad.write_text('{"targets": [{"name": "No Coords"}]}', encoding="utf-8")
    with pytest.raises(ValueError, match="coordinates"):
        load_wholesaler_targets(bad)

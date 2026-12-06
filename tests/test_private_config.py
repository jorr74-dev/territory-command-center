"""Operator-private values come from config/env, never from source literals."""
from __future__ import annotations

import json

import pytest

from territory_command_center import rep_mode as rm
from territory_command_center.private_identities import SAMPLE_IDENTITIES, load_private_identities


@pytest.fixture(autouse=True)
def _reset_exclusions():
    rm.set_exclusions(None)
    yield
    rm.set_exclusions(None)


def test_rep_exclusions_are_config_driven_people_and_state_scoped_companies():
    rm.set_exclusions(rm.compile_exclusions({
        "people": ["Pat Sample"],
        "companies": [{"pattern": r"\bSAMPLE\s*DEPOT\b", "states": ["TX"]}],
    }))

    assert rm.is_excluded("PAT SAMPLE")                               # person as the account name
    assert rm.is_excluded("Any Shop", "TX", people="pat sample")      # person as the contact
    assert rm.is_excluded("Sample Depot #4", "tx")                    # company inside its state
    assert not rm.is_excluded("Sample Depot #4", "OK")                # same company elsewhere
    assert not rm.is_excluded("Ordinary Cigars", "TX", people="Buyer")


def test_rep_exclusions_default_to_none_and_reject_malformed_config(tmp_path, monkeypatch):
    monkeypatch.setenv("TCC_REP_EXCLUSIONS", str(tmp_path / "absent.json"))
    assert not rm.is_excluded("PAT SAMPLE", "TX", people="PAT SAMPLE")

    with pytest.raises(rm.RepModeError):
        rm.compile_exclusions({"people": "PAT SAMPLE"})
    with pytest.raises(rm.RepModeError):
        rm.compile_exclusions({"companies": [{"states": ["TX"]}]})
    with pytest.raises(rm.RepModeError):
        rm.compile_exclusions({"companies": [{"pattern": "("}]})


def test_rep_exclusions_load_from_the_exclusions_object_of_a_config_file(tmp_path):
    path = tmp_path / "reps.json"
    path.write_text(json.dumps({"exclusions": {"people": ["Jordan Example"]}}), encoding="utf-8")

    rm.set_exclusions(rm.load_exclusions(path))

    assert rm.is_excluded("Shop", people="jordan example")
    assert not rm.is_excluded("Shop", people="Someone Else")


def test_private_identities_overlay_replaces_only_named_keys(tmp_path):
    path = tmp_path / "private_identities.json"
    path.write_text(json.dumps({"_comment": "ignored", "vegas_open_account": "desert rose",
                                "call_only_accounts": ["ONLY ONE LP"]}), encoding="utf-8")

    loaded = load_private_identities(path)

    assert loaded["vegas_open_account"] == "desert rose"
    assert loaded["call_only_accounts"] == ["ONLY ONE LP"]
    assert loaded["colorado_chain_satellite_ids"] == SAMPLE_IDENTITIES["colorado_chain_satellite_ids"]
    assert load_private_identities(path) is not SAMPLE_IDENTITIES


def test_private_identities_fail_closed_on_unknown_keys_wrong_types_and_missing_file(tmp_path):
    unknown = tmp_path / "unknown.json"
    unknown.write_text(json.dumps({"not_a_key": 1}), encoding="utf-8")
    with pytest.raises(ValueError, match="Unknown private identity key"):
        load_private_identities(unknown)

    wrong = tmp_path / "wrong.json"
    wrong.write_text(json.dumps({"call_only_accounts": "NOT A LIST"}), encoding="utf-8")
    with pytest.raises(ValueError, match="must be a list"):
        load_private_identities(wrong)

    with pytest.raises(ValueError, match="does not exist"):
        load_private_identities(tmp_path / "absent.json")

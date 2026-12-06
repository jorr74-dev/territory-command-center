"""Regression: territory tiers come from the live ledger Current Tier."""
import json
import os
from pathlib import Path

import pandas as pd
import pytest

from territory_command_center.data_model import apply_live_ledger_tiers

# Fictional sample accounts and amounts.
LEDGER = pd.DataFrame([
    {"Account": "MESA ROJA CIGARS", "Running Total": 6900.00, "Current Tier": "B"},
    {"Account": "SAGUARO CIGAR BAR (AZ)", "Running Total": 5200.00, "Current Tier": "B"},
    {"Account": "PATIO CIGAR BAR", "Running Total": 2400.00, "Current Tier": "C"},
    {"Account": "CIGAR NOOK", "Running Total": 1900.00, "Current Tier": "C"},
    {"Account": "ZENITH CIGARS", "Running Total": 15900.00, "Current Tier": "A"},
    {"Account": "ZERO SHOP", "Running Total": 0.0, "Current Tier": "C"},
])


def _row(key, account, status, match="MATCHED", current=True):
    return {"account_key": key, "account": account, "company": account, "status_code": status,
            "is_current": current, "match_status": match}


def test_ledger_current_tier_overrides_stale_snapshot():
    accounts = pd.DataFrame([
        _row("roja", "MESA ROJA CIGARS", "A"),
        _row("saguaro", "SAGUARO CIGAR BAR (AZ)", "A"),
        _row("patio", "PATIO CIGAR BAR", "B"),
        _row("nook", "CIGAR NOOK", "B"),
        _row("zenith", "ZENITH CIGARS", "B"),
        _row("sat", "KINGSLEY'S FINE CIGARS", "A", match="USER_CONFIRMED_SATELLITE"),
        _row("opp", "CIGAR NOOK", "O", match="ACT_ONLY", current=False),
        _row("zero", "ZERO SHOP", "NO SALES"),
    ])
    tiers = apply_live_ledger_tiers(accounts, LEDGER).set_index("account_key")["status_code"].to_dict()
    assert tiers["roja"] == "B"
    assert tiers["saguaro"] == "B"
    assert tiers["patio"] == "C"
    assert tiers["nook"] == "C"
    assert tiers["zenith"] == "A"
    assert tiers["sat"] == "A"          # satellite-as-A rule preserved
    assert tiers["opp"] == "O"          # ACT-only opportunity stays O
    assert tiers["zero"] == "NO SALES"  # no-sales never promoted


def test_live_ledger_file_matches_known_cases():
    """Opt-in: compare a private live ledger with privately recorded known tiers.

    TCC_LIVE_LEDGER_PATH        -> the live ledger workbook (sheet "Accounts")
    TCC_LIVE_LEDGER_KNOWN_TIERS -> JSON object {account name: expected tier}
    Neither the ledger nor the account names are part of the repository.
    """
    ledger_path = os.getenv("TCC_LIVE_LEDGER_PATH", "").strip()
    known_path = os.getenv("TCC_LIVE_LEDGER_KNOWN_TIERS", "").strip()
    if not ledger_path or not known_path or not Path(ledger_path).exists() or not Path(known_path).exists():
        pytest.skip("live ledger not present")
    known = json.loads(Path(known_path).read_text(encoding="utf-8"))
    assert known, "known-tier file must list at least one account"
    live = pd.read_excel(ledger_path, sheet_name="Accounts").set_index("Account")["Current Tier"].to_dict()
    for name, tier in known.items():
        assert live[name] == tier

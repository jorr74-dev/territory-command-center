"""Operator-private identities, kept out of source.

The dashboard encodes a handful of account-specific business rules: which ACT
contacts are confirmed chain satellites, which out-of-master accounts are
call-only, which manual-net ledger sources were individually reviewed, and
which special accounts carry a locked reconciliation amount.

Those identities are private to a live deployment.  This module ships
FICTIONAL sample values (so the test-suite and a demo run are self-contained)
and lets a deployment replace any of them from a JSON file that is never
committed:

    TCC_PRIVATE_IDENTITIES=<path>      explicit file, or
    config/private_identities.json     default location (git-ignored)

The JSON object may define any subset of the keys in ``SAMPLE_IDENTITIES``;
keys that are absent keep their sample value.  Unknown keys and wrong types
fail closed.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = ROOT / "config" / "private_identities.json"

# Every name, amount, hash and identifier below is invented sample data.
SAMPLE_IDENTITIES: dict[str, Any] = {
    # ACT contact GUIDs of chain stores that order through a parent account.
    "colorado_chain_satellite_ids": [
        "00000000-0000-4000-8000-000000000002",  # Cigars on Elm #207
        "00000000-0000-4000-8000-000000000003",  # Prairie Leaf #310
        "00000000-0000-4000-8000-000000000004",  # Prairie Leaf #201
        "00000000-0000-4000-8000-000000000005",  # Prairie Leaf #205
        "00000000-0000-4000-8000-000000000006",  # Prairie Leaf #206
        "00000000-0000-4000-8000-000000000007",  # Sierra Manor #208
        "00000000-0000-4000-8000-000000000008",  # Prairie Leaf #204
    ],
    # Arizona satellites that inherit tier A and order through the parent store.
    "arizona_parent_order_satellite_ids": [
        "00000000-0000-4000-8000-000000000009",  # satellite 1 — 300 N Example Rd
        "00000000-0000-4000-8000-000000000010",  # satellite 2 — 200 W Sample Rd
        "00000000-0000-4000-8000-000000000011",  # satellite 3 — 400 E Demo Rd
    ],
    "parent_order_action": "SAME CADENCE — ORDERS THROUGH MARCO / CENTRAL",
    # Normalized names of out-of-master accounts covered by phone only.
    "call_only_accounts": [
        "GULFSIDE DEPOT WHOLESALE LP",
        "OAKHAVEN CIGAR AND CASK",  # superseded legacy alias
        "OAK HAVEN CIGAR & CASK",  # surviving identity
        "PINEBROOK CIGARS",
        "GRAYSTONE CIGAR CO.",
        "PALE EMBER CIGAR",
    ],
    "call_only_name_tokens": ["GULFSIDE", "OAKHAVEN", "OAK HAVEN", "PINEBROOK", "GRAYSTONE", "PALE EMBER"],
    # Name fragment of the single current open Las Vegas account.
    "vegas_open_account": "silver spur",
    # Locked 2026 amounts for the special-account reconciliation check.
    "special_account_expected": {
        "OAKHAVEN CIGAR AND CASK": 30000.0,
        "QUILL CIGAR BAR": 1380.90,
        "GULFSIDE DEPOT WHOLESALE LP": 2540.30,
    },
    "superseded_account": "OAKHAVEN CIGAR AND CASK",
    "surviving_account": "OAK HAVEN CIGAR & CASK",
    "surviving_account_state": "SC",
    # Individually reviewed manual-net ledger sources (exact-record contracts).
    "manual_net_contracts": [
        {
            "source_filename": "Manual 2026-10-15 HIGH-MESA CELLARS.txt",
            "account": "HIGH-MESA CELLARS",
            "record": {
                "identity_type": "manual_operator_source",
                "issuer": "operator: explicit confirmation (manual source, no business order id)",
                "act_contact_id": "00000000-0000-4000-8000-000000000012",
                "source_filename": "Manual 2026-10-15 HIGH-MESA CELLARS.txt",
                "source_sha256": "b6b0d3b2d7a1b3f5a0c9e4d8f7a6b5c4d3e2f1a0b9c8d7e6f5a4b3c2d1e0f9a8",
                "report_date": "2026-10-15",
                "operation_id": "oct15-sales-final-2026-10-15-sample0001",
                "net": "2450.00",
                "booking_scope": "daily",
            },
        },
        {
            "source_filename": "Manual 2026-10-16 COPPERLEAF CIGAR COMPANY.txt",
            "account": "COPPERLEAF CIGAR COMPANY",
            "record": {
                "identity_type": "manual_operator_source",
                "issuer": "operator: explicit confirmation (manual source, no business order id)",
                "canonical_account": "COPPERLEAF CIGAR COMPANY",
                "source_filename": "Manual 2026-10-16 COPPERLEAF CIGAR COMPANY.txt",
                "source_sha256": "c7c1e4c3e8b2c4a6b1d0f5e9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c4d3e2f1a0b9",
                "report_date": "2026-10-16",
                "operation_id": "oct16-continuation-sample0002",
                "net": "915.60",
                "booking_scope": "daily",
                "coverage": "PARTIAL_HISTORY",
            },
        },
    ],
}


def load_private_identities(path: str | Path | None = None) -> dict[str, Any]:
    """Return the sample identities overlaid with the operator's private file, if any."""
    identities = json.loads(json.dumps(SAMPLE_IDENTITIES))  # deep copy
    source = Path(path or os.getenv("TCC_PRIVATE_IDENTITIES") or DEFAULT_PATH)
    if not source.exists():
        if path or os.getenv("TCC_PRIVATE_IDENTITIES"):
            raise ValueError(f"Private identities file does not exist: {source}")
        return identities
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid private identities file {source}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"Private identities file {source} must contain a JSON object")
    for key, value in payload.items():
        if key.startswith("_"):
            continue  # comment keys
        if key not in SAMPLE_IDENTITIES:
            raise ValueError(f"Unknown private identity key {key!r} in {source}")
        if not isinstance(value, type(SAMPLE_IDENTITIES[key])):
            raise ValueError(f"Private identity {key!r} in {source} must be a {type(SAMPLE_IDENTITIES[key]).__name__}")
        identities[key] = value
    for contract in identities["manual_net_contracts"]:
        if not isinstance(contract, dict) or not all(
            isinstance(contract.get(field), expected)
            for field, expected in (("source_filename", str), ("account", str), ("record", dict))
        ):
            raise ValueError(f"Invalid manual_net_contracts entry in {source}")
    return identities


IDENTITIES = load_private_identities()

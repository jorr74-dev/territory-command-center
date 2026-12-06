from __future__ import annotations

import pandas as pd


SCORECARD_COLUMNS = [
    "territory",
    "universe_accounts",
    "current_accounts",
    "opportunities",
    "active_penetration_pct",
    "current_sales",
    "tier_a",
    "tier_b",
    "tier_c",
    "tier_no_sales",
    "route_ready",
]


def _scorecard(rows: pd.DataFrame, territory: str) -> dict:
    unique = rows.drop_duplicates("account_key")
    current = unique[unique["is_current"].astype(bool)]
    opportunities = unique[~unique["is_current"].astype(bool)]
    universe = len(unique)
    return {
        "territory": territory,
        "universe_accounts": universe,
        "current_accounts": len(current),
        "opportunities": len(opportunities),
        "active_penetration_pct": round((len(current) / universe * 100) if universe else 0.0, 1),
        "current_sales": round(float(current["current_sales"].fillna(0).sum()), 2),
        "tier_a": int((current["status_code"] == "A").sum()),
        "tier_b": int((current["status_code"] == "B").sum()),
        "tier_c": int((current["status_code"] == "C").sum()),
        "tier_no_sales": int((current["status_code"] == "NO SALES").sum()),
        "route_ready": int(current["route_eligible"].fillna(False).astype(bool).sum()),
    }


def build_territory_scorecards(accounts: pd.DataFrame) -> pd.DataFrame:
    """Return unique-account metrics by management territory plus all-book."""
    if accounts.empty:
        return pd.DataFrame(columns=SCORECARD_COLUMNS)
    if accounts["account_key"].duplicated().any():
        duplicates = accounts.loc[accounts["account_key"].duplicated(), "account_key"].tolist()
        raise ValueError(f"Canonical account table contains duplicates: {duplicates}")
    rows = [_scorecard(accounts, "All Territories")]
    for territory in sorted(accounts["territory"].fillna("Ungrouped / Other").unique()):
        rows.append(_scorecard(accounts[accounts["territory"] == territory], territory))
    return pd.DataFrame(rows, columns=SCORECARD_COLUMNS)

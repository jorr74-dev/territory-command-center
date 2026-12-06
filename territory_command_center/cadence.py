from __future__ import annotations

from typing import Any, MutableMapping

import pandas as pd


_REASON = {
    "A": "A account — protected",
    "B": "B account — regular coverage",
    "C": "C account — rotational coverage",
    "O": "Opportunity — open-slot prospecting",
}


def recommended_opportunity_slots(*, current_route_count: int, capacity: int) -> int:
    """Return the full mapped-opportunity allowance needed to fill route capacity."""
    if capacity < 0 or current_route_count < 0:
        raise ValueError("Route counts cannot be negative")
    return max(0, int(capacity) - int(current_route_count))


def sync_recommended_opportunity_slots(
    session: MutableMapping[str, Any],
    *,
    key: str,
    current_route_count: int,
    capacity: int,
) -> int:
    """Refresh an auto-default while preserving a user's explicit widget override."""
    recommended = recommended_opportunity_slots(
        current_route_count=current_route_count,
        capacity=capacity,
    )
    auto_key = f"{key}__auto_default"
    previous_auto = session.get(auto_key)
    existing = session.get(key)
    if existing is None or previous_auto is None or int(existing) == int(previous_auto):
        value = recommended
    else:
        value = int(existing)
    value = min(int(capacity), max(0, value))
    session[key] = value
    session[auto_key] = recommended
    return value


def _rank(rows: pd.DataFrame) -> pd.DataFrame:
    priority = {"A": 0, "B": 1, "C": 2, "O": 3}
    ranked = rows.copy()
    ranked["_priority"] = ranked["status_code"].map(priority).fillna(9)
    sort_columns = ["_priority"]
    ascending = [True]
    if "coverage_state" in ranked.columns:
        coverage_priority = {"NO VERIFIED VISIT": 0, "OVERDUE": 1, "DUE ≤30D": 2, "COVERED": 3}
        ranked["_coverage_priority"] = ranked["coverage_state"].map(coverage_priority).fillna(4)
        if "coverage_debt_days" in ranked.columns:
            ranked["_coverage_debt"] = pd.to_numeric(ranked["coverage_debt_days"], errors="coerce").fillna(0)
        else:
            ranked["_coverage_debt"] = 0.0
        sort_columns.extend(["_coverage_priority", "_coverage_debt"])
        ascending.extend([True, False])
    sort_columns.extend(["current_sales", "account"])
    ascending.extend([False, True])
    return ranked.sort_values(sort_columns, ascending=ascending, kind="stable").drop(
        columns=[column for column in ["_priority", "_coverage_priority", "_coverage_debt"] if column in ranked.columns]
    )


def select_trip_accounts(
    accounts: pd.DataFrame,
    *,
    max_stops: int,
    cycle_index: int = 0,
    required_keys: set[str] | None = None,
    opportunity_slots: int = 0,
) -> pd.DataFrame:
    """Select transparent A/B-protected, C-rotated trip candidates."""
    if max_stops < 1:
        raise ValueError("max_stops must be at least 1")
    required_keys = required_keys or set()
    unique = accounts.drop_duplicates("account_key").copy()
    unique["current_sales"] = pd.to_numeric(unique["current_sales"], errors="coerce").fillna(0.0)
    field = unique["is_current"].astype(bool) & unique["route_eligible"].astype(bool)

    required = _rank(unique[unique["account_key"].isin(required_keys)])
    required["selection_reason"] = "Required appointment/manual inclusion"
    selected_parts = [required]
    selected_keys = set(required["account_key"])
    remaining = max(0, max_stops - len(required))

    protected = _rank(
        unique[
            field
            & (unique["status_code"].isin(["A", "B"]) | unique.get("historical_protection", pd.Series(False, index=unique.index)).fillna(False).astype(bool))
            & ~unique["account_key"].isin(selected_keys)
        ]
    ).head(remaining)
    protected["selection_reason"] = [
        "Historical A/B — protect/recover"
        if bool(row.get("historical_protection")) and row["status_code"] not in {"A", "B"}
        else _REASON[row["status_code"]]
        for _, row in protected.iterrows()
    ]
    selected_parts.append(protected)
    selected_keys.update(protected["account_key"])
    remaining = max(0, max_stops - sum(len(part) for part in selected_parts))

    c_rows = _rank(
        unique[
            field
            & unique["status_code"].eq("C")
            & ~unique.get("historical_protection", pd.Series(False, index=unique.index)).fillna(False).astype(bool)
            & ~unique["account_key"].isin(selected_keys)
        ]
    )
    if len(c_rows) and remaining:
        if "coverage_state" in c_rows.columns:
            urgent = c_rows[~c_rows["coverage_state"].eq("COVERED")].head(remaining).copy()
            urgent["selection_reason"] = urgent["coverage_state"].map({
                "NO VERIFIED VISIT": "C account — no verified visit",
                "OVERDUE": "C account — overdue coverage",
                "DUE ≤30D": "C account — due within 30 days",
            }).fillna(_REASON["C"])
            if not urgent.empty:
                selected_parts.append(urgent)
                selected_keys.update(urgent["account_key"])
                remaining = max(0, max_stops - sum(len(part) for part in selected_parts))
            c_rows = c_rows[c_rows["coverage_state"].eq("COVERED")]
        if len(c_rows) and remaining:
            offset = int(cycle_index) % len(c_rows)
            c_rows = pd.concat([c_rows.iloc[offset:], c_rows.iloc[:offset]], ignore_index=True)
            c_rows = c_rows.head(remaining)
            c_rows["selection_reason"] = _REASON["C"]
            selected_parts.append(c_rows)
            selected_keys.update(c_rows["account_key"])
            remaining = max(0, max_stops - sum(len(part) for part in selected_parts))

    if opportunity_slots > 0 and remaining:
        count = min(remaining, int(opportunity_slots))
        opportunity_pool = unique[
            ~unique["is_current"].astype(bool)
            & ~unique["account_key"].isin(selected_keys)
        ].copy()
        if {"latitude", "longitude"}.issubset(opportunity_pool.columns):
            opportunity_pool["_mapped"] = (
                pd.to_numeric(opportunity_pool["latitude"], errors="coerce").notna()
                & pd.to_numeric(opportunity_pool["longitude"], errors="coerce").notna()
            )
            mapped = _rank(opportunity_pool[opportunity_pool["_mapped"]]).drop(columns="_mapped")
            unmapped = _rank(opportunity_pool[~opportunity_pool["_mapped"]]).drop(columns="_mapped")
            opportunities = pd.concat([mapped, unmapped], ignore_index=True).head(count)
        else:
            opportunities = _rank(opportunity_pool).head(count)
        opportunities["selection_reason"] = _REASON["O"]
        selected_parts.append(opportunities)

    result = pd.concat(selected_parts, ignore_index=True) if selected_parts else unique.head(0)
    return result.head(max_stops).reset_index(drop=True)

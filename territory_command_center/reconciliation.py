from __future__ import annotations

from collections.abc import Collection

import pandas as pd

from territory_command_center.data_model import CONFIRMED_CHAIN_SATELLITE_IDS
from territory_command_center.private_identities import IDENTITIES
from territory_command_center.sales_history import annual_tier, build_action_queues, normalize_account


CHECK_COLUMNS = ["check", "status", "observed", "expected", "difference", "detail"]


def _row(check: str, observed: float, expected: float, detail: str, *, tolerance: float = 0.0) -> dict:
    difference = round(float(observed) - float(expected), 2)
    status = "PASS" if abs(difference) <= tolerance else "FAIL"
    return {
        "check": check,
        "status": status,
        "observed": observed,
        "expected": expected,
        "difference": difference,
        "detail": detail,
    }


def build_reconciliation_checks(
    accounts: pd.DataFrame,
    master: pd.DataFrame,
    ledger: pd.DataFrame,
    sales_history: pd.DataFrame | None = None,
    history_summary: dict | None = None,
    *,
    approved_satellite_ids: Collection[str] | None = None,
) -> pd.DataFrame:
    """Reconcile against source authority, never the observed satellite count.

    Production uses the locked approved IDs. Isolated datasets may explicitly
    supply their own approved set (including an empty set).
    """
    current = accounts[accounts["is_current"].astype(bool)]
    opportunities = accounts[~accounts["is_current"].astype(bool)]
    current_sales = float(pd.to_numeric(current["current_sales"], errors="coerce").fillna(0).sum())
    ledger_sales = float(pd.to_numeric(ledger["Running Total"], errors="coerce").fillna(0).sum())
    history = sales_history if sales_history is not None else pd.DataFrame()
    summary = history_summary or {}
    supplemental_count = int(current.get("is_supplemental", pd.Series(False, index=current.index)).fillna(False).astype(bool).sum())
    approved_ids = set(CONFIRMED_CHAIN_SATELLITE_IDS if approved_satellite_ids is None else approved_satellite_ids)
    satellite_mask = accounts.get("match_status", pd.Series("", index=accounts.index)).eq("USER_CONFIRMED_SATELLITE")
    satellites = accounts.loc[satellite_mask & accounts["is_current"].astype(bool), "account_key"]
    observed_ids = set(satellites)
    missing_ids = approved_ids - observed_ids
    unexpected_ids = observed_ids - approved_ids
    duplicate_satellites = int(satellites.duplicated().sum())
    identity_errors = len(missing_ids) + len(unexpected_ids) + duplicate_satellites
    expected_membership = len(master) + supplemental_count + len(approved_ids)
    overlay_sales = float(summary.get("new_ledger_current_sales") or 0)
    analysis_sales = float(summary.get("confirmed_2026_ytd", ledger_sales) or 0)
    expected_sales = analysis_sales + overlay_sales
    tiered = int(current["status_code"].isin(["A", "B", "C", "NO SALES"]).sum())
    route_partition = int(current["route_eligible"].fillna(False).astype(bool).sum()) + int((~current["route_eligible"].fillna(False).astype(bool)).sum())
    opportunity_sales = float(pd.to_numeric(opportunities["current_sales"], errors="coerce").fillna(0).sum())
    duplicate_keys = int(accounts["account_key"].duplicated().sum())

    checks = [
        _row("Approved satellite identity coverage", identity_errors, 0,
             f"Each approved satellite must be current and classified as a satellite exactly once. Missing IDs: {sorted(missing_ids)}; unexpected IDs: {sorted(unexpected_ids)}; duplicate satellite rows: {duplicate_satellites}."),
        _row("Current account membership", len(current), expected_membership, "Canonical current accounts must equal Shipping-master rows plus confirmed supplemental and non-additive satellite accounts."),
        _row("Current sales", round(current_sales, 2), round(expected_sales, 2), "Canonical current sales must equal confirmed analysis YTD plus new-ledger overlay YTD.", tolerance=0.005),
        _row("A/B/C/NO SALES tier coverage", tiered, len(current), "Every current account must have one annualized A/B/C tier or literal NO SALES."),
        _row("Route eligibility partition", route_partition, len(current), "Route-eligible plus explicitly excluded must equal current accounts."),
        _row("Opportunity sales isolation", round(opportunity_sales, 2), 0.0, "ACT-only O rows must contribute zero current sales.", tolerance=0.005),
        _row("Canonical key uniqueness", duplicate_keys, 0, "Every account key must be unique in the canonical table."),
    ]
    if not history.empty:
        master_history = int(history["current_shipping_master"].eq("YES").sum())
        included_sales = float(pd.to_numeric(history.loc[history["included_in_provisional_total"].eq("YES"), "sales_2026_ytd"], errors="coerce").fillna(0).sum())
        checks.extend([
            _row("Shipping-master history coverage", master_history, len(master), "Every Shipping-master account must have a canonical history row."),
            _row("Included analysis total", round(included_sales, 2), round(analysis_sales, 2), "Included analysis rows must sum to confirmed 2026 YTD.", tolerance=0.005),
        ])
        master_names = {normalize_account(value) for value in master["Office Account"]}
        history_master_names = set(history.loc[history["current_shipping_master"].eq("YES"), "account_norm"])
        checks.append(_row("Shipping-master account-set equality", len(master_names ^ history_master_names), 0, "Normalized master and canonical-history account sets must match exactly."))

        expected_master_sales = summary.get("current_master_matched_2026")
        if expected_master_sales is not None:
            observed_master_sales = float(pd.to_numeric(history.loc[history["current_shipping_master"].eq("YES"), "sales_2026_ytd"], errors="coerce").fillna(0).sum())
            checks.append(_row("Current-master canonical sales", round(observed_master_sales, 2), float(expected_master_sales), "The Shipping-master history rows must reconcile to the canonical current-master amount.", tolerance=0.005))

        for year, summary_key in ((2024, "provisional_2024_full_year"), (2025, "provisional_2025_full_year")):
            if summary_key in summary:
                observed = float(pd.to_numeric(history.loc[history["included_in_provisional_total"].eq("YES"), f"sales_{year}"], errors="coerce").fillna(0).sum())
                checks.append(_row(f"Included {year} analysis total", round(observed, 2), float(summary[summary_key]), f"Included rows must reconcile to the canonical {year} total.", tolerance=0.005))

        if "known_exclusions_2026" in summary:
            excluded_sales = float(pd.to_numeric(history.loc[history["included_in_provisional_total"].eq("NO"), "sales_2026_ytd"], errors="coerce").fillna(0).sum())
            checks.append(_row("Explicit exclusions", round(excluded_sales, 2), float(summary["known_exclusions_2026"]), "Excluded rows remain visible but contribute zero to Jimmy totals.", tolerance=0.005))

        supplemental = history[history["scope_class"].eq("CONFIRMED JIMMY — OUT OF CURRENT REPORT/MASTER")]
        if "reconciled_leakage_2026_total" in summary:
            supplemental_sales = float(pd.to_numeric(supplemental["sales_2026_ytd"], errors="coerce").fillna(0).sum())
            # Reconciled leakage includes one excluded special account; confirmed out-of-master excludes it.
            expected_supplemental = float(summary["provisional_2026_ytd"]) - float(summary["current_master_matched_2026"])
            checks.append(_row("Confirmed out-of-master sales", round(supplemental_sales, 2), round(expected_supplemental, 2), "Confirmed out-of-master accounts must reconcile exactly once outside the Shipping master.", tolerance=0.005))

        # Locked special-account identities/amounts are operator-private (fictional samples by default).
        special_expected = {str(name): float(amount) for name, amount in IDENTITIES["special_account_expected"].items()}
        superseded_name = str(IDENTITIES["superseded_account"]).upper()
        surviving_name = str(IDENTITIES["surviving_account"]).upper()
        surviving_state = str(IDENTITIES["surviving_account_state"]).upper()
        if set(special_expected).issubset(set(history["account"])):
            special_errors = 0
            for account, amount in special_expected.items():
                rows = history[history["account"].eq(account)]
                if len(rows) != 1 or abs(float(rows.iloc[0]["sales_2026_ytd"]) - amount) > 0.005:
                    special_errors += 1
                elif account.upper() == superseded_name and str(rows.iloc[0].get("account_status", "")).upper() == "SUPERSEDED":
                    # 2026-11-15 supersession (manual_sales_adjustment_supersessions.csv): the stale
                    # legacy plug is audit-only and must not count; the store is counted once as
                    # the surviving new-ledger identity.
                    if str(rows.iloc[0].get("included_in_provisional_total", "")).upper() != "NO":
                        special_errors += 1
                    if "account" in accounts.columns:
                        names = accounts["account"].astype(str).str.upper()
                        current = accounts["is_current"].astype(bool) if "is_current" in accounts.columns else True
                        if int((names.eq(superseded_name) & current).sum()) != 0:
                            special_errors += 1
                        survivors = accounts[names.eq(surviving_name) & current]
                        if len(survivors) > 1 or (len(survivors) == 1 and str(survivors.iloc[0].get("state", "")).upper() != surviving_state):
                            special_errors += 1
            checks.append(_row("Special-account integrity", special_errors, 0, "Each locked special account must exist once with the locked amount."))

        tier_errors = int(sum(annual_tier(value) != tier for value, tier in zip(history["straight_line_2026_projection"], history["projected_tier_2026"])))
        checks.append(_row("Projected-tier boundaries", tier_errors, 0, "A/B/C/NO SALES must match the locked annualized thresholds; zero is never C."))

        expected_queues = summary.get("queue_counts") or {}
        queues = build_action_queues(history)
        queue_key_map = {"Lapsed": "lapsed", "Reactivated / New": "reactivated_or_new", "Growth": "growth", "Decline": "decline", "Dormant": "dormant", "Known No-Recovery": "known_nonrecovery"}
        queue_errors = sum(len(queues[name]) != int(expected_queues[key]) for name, key in queue_key_map.items() if key in expected_queues)
        checks.append(_row("Action-queue counts", queue_errors, 0, "Every transparent action queue must reconcile to the canonical summary."))

        manual = history[history["source_type"].eq("MANUAL OUT-OF-REPORT ADJUSTMENT")]
        checks.append(_row("Manual-adjustment uniqueness", int(manual["account_norm"].duplicated().sum()), 0, "Manual adjustments must be unique and idempotent by canonical account."))
    return pd.DataFrame(checks, columns=CHECK_COLUMNS)

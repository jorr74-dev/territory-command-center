from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd


REQUIRED_ANALYSIS_COLUMNS = {
    "account",
    "current_shipping_master",
    "scope_class",
    "sales_2024",
    "tier_2024",
    "sales_2025",
    "tier_2025",
    "sales_2026_ytd",
    "tier_2026_ytd",
    "straight_line_2026_projection",
    "trend",
    "recommended_action",
    "included_in_provisional_total",
}
SUPPLEMENTAL_SCOPE = "CONFIRMED JIMMY — OUT OF CURRENT REPORT/MASTER"
QUEUE_TRENDS = {
    "Lapsed": {"LAPSED — 2025 BUYER / ZERO 2026"},
    "Reactivated / New": {"REACTIVATED VS 2025", "NEW / UNTRACKED VS 2025", "2026 ACTIVE — PRIOR YEARS UNKNOWN"},
    "Growth": {"ALREADY ABOVE FULL-YEAR 2025", "PROJECTED STRONG GROWTH"},
    "Decline": {"PROJECTED BEHIND", "PROJECTED SEVERE DECLINE"},
    "Dormant": {"DORMANT — ZERO 2025 AND 2026", "ZERO ALL THREE YEARS"},
}


def normalize_account(value: Any) -> str:
    return " ".join(str(value or "").upper().split())


def annual_tier(value: Any) -> str:
    try:
        amount = float(value)
    except (TypeError, ValueError):
        amount = 0.0
    if amount >= 8000:
        return "A"
    if amount >= 3000:
        return "B"
    if amount > 0:
        return "C"
    return "NO SALES"


def load_sales_history(manifest_path: Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Load the canonical multi-year analysis described by CURRENT_ANALYSIS.json."""
    if not manifest_path.exists():
        raise RuntimeError(f"The canonical sales-history manifest is missing: {manifest_path}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(f"Invalid sales-history manifest {manifest_path}: {exc}") from exc
    if manifest.get("dashboard_integrated") is not True:
        raise RuntimeError("Canonical sales-history manifest must declare dashboard_integrated=true")
    analysis_path = manifest_path.parent / str(manifest.get("analysis_csv") or "")
    summary_path = manifest_path.parent / str(manifest.get("analysis_summary") or "")
    try:
        analysis = pd.read_csv(analysis_path)
    except Exception as exc:
        raise RuntimeError(f"Could not load sales-history analysis {analysis_path}: {exc}") from exc
    missing = REQUIRED_ANALYSIS_COLUMNS - set(analysis.columns)
    if missing:
        raise RuntimeError(f"Sales-history analysis missing columns: {sorted(missing)}")
    for column in ("current_shipping_master", "included_in_provisional_total"):
        invalid = sorted(set(analysis[column].dropna().astype(str)) - {"YES", "NO"})
        if invalid:
            raise RuntimeError(f"Sales-history {column} contains invalid values: {invalid}")
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(f"Could not load sales-history summary {summary_path}: {exc}") from exc
    manifest_as_of = str(manifest.get("as_of") or "")
    summary_as_of = str(summary.get("as_of") or "")
    if manifest_as_of and summary_as_of and manifest_as_of != summary_as_of:
        raise RuntimeError(f"Sales-history as-of mismatch: manifest {manifest_as_of}, summary {summary_as_of}")
    analysis = analysis.copy()
    analysis["account_norm"] = analysis["account"].map(normalize_account)
    if analysis["account_norm"].duplicated().any():
        duplicates = analysis.loc[analysis["account_norm"].duplicated(False), "account"].tolist()
        raise RuntimeError(f"Duplicate canonical sales-history accounts: {duplicates}")
    for column in (
        "sales_2024", "sales_2025", "sales_2026_ytd", "pct_of_2025_attained",
        "straight_line_2026_projection", "projected_vs_2025_pct",
    ):
        if column in analysis:
            analysis[column] = pd.to_numeric(analysis[column], errors="coerce")
    analysis["projected_tier_2026"] = analysis["straight_line_2026_projection"].map(annual_tier)
    summary = {
        **summary,
        "manifest": str(manifest_path),
        "analysis_path": str(analysis_path),
        "summary_path": str(summary_path),
        "confirmed_2026_ytd": float(manifest.get("confirmed_2026_ytd", summary.get("provisional_2026_ytd", 0)) or 0),
        "dashboard_integrated": bool(manifest.get("dashboard_integrated", False)),
    }
    return analysis, summary


def current_history_rows(analysis: pd.DataFrame) -> pd.DataFrame:
    if analysis.empty:
        return analysis.copy()
    return analysis[
        analysis["current_shipping_master"].eq("YES")
        | analysis["scope_class"].eq(SUPPLEMENTAL_SCOPE)
    ].copy()


def supplemental_current_rows(analysis: pd.DataFrame) -> pd.DataFrame:
    if analysis.empty:
        return analysis.copy()
    return analysis[analysis["scope_class"].eq(SUPPLEMENTAL_SCOPE)].copy()


def build_action_queues(analysis: pd.DataFrame) -> dict[str, pd.DataFrame]:
    if analysis.empty:
        return {name: analysis.copy() for name in QUEUE_TRENDS}
    included = analysis[analysis["included_in_provisional_total"].eq("YES")].copy()
    queues = {
        name: included[included["trend"].isin(trends)].copy()
        for name, trends in QUEUE_TRENDS.items()
    }
    queues["Known No-Recovery"] = included[
        included["recommended_action"].eq("NO RECOVERY — KNOWN CLOSED/SOLD/INACTIVE")
    ].copy()
    return queues


def history_path(row: pd.Series) -> str:
    unknown_prior = str(row.get("history_2024_2025") or "").upper().startswith("UNKNOWN")
    tier_2024 = "UNKNOWN" if unknown_prior else str(row.get("tier_2024") or "UNKNOWN")
    tier_2025 = "UNKNOWN" if unknown_prior else str(row.get("tier_2025") or "UNKNOWN")
    return " → ".join(
        [
            tier_2024,
            tier_2025,
            str(row.get("tier_2026_ytd") or "NO SALES"),
            str(row.get("projected_tier_2026") or "NO SALES"),
        ]
    )


def history_amount_display(row: pd.Series, column: str) -> str:
    """Format history money without turning unknown prior years into false zeroes."""
    unknown_prior = str(row.get("history_2024_2025") or "").upper().startswith("UNKNOWN")
    if unknown_prior and column in {"sales_2024", "sales_2025"}:
        return "UNKNOWN"
    value = pd.to_numeric(pd.Series([row.get(column)]), errors="coerce").iloc[0]
    amount = 0.0 if pd.isna(value) else float(value)
    return f"${amount:,.2f}"

from __future__ import annotations

import pandas as pd


ISSUE_COLUMNS = ["severity", "issue_code", "account_key", "account", "territory", "detail"]
LEDGER_QUARANTINE_CODE = "LEDGER_ROW_QUARANTINED"


def build_ledger_quarantine_issues(rejected: list[dict] | None) -> pd.DataFrame:
    """Data Quality rows for new-ledger transactions excluded by validation.

    Each quarantined row is money that is NOT in any dashboard total until the
    ledger/report-state evidence is repaired; it must stay visible, never silent.
    """
    issues = []
    for item in rejected or []:
        source = str(item.get("source_file") or "").strip() or "<no source_file>"
        issues.append({
            "severity": "High",
            "issue_code": LEDGER_QUARANTINE_CODE,
            "account_key": f"ledger:{source}",
            "account": str(item.get("account") or "").strip() or "<blank account>",
            "territory": "Ledger overlay",
            "detail": (
                f"{item.get('order_date') or '?'} · {source} · EXCLUDED FROM TOTALS · "
                f"{'whitelisted new-ledger account' if item.get('in_whitelist') else 'not a new-ledger whitelist account'} · "
                f"{item.get('reason')}"
            ),
        })
    return pd.DataFrame(issues, columns=ISSUE_COLUMNS)


def build_data_quality_issues(accounts: pd.DataFrame, ledger_rejected: list[dict] | None = None) -> pd.DataFrame:
    issues: list[dict] = list(build_ledger_quarantine_issues(ledger_rejected).to_dict("records"))
    for row in accounts.to_dict("records"):
        base = {
            "account_key": row.get("account_key"),
            "account": row.get("account"),
            "territory": row.get("territory"),
        }
        is_current = bool(row.get("is_current"))
        missing_coordinates = pd.isna(row.get("latitude")) or pd.isna(row.get("longitude"))
        if is_current and row.get("territory") == "Ungrouped / Other":
            if bool(row.get("is_supplemental")):
                ungrouped_detail = "Confirmed supplemental account is not linked to a configured ACT territory group."
            else:
                ungrouped_detail = "Current Shipping account is not in a configured ACT territory group."
            issues.append({
                "severity": "High",
                "issue_code": "CURRENT_UNGROUPED",
                **base,
                "detail": ungrouped_detail,
            })
        if is_current and bool(row.get("route_eligible")) and missing_coordinates:
            issues.append({
                "severity": "High",
                "issue_code": "ROUTE_COORDINATES_MISSING",
                **base,
                "detail": "Route-eligible current account has no usable coordinates.",
            })
        if is_current and str(row.get("match_status") or "").upper() in {"REVIEW", "UNMATCHED"}:
            issues.append({
                "severity": "High",
                "issue_code": "MATCH_REVIEW",
                **base,
                "detail": f"Shipping-to-ACT match status is {row.get('match_status')}.",
            })
        if not is_current and missing_coordinates:
            issues.append({
                "severity": "Medium",
                "issue_code": "OPPORTUNITY_COORDINATES_MISSING",
                **base,
                "detail": "ACT-only opportunity cannot be placed on the map until coordinates are available.",
            })
    result = pd.DataFrame(issues, columns=ISSUE_COLUMNS)
    if result.empty:
        return result
    severity_rank = {"High": 0, "Medium": 1, "Low": 2}
    result["_rank"] = result["severity"].map(severity_rank).fillna(9)
    return result.sort_values(["_rank", "territory", "account", "issue_code"]).drop(columns="_rank").reset_index(drop=True)

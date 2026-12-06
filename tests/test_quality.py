from __future__ import annotations

import pandas as pd

from territory_command_center.quality import build_data_quality_issues


def test_data_quality_surfaces_current_ungrouped_missing_coordinates_and_review_matches():
    accounts = pd.DataFrame(
        [
            {
                "account_key": "current",
                "account": "Current",
                "territory": "Ungrouped / Other",
                "is_current": True,
                "route_eligible": True,
                "latitude": None,
                "longitude": None,
                "match_status": "REVIEW",
                "status_code": "B",
            },
            {
                "account_key": "opportunity",
                "account": "Opportunity",
                "territory": "Phoenix",
                "is_current": False,
                "route_eligible": False,
                "latitude": None,
                "longitude": None,
                "match_status": "ACT_ONLY",
                "status_code": "O",
            },
        ]
    )

    actual = build_data_quality_issues(accounts)

    current_codes = set(actual.loc[actual["account_key"] == "current", "issue_code"])
    assert current_codes == {"CURRENT_UNGROUPED", "ROUTE_COORDINATES_MISSING", "MATCH_REVIEW"}
    opportunity_codes = set(actual.loc[actual["account_key"] == "opportunity", "issue_code"])
    assert opportunity_codes == {"OPPORTUNITY_COORDINATES_MISSING"}
    assert set(actual["severity"]) == {"High", "Medium"}


def test_supplemental_ungrouped_issue_does_not_claim_shipping_membership():
    accounts = pd.DataFrame([{
        "account_key": "supplemental", "account": "Supplemental", "territory": "Ungrouped / Other",
        "is_current": True, "is_supplemental": True, "route_eligible": False,
        "latitude": None, "longitude": None, "match_status": "SUPPLEMENTAL_CONFIRMED", "status_code": "A",
    }])

    actual = build_data_quality_issues(accounts)

    detail = actual.loc[actual["issue_code"].eq("CURRENT_UNGROUPED"), "detail"].iloc[0]
    assert "Shipping account" not in detail
    assert "supplemental" in detail.lower()

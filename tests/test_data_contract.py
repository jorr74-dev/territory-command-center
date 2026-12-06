from __future__ import annotations

import pandas as pd

from territory_command_center.data_model import build_canonical_accounts


def test_canonical_accounts_deduplicate_flex_membership_and_preserve_sales_once():
    master = pd.DataFrame(
        [
            {
                "Office Account": "RIO'S CIGAR LOUNGE",
                "ACT Contact ID": "bo",
                "Recommended Tier": "A",
                "YTD Sales": 19000.0,
                "Route Eligible": "YES",
                "Account Role": "Field Account",
                "ACT Company": "Rio's Cigar Lounge",
                "Office Address": "Shipping Main St",
                "Office City": "Downey",
                "Office State": "CA",
                "Office ZIP": "90706",
                "ACT Address": "1 Main St",
                "ACT City": "Downey",
                "ACT State": "CA",
                "ACT ZIP": "90706",
                "Latitude": 33.88,
                "Longitude": -118.12,
                "Match Status": "AUTO",
            },
            {
                "Office Account": "CURRENT SD",
                "ACT Contact ID": "sd-current",
                "Recommended Tier": "B",
                "YTD Sales": 5000.0,
                "Route Eligible": "YES",
                "Account Role": "Field Account",
                "ACT Company": "Current SD",
                "ACT Address": "2 Main St",
                "ACT City": "San Diego",
                "ACT State": "CA",
                "ACT ZIP": "92101",
                "Latitude": 32.72,
                "Longitude": -117.16,
                "Match Status": "AUTO",
            },
        ]
    )
    ledger = pd.DataFrame(
        [
            {"Account": "RIO'S CIGAR LOUNGE", "Running Total": 20000.0, "Current Tier": "A"},
            {"Account": "CURRENT SD", "Running Total": 5500.0, "Current Tier": "B"},
        ]
    )
    groups = {
        "L.A.": [
            {"id": "bo", "company": "Rio's Cigar Lounge", "idStatus": "Customer", "businessAddress": {"city": "Downey", "state": "CA"}},
            {"id": "la-prospect", "company": "LA Prospect", "idStatus": "Prospect", "businessAddress": {"city": "Los Angeles", "state": "CA", "latitude": 34.05, "longitude": -118.24}},
        ],
        "San Diego": [
            {"id": "bo", "company": "Rio's Cigar Lounge", "idStatus": "Customer", "businessAddress": {"city": "Downey", "state": "CA"}},
            {"id": "sd-current", "company": "Current SD", "idStatus": "Customer", "businessAddress": {"city": "San Diego", "state": "CA"}},
        ],
    }

    actual = build_canonical_accounts(master, ledger, groups)

    assert set(actual["account_key"]) == {"bo", "sd-current", "la-prospect"}
    assert len(actual) == 3
    bo = actual.loc[actual["account_key"] == "bo"].iloc[0]
    assert bo["territory"] == "Southern California"
    assert bo["route_zones"] == ("L.A.", "San Diego")
    assert bo["is_flex"] == True
    assert bo["shipping_address"] == "Shipping Main St"
    assert bo["act_address"] == "1 Main St"
    assert bo["status_code"] == "A"
    assert bo["current_sales"] == 20000.0
    assert actual.loc[actual["is_current"], "current_sales"].sum() == 25500.0
    prospect = actual.loc[actual["account_key"] == "la-prospect"].iloc[0]
    assert prospect["status_code"] == "O"
    assert prospect["is_current"] == False
    assert prospect["current_sales"] == 0.0


def test_confirmed_chain_satellite_inherits_parent_tier_and_order_day_without_sales_duplication():
    master = pd.DataFrame(
        [
            {
                "Office Account": "PRAIRIE LEAF PARENT",
                "ACT Contact ID": "parent",
                "Recommended Tier": "A",
                "YTD Sales": 11250.40,
                "Route Eligible": "NO",
                "Account Role": "Corporate Headquarters",
                "ACT Company": "Prairie Leaf Parent",
                "Office State": "CO",
                "Match Status": "AUTO",
            }
        ]
    )
    ledger = pd.DataFrame(
        [{"Account": "PRAIRIE LEAF PARENT", "Running Total": 11250.40, "Current Tier": "A"}]
    )
    groups = {
        "Colorado": [
            {"id": "parent", "company": "Prairie Leaf Parent", "businessAddress": {"state": "CO"}},
            {
                "id": "00000000-0000-4000-8000-000000000004",
                "company": "Prairie Leaf 201",
                "idStatus": "A SATELLITE | ORDERS WEDNESDAY",
                "businessAddress": {"city": "Thornton", "state": "CO"},
            },
        ]
    }

    actual = build_canonical_accounts(master, ledger, groups)

    satellite = actual.loc[actual["account_key"] == "00000000-0000-4000-8000-000000000004"].iloc[0]
    assert satellite["status_code"] == "A"
    assert satellite["lifecycle"] == "Current — chain satellite"
    assert satellite["is_current"] == True
    assert satellite["route_eligible"] == True
    assert satellite["account_role"] == "Chain satellite — parent sales non-additive"
    assert satellite["recommended_action"] == "CALL WEDNESDAY — ORDER DAY"
    assert satellite["current_sales"] == 0.0
    assert actual["current_sales"].sum() == 11250.40


def test_satellite_status_does_not_promote_contacts_outside_locked_colorado_accounts():
    master = pd.DataFrame(columns=["Office Account", "ACT Contact ID"])
    ledger = pd.DataFrame(columns=["Account", "Running Total", "Current Tier"])
    groups = {
        "Phoenix": [
            {
                "id": "unapproved-satellite",
                "company": "Unapproved Satellite",
                "idStatus": "B SATELLITE | ORDERS MONDAY",
                "businessAddress": {"city": "Phoenix", "state": "AZ"},
            }
        ]
    }

    actual = build_canonical_accounts(master, ledger, groups).iloc[0]

    assert actual["status_code"] == "O"
    assert actual["is_current"] == False
    assert actual["match_status"] == "ACT_ONLY"


def test_confirmed_arizona_kingsley_satellites_are_field_stops_without_sales_duplication():
    master = pd.DataFrame(
        [
            {
                "Office Account": "KINGSLEY'S FINE  CIGAR",
                "ACT Contact ID": "00000000-0000-4000-8000-000000000013",
                "Recommended Tier": "A",
                "YTD Sales": 12480.50,
                "Route Eligible": "YES",
                "Account Role": "Field Account",
                "ACT Company": "Kingsley's Cigar",
                "Office State": "AZ",
                "Match Status": "AUTO",
            }
        ]
    )
    ledger = pd.DataFrame(
        [{"Account": "KINGSLEY'S FINE  CIGAR", "Running Total": 12480.50, "Current Tier": "A"}]
    )
    groups = {
        "Phoenix": [
            {
                "id": "00000000-0000-4000-8000-000000000013",
                "company": "Kingsley's Cigar",
                "idStatus": "Customer Sample Line A",
                "businessAddress": {"line1": "100 N Sample st.", "city": "Phoenix", "state": "AZ"},
            },
            {
                "id": "00000000-0000-4000-8000-000000000010",
                "company": "Kingsley's Peoria",
                "idStatus": "Customer Sample Line B",
                "businessAddress": {"line1": "200 Sample rd", "city": "Peoria", "state": "AZ"},
            },
            {
                "id": "00000000-0000-4000-8000-000000000009",
                "company": "Kingsley's Fine Cigars & Bar",
                "businessAddress": {"line1": "300 N Example Rd #12", "city": "Gilbert", "state": "AZ"},
            },
            {
                "id": "00000000-0000-4000-8000-000000000011",
                "company": "Kingsleys",
                "fullName": "Dana",
                "businessAddress": {"line1": "400 e demo rd", "city": "Phoenix", "state": "AZ"},
            },
        ]
    }

    actual = build_canonical_accounts(master, ledger, groups)
    satellites = actual[actual["match_status"].eq("USER_CONFIRMED_SATELLITE")]

    assert set(satellites["account_key"]) == {
        "00000000-0000-4000-8000-000000000010",
        "00000000-0000-4000-8000-000000000009",
        "00000000-0000-4000-8000-000000000011",
    }
    assert satellites["is_current"].all()
    assert satellites["route_eligible"].all()
    assert satellites["current_sales"].eq(0).all()
    assert set(satellites["recommended_action"]) == {"SAME CADENCE — ORDERS THROUGH MARCO / CENTRAL"}
    parent = actual.loc[actual["account_key"].eq("00000000-0000-4000-8000-000000000013")].iloc[0]
    assert parent["is_current"] == True
    assert parent["current_sales"] == 12480.50
    assert actual["current_sales"].sum() == 12480.50


def test_excluded_history_identities_do_not_become_act_opportunities():
    master = pd.DataFrame(columns=["Office Account", "ACT Contact ID"])
    ledger = pd.DataFrame(columns=["Account", "Running Total", "Current Tier"])
    history = pd.DataFrame(
        [
            {
                "account": "HARLAN PIERCE CIGARS (CO)",
                "included_in_provisional_total": "NO",
                "account_norm": "HARLAN PIERCE CIGARS (CO)",
                "scope_class": "EXCLUDED — USER CONFIRMED",
            }
        ]
    )
    groups = {
        "Colorado": [
            {"id": "harlan", "company": "Harlan Pierce Cigars", "businessAddress": {"state": "CO"}},
            {"id": "keep", "company": "Cigars Collective", "businessAddress": {"state": "CO"}},
        ]
    }

    actual = build_canonical_accounts(master, ledger, groups, history)

    assert set(actual["account_key"]) == {"keep"}
    assert actual.iloc[0]["status_code"] == "O"


def test_postal_codes_do_not_keep_excel_float_suffix():
    master = pd.DataFrame(
        [
            {
                "Office Account": "BAYMONT",
                "ACT Contact ID": "baymont",
                "Recommended Tier": "A",
                "YTD Sales": 1000.0,
                "Route Eligible": "YES",
                "Account Role": "Field Account",
                "ACT Company": "Baymont",
                "Office Address": "12 Sample Ave",
                "Office City": "Salinas",
                "Office State": "CA",
                "Office ZIP": 93901.0,
                "ACT Address": "12 Sample Ave",
                "ACT City": "Salinas",
                "ACT State": "CA",
                "ACT ZIP": 93901.0,
                "Latitude": 36.6,
                "Longitude": -121.89,
                "Match Status": "AUTO",
            }
        ]
    )
    ledger = pd.DataFrame([{"Account": "BAYMONT", "Running Total": 1000.0, "Current Tier": "A"}])
    groups = {
        "Northern California": [
            {
                "id": "baymont",
                "company": "Baymont",
                "idStatus": "Customer",
                "businessAddress": {"postalCode": 93901.0, "city": "Salinas", "state": "CA"},
            }
        ]
    }

    actual = build_canonical_accounts(master, ledger, groups).iloc[0]

    assert actual["shipping_zip"] == "93901"
    assert actual["act_zip"] == "93901"
    assert actual["zip"] == "93901"

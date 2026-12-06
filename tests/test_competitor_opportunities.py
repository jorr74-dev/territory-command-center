from __future__ import annotations

from pathlib import Path

import pandas as pd

from territory_command_center.competitor_opportunities import (
    build_competitor_opportunities,
    classify_competitor_territory,
    load_competitor_exclusions,
    scope_competitors,
)


def _evidence(
    brand: str,
    name: str,
    address: str,
    city: str,
    latitude: float,
    longitude: float,
    source_id: str,
    state: str = "AZ",
) -> dict[str, object]:
    return {
        "brand": brand,
        "store_name": name,
        "address": address,
        "city": city,
        "state": state,
        "zip": "",
        "latitude": latitude,
        "longitude": longitude,
        "source_id": source_id,
        "source_url": f"https://example.test/{brand.lower().replace(' ', '-')}",
        "observed_at": "2026-08-29T14:30:00-07:00",
    }


def test_cross_brand_store_becomes_comp_while_current_account_is_excluded_and_act_o_is_annotated():
    evidence = pd.DataFrame(
        [
            _evidence("Arturo Fuente", "Strong Prospect", "100 Main St", "Phoenix", 33.4500, -112.0700, "af-1"),
            _evidence("Padron", "Strong Prospect Cigars", "100 N Main Street", "Phoenix", 33.4501, -112.0701, "pa-1"),
            _evidence("Arturo Fuente", "Existing Customer", "200 Main St", "Mesa", 33.4100, -111.8300, "af-2"),
            _evidence("Rocky Patel", "Existing Customer AZ", "200 N Main Street", "Mesa", 33.4101, -111.8301, "rp-2"),
            _evidence("Padron", "Old ACT Prospect", "300 Main St", "Tucson", 32.2200, -110.9700, "pa-3"),
            _evidence("Rocky Patel", "Old ACT Prospect", "300 N Main Street", "Tucson", 32.2201, -110.9701, "rp-3"),
        ]
    )
    accounts = pd.DataFrame(
        [
            {
                "account_key": "current",
                "account": "Existing Customer",
                "address": "200 North Main Street",
                "city": "Mesa",
                "state": "AZ",
                "latitude": 33.4100,
                "longitude": -111.8300,
                "is_current": True,
                "current_sales": 5000.0,
                "status_code": "B",
            },
            {
                "account_key": "act-o",
                "account": "Old ACT Prospect",
                "address": "300 Main St",
                "city": "Tucson",
                "state": "AZ",
                "latitude": 32.2200,
                "longitude": -110.9700,
                "is_current": False,
                "current_sales": 0.0,
                "status_code": "O",
            },
        ]
    )

    result = build_competitor_opportunities(evidence, accounts, minimum_competitors=2)

    assert set(result["account"]) == {"Strong Prospect", "Old ACT Prospect"}
    strong = result.set_index("account").loc["Strong Prospect"]
    assert strong["record_class"] == "COMP"
    assert strong["confidence"] == "QUALIFIED"
    assert strong["competitor_count"] == 2
    assert strong["competitor_brands"] == ("Arturo Fuente", "Padron")
    assert strong["territory"] == "Arizona"
    assert strong["arizona_region"] == "Phoenix Metro"
    assert strong["current_sales"] == 0.0
    assert strong["is_current"] == False
    assert "2 competing brands" in strong["opportunity_reason"]

    act_match = result.set_index("account").loc["Old ACT Prospect"]
    assert act_match["record_class"] == "COMP"
    assert act_match["act_o_match"] == "act-o"
    assert act_match["arizona_region"] == "Tucson"
    assert "ACT O MATCH" in act_match["opportunity_reason"]


def test_single_source_and_same_name_different_address_do_not_publish_as_comp():
    evidence = pd.DataFrame(
        [
            _evidence("Padron", "One Brand Only", "10 Main St", "Phoenix", 33.45, -112.07, "pa-1"),
            _evidence("Padron", "Delgado's Cigar Parlor", "4800 E Sample Rd", "Tucson", 32.2621, -110.8804, "pa-2"),
            _evidence("Rocky Patel", "Delgado's Cigar Parlor - AZ", "4800 East Sample Road", "Tucson", 32.2622, -110.8805, "rp-2"),
        ]
    )
    accounts = pd.DataFrame(
        [
            {
                "account_key": "current-delgados",
                "account": "DELGADO'S CIGAR PARLOR",
                "address": "7800 N Example Rd",
                "city": "Tucson",
                "state": "AZ",
                "latitude": 32.3593,
                "longitude": -110.9638,
                "is_current": True,
                "current_sales": 9000.0,
                "status_code": "A",
            }
        ]
    )

    result = build_competitor_opportunities(evidence, accounts, minimum_competitors=2)

    assert result.empty


def test_shipping_fields_can_exclude_a_current_account_when_act_fields_are_blank():
    evidence = pd.DataFrame(
        [
            _evidence("Arturo Fuente", "Shipping Current", "500 Main St", "Phoenix", 33.50, -112.05, "af-5"),
            _evidence("Padron", "Shipping Current Cigars", "500 N Main Street", "Phoenix", 33.5001, -112.0501, "pa-5"),
        ]
    )
    accounts = pd.DataFrame(
        [
            {
                "account_key": "shipping-current",
                "account": "Shipping Current",
                "address": "900 Sunset Blvd",
                "city": "Los Angeles",
                "state": "CA",
                "shipping_address": "500 Main St",
                "shipping_city": "Phoenix",
                "shipping_state": "AZ",
                "latitude": None,
                "longitude": None,
                "is_current": True,
                "current_sales": 4000.0,
                "status_code": "B",
            }
        ]
    )

    result = build_competitor_opportunities(evidence, accounts)

    assert result.empty


def test_store_clustering_is_transitive_instead_of_depending_on_first_row():
    evidence = pd.DataFrame(
        [
            _evidence("Arturo Fuente", "Transitive Shop", "700 Main St", "Phoenix", 33.4500, -112.0700, "af-7"),
            _evidence("Padron", "Transitive Shop Cigars", "700 N Main Street", "Phoenix", 33.4530, -112.0700, "pa-7"),
            _evidence("Rocky Patel", "Transitive Shop - AZ", "700 Main St", "Phoenix", 33.4560, -112.0700, "rp-7"),
        ]
    )
    accounts = pd.DataFrame(columns=["account_key", "account", "state", "is_current", "status_code"])

    result = build_competitor_opportunities(evidence, accounts)

    assert len(result) == 1
    assert result.iloc[0]["competitor_count"] == 3
    assert result.iloc[0]["confidence"] == "STRONG"


def test_act_company_identity_excludes_current_account_when_shipping_name_differs():
    evidence = pd.DataFrame(
        [
            _evidence("Arturo Fuente", "ACT Store", "800 Main St", "Phoenix", 33.46, -112.06, "af-8"),
            _evidence("Padron", "ACT Store Cigars", "800 N Main Street", "Phoenix", 33.4601, -112.0601, "pa-8"),
        ]
    )
    accounts = pd.DataFrame(
        [
            {
                "account_key": "current-different-shipping-name",
                "account": "Different Shipping Name LLC",
                "company": "ACT Store",
                "address": "800 Main St",
                "city": "Phoenix",
                "state": "AZ",
                "latitude": 33.46,
                "longitude": -112.06,
                "is_current": True,
                "current_sales": 5000.0,
                "status_code": "B",
            }
        ]
    )

    result = build_competitor_opportunities(evidence, accounts)

    assert result.empty


def test_operator_closed_store_is_excluded_without_dropping_other_prospects():
    evidence = pd.DataFrame(
        [
            _evidence("Arturo Fuente", "Monty's Cigars", "4400 N. Sample Ave.", "Tucson", 32.29757, -110.95157, "af-j"),
            _evidence("Rocky Patel", "Monty's Cigars", "4400 North Sample Avenue", "Tucson", 32.29758, -110.95156, "rp-j"),
            _evidence("Arturo Fuente", "Open Prospect", "100 Main St", "Phoenix", 33.45, -112.07, "af-o"),
            _evidence("Padron", "Open Prospect Cigars", "100 N Main Street", "Phoenix", 33.4501, -112.0701, "pa-o"),
        ]
    )
    accounts = pd.DataFrame(columns=["account_key", "account", "state", "is_current", "status_code"])
    exclusions = [
        {
            "name": "Monty's Cigars",
            "city": "Tucson",
            "address": "4400 N. Sample Ave.",
            "latitude": 32.2975724,
            "longitude": -110.9515705,
            "reason": "Operator-confirmed closed / out of business",
        }
    ]

    result = build_competitor_opportunities(evidence, accounts, exclusions=exclusions)

    assert list(result["account"]) == ["Open Prospect"]


def test_load_competitor_exclusions_reads_operator_file(tmp_path):
    path = tmp_path / "exclusions.json"
    path.write_text(
        '{"exclusions": [{"name": "Halfmoon Tobacco Shop II", "city": "Tucson", "address": "7000 E. Example Rd.", "latitude": 32.2621621, "longitude": -110.8520438}]}',
        encoding="utf-8",
    )

    loaded = load_competitor_exclusions(path)

    assert loaded[0]["name"] == "Halfmoon Tobacco Shop II"
    assert load_competitor_exclusions(tmp_path / "missing.json") == []


def test_tracked_arizona_exclusions_cover_operator_review():
    path = Path(__file__).parents[1] / "config" / "competitor_exclusions.json"
    loaded = load_competitor_exclusions(path)
    names = {row["name"] for row in loaded}

    assert "Halfmoon Tobacco Shop II" in names
    assert "Monty's Cigars" in names
    assert "Lakeshore Cigars" in names
    assert "Envoy Fine Cigars" in names
    assert "Fox Ear Smoke Shop" in names
    assert "Lowland's Cigars - AZ" in names
    assert "Elk Tobacconists & Gifts" in names


def test_california_latitude_split_and_colorado_territory_labels():
    assert classify_competitor_territory("CA", 32.7157, -117.1611) == ("Southern California", "n/a")
    assert classify_competitor_territory("CA", 35.4999, -120.0) == ("Southern California", "n/a")
    assert classify_competitor_territory("CA", 35.5, -120.0) == ("Northern California", "n/a")
    assert classify_competitor_territory("CA", 37.3382, -121.8863) == ("Northern California", "n/a")
    assert classify_competitor_territory("CO", 39.7392, -104.9903) == ("Colorado", "n/a")
    assert classify_competitor_territory("AZ", 33.4484, -112.0740)[0] == "Arizona"


def test_two_brand_san_diego_cluster_publishes_southern_california_comp():
    evidence = pd.DataFrame(
        [
            _evidence("Arturo Fuente", "San Diego Prospect", "100 Main St", "San Diego", 32.7157, -117.1611, "af-sd", "CA"),
            _evidence("Padron", "San Diego Prospect Cigars", "100 N Main Street", "San Diego", 32.7158, -117.1612, "pa-sd", "CA"),
        ]
    )
    accounts = pd.DataFrame(columns=["account_key", "account", "state", "is_current", "status_code"])

    result = build_competitor_opportunities(evidence, accounts)

    assert len(result) == 1
    row = result.iloc[0]
    assert row["account"] == "San Diego Prospect"
    assert row["record_class"] == "COMP"
    assert row["status_code"] == "COMP"
    assert row["territory"] == "Southern California"
    assert row["state"] == "CA"
    assert row["current_sales"] == 0.0
    assert row["is_current"] == False
    assert row["arizona_region"] == "n/a"


def test_two_brand_denver_cluster_publishes_colorado_comp():
    evidence = pd.DataFrame(
        [
            _evidence("Arturo Fuente", "Denver Prospect", "1600 Blake St", "Denver", 39.7392, -104.9903, "af-de", "CO"),
            _evidence("Rocky Patel", "Denver Prospect - CO", "1600 Blake Street", "Denver", 39.7393, -104.9904, "rp-de", "CO"),
        ]
    )
    accounts = pd.DataFrame(columns=["account_key", "account", "state", "is_current", "status_code"])

    result = build_competitor_opportunities(evidence, accounts)

    assert len(result) == 1
    row = result.iloc[0]
    assert row["account"] == "Denver Prospect"
    assert row["territory"] == "Colorado"
    assert row["state"] == "CO"
    assert row["current_sales"] == 0.0
    assert row["arizona_region"] == "n/a"


def test_two_brand_san_jose_cluster_publishes_northern_california_comp():
    evidence = pd.DataFrame(
        [
            _evidence("Padron", "San Jose Prospect", "200 Santa Clara St", "San Jose", 37.3382, -121.8863, "pa-sj", "CA"),
            _evidence("Rocky Patel", "San Jose Prospect Cigars", "200 N Santa Clara Street", "San Jose", 37.3383, -121.8864, "rp-sj", "CA"),
        ]
    )
    accounts = pd.DataFrame(columns=["account_key", "account", "state", "is_current", "status_code"])

    result = build_competitor_opportunities(evidence, accounts)

    assert len(result) == 1
    row = result.iloc[0]
    assert row["account"] == "San Jose Prospect"
    assert row["territory"] == "Northern California"
    assert row["state"] == "CA"
    assert row["current_sales"] == 0.0


def test_arizona_exclusion_still_suppresses_store_after_ca_co_clusters_publish():
    evidence = pd.DataFrame(
        [
            _evidence("Arturo Fuente", "Monty's Cigars", "4400 N. Sample Ave.", "Tucson", 32.29757, -110.95157, "af-j"),
            _evidence("Rocky Patel", "Monty's Cigars", "4400 North Sample Avenue", "Tucson", 32.29758, -110.95156, "rp-j"),
            _evidence("Arturo Fuente", "San Diego Prospect", "100 Main St", "San Diego", 32.7157, -117.1611, "af-sd", "CA"),
            _evidence("Padron", "San Diego Prospect Cigars", "100 N Main Street", "San Diego", 32.7158, -117.1612, "pa-sd", "CA"),
            _evidence("Padron", "Denver Prospect", "1600 Blake St", "Denver", 39.7392, -104.9903, "pa-de", "CO"),
            _evidence("Rocky Patel", "Denver Prospect - CO", "1600 Blake Street", "Denver", 39.7393, -104.9904, "rp-de", "CO"),
        ]
    )
    accounts = pd.DataFrame(columns=["account_key", "account", "state", "is_current", "status_code"])
    exclusions = [
        {
            "name": "Monty's Cigars",
            "city": "Tucson",
            "address": "4400 N. Sample Ave.",
            "latitude": 32.2975724,
            "longitude": -110.9515705,
            "reason": "Operator-confirmed closed / out of business",
        }
    ]

    result = build_competitor_opportunities(evidence, accounts, exclusions=exclusions)

    assert set(result["account"]) == {"San Diego Prospect", "Denver Prospect"}
    assert "Monty's Cigars" not in set(result["account"])
    assert set(result["territory"]) == {"Southern California", "Colorado"}


def test_california_shipping_current_account_is_excluded():
    evidence = pd.DataFrame(
        [
            _evidence("Arturo Fuente", "Shipping Current CA", "500 Main St", "San Diego", 32.72, -117.16, "af-ca", "CA"),
            _evidence("Padron", "Shipping Current CA Cigars", "500 N Main Street", "San Diego", 32.7201, -117.1601, "pa-ca", "CA"),
        ]
    )
    accounts = pd.DataFrame(
        [
            {
                "account_key": "shipping-current-ca",
                "account": "Shipping Current CA",
                "address": "900 Sunset Blvd",
                "city": "Los Angeles",
                "state": "CA",
                "shipping_address": "500 Main St",
                "shipping_city": "San Diego",
                "shipping_state": "CA",
                "latitude": None,
                "longitude": None,
                "is_current": True,
                "current_sales": 4000.0,
                "status_code": "B",
            }
        ]
    )

    result = build_competitor_opportunities(evidence, accounts)

    assert result.empty


def test_nevada_evidence_never_publishes_as_comp():
    evidence = pd.DataFrame(
        [
            _evidence("Arturo Fuente", "Vegas Shop", "400 Main St", "Las Vegas", 36.17, -115.14, "af-nv", "NV"),
            _evidence("Padron", "Vegas Shop Cigars", "400 N Main Street", "Las Vegas", 36.1701, -115.1401, "pa-nv", "NV"),
        ]
    )
    accounts = pd.DataFrame(columns=["account_key", "account", "state", "is_current", "status_code"])

    result = build_competitor_opportunities(evidence, accounts)

    assert result.empty


def test_scope_competitors_filters_by_territory_and_hides_route_zones():
    evidence = pd.DataFrame(
        [
            _evidence("Arturo Fuente", "Arizona Prospect", "100 Main St", "Phoenix", 33.45, -112.07, "af-az"),
            _evidence("Padron", "Arizona Prospect Cigars", "100 N Main Street", "Phoenix", 33.4501, -112.0701, "pa-az"),
            _evidence("Arturo Fuente", "San Diego Prospect", "200 Main St", "San Diego", 32.7157, -117.1611, "af-sd", "CA"),
            _evidence("Padron", "San Diego Prospect Cigars", "200 N Main Street", "San Diego", 32.7158, -117.1612, "pa-sd", "CA"),
            _evidence("Padron", "San Jose Prospect", "300 Santa Clara St", "San Jose", 37.3382, -121.8863, "pa-sj", "CA"),
            _evidence("Rocky Patel", "San Jose Prospect Cigars", "300 N Santa Clara Street", "San Jose", 37.3383, -121.8864, "rp-sj", "CA"),
            _evidence("Arturo Fuente", "Denver Prospect", "1600 Blake St", "Denver", 39.7392, -104.9903, "af-de", "CO"),
            _evidence("Rocky Patel", "Denver Prospect - CO", "1600 Blake Street", "Denver", 39.7393, -104.9904, "rp-de", "CO"),
        ]
    )
    accounts = pd.DataFrame(columns=["account_key", "account", "state", "is_current", "status_code"])
    result = build_competitor_opportunities(evidence, accounts)

    by_territory = result.set_index("account")["territory"].to_dict()
    assert by_territory["Arizona Prospect"] == "Arizona"
    assert by_territory["San Diego Prospect"] == "Southern California"
    assert by_territory["San Jose Prospect"] == "Northern California"
    assert by_territory["Denver Prospect"] == "Colorado"

    socal = scope_competitors(result, "Southern California")
    assert list(socal["account"]) == ["San Diego Prospect"]
    norcal = scope_competitors(result, "Northern California")
    assert list(norcal["account"]) == ["San Jose Prospect"]
    colorado = scope_competitors(result, "Colorado")
    assert list(colorado["account"]) == ["Denver Prospect"]
    arizona = scope_competitors(result, "Arizona — Statewide")
    assert list(arizona["account"]) == ["Arizona Prospect"]
    phoenix = scope_competitors(result, "Phoenix")
    assert list(phoenix["account"]) == ["Arizona Prospect"]
    assert list(scope_competitors(result, "L.A.")["account"]) == []
    assert list(scope_competitors(result, "San Diego")["account"]) == []
    assert set(scope_competitors(result, "All Territories")["account"]) == {
        "Arizona Prospect",
        "San Diego Prospect",
        "San Jose Prospect",
        "Denver Prospect",
    }

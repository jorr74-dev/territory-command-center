from __future__ import annotations

import pandas as pd

from territory_command_center.deployment import compare_deployment_modes


SAN = (32.7334, -117.1922)
BUR = (34.2032, -118.3592)
MODES = {
    "SAN → SAN": (SAN, SAN),
    "BUR → BUR": (BUR, BUR),
    "SAN → BUR": (SAN, BUR),
    "BUR → SAN": (BUR, SAN),
}


def _accounts() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"account_key": "south", "account": "South", "latitude": 32.80, "longitude": -117.15},
            {"account_key": "middle", "account": "Middle", "latitude": 33.70, "longitude": -117.90},
            {"account_key": "north", "account": "North", "latitude": 34.15, "longitude": -118.25},
        ]
    )


def test_compare_deployment_modes_scores_all_four_against_same_roster():
    comparison, routes = compare_deployment_modes(_accounts(), MODES)

    assert set(comparison["mode"]) == set(MODES)
    assert comparison["rank"].tolist() == [1, 2, 3, 4]
    assert comparison["total_miles"].is_monotonic_increasing
    assert comparison["stop_count"].eq(3).all()
    assert comparison["unique_stop_count"].eq(3).all()
    assert set(routes) == set(MODES)
    for route in routes.values():
        assert set(route["account_key"]) == {"south", "middle", "north"}
        assert route["account_key"].nunique() == 3


def test_compare_deployment_modes_keeps_each_modes_exact_anchors():
    comparison, routes = compare_deployment_modes(_accounts(), MODES)

    for mode, (start, end) in MODES.items():
        assert routes[mode].attrs["start"] == start
        assert routes[mode].attrs["end"] == end
        row = comparison.set_index("mode").loc[mode]
        assert row["start_anchor"] == start
        assert row["end_anchor"] == end
        assert row["total_miles"] == routes[mode].attrs["total_miles"]


def test_compare_deployment_modes_rejects_duplicate_account_roster():
    duplicate = pd.concat([_accounts(), _accounts().iloc[[0]]], ignore_index=True)

    try:
        compare_deployment_modes(duplicate, MODES)
    except ValueError as exc:
        assert "unique" in str(exc).lower()
    else:
        raise AssertionError("Expected duplicate roster to be rejected")

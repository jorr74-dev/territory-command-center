from __future__ import annotations

from collections.abc import Mapping

import pandas as pd

from territory_command_center.routing import optimize_open_path


Anchor = tuple[float, float]
ModeAnchors = Mapping[str, tuple[Anchor, Anchor]]


def compare_deployment_modes(
    accounts: pd.DataFrame,
    modes: ModeAnchors,
) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
    """Rank fixed-anchor trip modes against one unchanged account roster."""
    if accounts["account_key"].duplicated().any():
        raise ValueError("Deployment comparison requires a unique account roster")
    if not modes:
        raise ValueError("At least one deployment mode is required")

    routes: dict[str, pd.DataFrame] = {}
    rows: list[dict[str, object]] = []
    for mode, anchors in modes.items():
        start, end = anchors
        route = optimize_open_path(accounts, start=start, end=end)
        routes[mode] = route
        rows.append(
            {
                "mode": mode,
                "start_anchor": start,
                "end_anchor": end,
                "stop_count": len(route),
                "unique_stop_count": int(route["account_key"].nunique()),
                "total_miles": float(route.attrs["total_miles"]),
                "first_stop": str(route.iloc[0]["account"]) if not route.empty else "",
                "last_stop": str(route.iloc[-1]["account"]) if not route.empty else "",
                "routing_basis": str(route.attrs["routing_basis"]),
            }
        )

    comparison = pd.DataFrame(rows).sort_values(
        ["total_miles", "mode"], ascending=[True, True], kind="stable"
    ).reset_index(drop=True)
    comparison.insert(0, "rank", range(1, len(comparison) + 1))
    return comparison, routes

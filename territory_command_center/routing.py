from __future__ import annotations

import math

import pandas as pd


EARTH_RADIUS_MILES = 3958.7613


def haversine_miles(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    value = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return EARTH_RADIUS_MILES * 2 * math.atan2(math.sqrt(value), math.sqrt(1 - value))


def _route_cost(
    order: list[int],
    points: list[tuple[float, float]],
    start: tuple[float, float],
    end: tuple[float, float],
    distance_matrix: list[list[float]] | None = None,
) -> float:
    if distance_matrix is not None:
        sequence = [0] + [index + 1 for index in order] + [len(points) + 1]
        return sum(float(distance_matrix[a][b]) for a, b in zip(sequence, sequence[1:]))
    sequence = [start] + [points[index] for index in order] + [end]
    return sum(haversine_miles(a, b) for a, b in zip(sequence, sequence[1:]))


def optimize_open_path(
    accounts: pd.DataFrame,
    *,
    start: tuple[float, float],
    end: tuple[float, float],
    distance_matrix: list[list[float]] | None = None,
) -> pd.DataFrame:
    """Return a deterministic fixed-start/fixed-end geographic route."""
    if accounts.empty:
        result = accounts.copy()
        result["stop_number"] = pd.Series(dtype=int)
        result["leg_miles"] = pd.Series(dtype=float)
        result.attrs.update(start=start, end=end, total_miles=0.0, routing_basis="road matrix" if distance_matrix is not None else "air distance")
        return result
    work = accounts.copy().reset_index(drop=True)
    lat = pd.to_numeric(work["latitude"], errors="coerce")
    lon = pd.to_numeric(work["longitude"], errors="coerce")
    if lat.isna().any() or lon.isna().any():
        missing = work.loc[lat.isna() | lon.isna(), "account_key"].tolist()
        raise ValueError(f"Route accounts missing coordinates: {missing}")
    if work["account_key"].duplicated().any():
        raise ValueError("Route accounts must be unique")
    points = list(zip(lat.astype(float), lon.astype(float)))
    if distance_matrix is not None:
        expected = len(points) + 2
        if len(distance_matrix) != expected or any(len(row) != expected for row in distance_matrix):
            raise ValueError(f"Distance matrix must be {expected}x{expected}")
        if any(value is None or not math.isfinite(float(value)) or float(value) < 0 for row in distance_matrix for value in row):
            raise ValueError("Distance matrix contains missing, unreachable, or invalid legs")

    def leg(source: int | None, target: int) -> float:
        if distance_matrix is not None:
            source_index = 0 if source is None else source + 1
            return float(distance_matrix[source_index][target + 1])
        origin = start if source is None else points[source]
        return haversine_miles(origin, points[target])

    unused = set(range(len(work)))
    order: list[int] = []
    current_index: int | None = None
    while unused:
        next_index = min(unused, key=lambda idx: (leg(current_index, idx), work.iloc[idx]["account_key"]))
        order.append(next_index)
        unused.remove(next_index)
        current_index = next_index

    best_cost = _route_cost(order, points, start, end, distance_matrix)
    changed = True
    while changed:
        changed = False
        for left in range(len(order) - 1):
            for right in range(left + 2, len(order) + 1):
                candidate = order[:left] + list(reversed(order[left:right])) + order[right:]
                cost = _route_cost(candidate, points, start, end, distance_matrix)
                if cost + 1e-9 < best_cost:
                    order, best_cost, changed = candidate, cost, True

    result = work.iloc[order].copy().reset_index(drop=True)
    result["stop_number"] = range(1, len(result) + 1)
    legs: list[float] = []
    previous_index: int | None = None
    for account_index in order:
        legs.append(round(leg(previous_index, account_index), 1))
        previous_index = account_index
    result["leg_miles"] = legs
    result.attrs.update(
        start=start,
        end=end,
        total_miles=round(best_cost, 1),
        routing_basis="road matrix" if distance_matrix is not None else "air distance",
    )
    return result


def optimize_daily_anchor_plan(
    accounts: pd.DataFrame,
    *,
    daily_anchors: list[dict[str, object]],
    max_stops_per_day: int,
    appointment_dates: dict[str, str] | None = None,
) -> pd.DataFrame:
    """Assign and route one roster against each field day's real anchors."""
    if not daily_anchors or max_stops_per_day < 1:
        raise ValueError("Daily anchors and positive daily capacity are required")
    if len(accounts) > len(daily_anchors) * max_stops_per_day:
        raise ValueError("Selected route exceeds available daily capacity")
    if accounts["account_key"].astype(str).duplicated().any():
        raise ValueError("Route accounts must be unique")

    dates = [str(anchor["date"]) for anchor in daily_anchors]
    if len(set(dates)) != len(dates):
        raise ValueError("Daily anchor dates must be unique")
    anchors_by_date: dict[str, dict[str, object]] = {}
    for anchor, day in zip(daily_anchors, dates):
        try:
            start = tuple(float(value) for value in anchor["start"])
            end = tuple(float(value) for value in anchor["end"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Invalid daily anchors for {day}") from exc
        if len(start) != 2 or len(end) != 2 or not all(math.isfinite(value) for value in start + end):
            raise ValueError(f"Invalid daily anchors for {day}")
        anchors_by_date[day] = {
            "start": start,
            "end": end,
            "start_label": str(anchor.get("start_label") or f"{start[0]:.4f}, {start[1]:.4f}"),
            "end_label": str(anchor.get("end_label") or f"{end[0]:.4f}, {end[1]:.4f}"),
        }

    work = accounts.copy().reset_index(drop=True)
    lat = pd.to_numeric(work["latitude"], errors="coerce")
    lon = pd.to_numeric(work["longitude"], errors="coerce")
    invalid_coordinates = lat.isna() | lon.isna() | ~lat.map(math.isfinite) | ~lon.map(math.isfinite)
    if invalid_coordinates.any():
        missing = work.loc[invalid_coordinates, "account_key"].astype(str).tolist()
        raise ValueError(f"Route accounts missing or invalid coordinates: {missing}")
    work["account_key"] = work["account_key"].astype(str)
    locks = {str(key): str(value) for key, value in (appointment_dates or {}).items()}
    unknown = sorted(set(locks) - set(work["account_key"]))
    if unknown:
        raise ValueError(f"Appointment locks reference accounts outside the route: {unknown}")
    outside = sorted({value for value in locks.values() if value not in anchors_by_date})
    if outside:
        raise ValueError(f"Appointment dates fall outside the trip window: {outside}")

    base, remainder = divmod(len(work), len(dates))
    targets = {day: base + (1 if index < remainder else 0) for index, day in enumerate(dates)}
    locked_counts = {day: sum(1 for value in locks.values() if value == day) for day in dates}
    if any(count > max_stops_per_day for count in locked_counts.values()):
        raise ValueError("Appointment locks exceed daily capacity")
    for day in dates:
        targets[day] = max(targets[day], locked_counts[day])
    while sum(targets.values()) > len(work):
        candidates = [day for day in dates if targets[day] > locked_counts[day]]
        if not candidates:
            raise ValueError("Appointment locks cannot fit the available daily capacity")
        reduce_day = max(candidates, key=lambda day: (targets[day], dates.index(day)))
        targets[reduce_day] -= 1
    if any(count > max_stops_per_day for count in targets.values()):
        raise ValueError("Selected route exceeds available daily capacity")

    assignments: dict[str, list[str]] = {day: [] for day in dates}
    for key, day in locks.items():
        assignments[day].append(key)
    rows_by_key = work.set_index("account_key", drop=False)

    def route_for(day: str, keys: list[str]) -> pd.DataFrame:
        subset = rows_by_key.loc[keys].copy() if keys else work.head(0).copy()
        if isinstance(subset, pd.Series):
            subset = subset.to_frame().T
        anchor = anchors_by_date[day]
        return optimize_open_path(subset.reset_index(drop=True), start=anchor["start"], end=anchor["end"])

    def route_cost(day: str, keys: list[str]) -> float:
        if not keys:
            anchor = anchors_by_date[day]
            return haversine_miles(anchor["start"], anchor["end"])
        return float(route_for(day, keys).attrs["total_miles"])

    unlocked = [key for key in work["account_key"] if key not in locks]
    unlocked.sort(
        key=lambda key: (
            -max(
                haversine_miles(
                    (float(rows_by_key.loc[key, "latitude"]), float(rows_by_key.loc[key, "longitude"])),
                    anchors_by_date[day]["start"],
                )
                for day in dates
            ),
            key,
        )
    )
    for key in unlocked:
        candidates = [day for day in dates if len(assignments[day]) < targets[day]]
        chosen = min(
            candidates,
            key=lambda day: (
                route_cost(day, assignments[day] + [key]) - route_cost(day, assignments[day]),
                len(assignments[day]),
                dates.index(day),
            ),
        )
        assignments[chosen].append(key)

    # Deterministic pair swaps reduce cross-day geographic waste without moving appointments.
    improved = True
    while improved:
        improved = False
        for left_index, left_day in enumerate(dates[:-1]):
            for right_day in dates[left_index + 1:]:
                baseline = route_cost(left_day, assignments[left_day]) + route_cost(right_day, assignments[right_day])
                for left_key in sorted(key for key in assignments[left_day] if key not in locks):
                    for right_key in sorted(key for key in assignments[right_day] if key not in locks):
                        left_trial = [right_key if key == left_key else key for key in assignments[left_day]]
                        right_trial = [left_key if key == right_key else key for key in assignments[right_day]]
                        trial = route_cost(left_day, left_trial) + route_cost(right_day, right_trial)
                        if trial + 0.05 < baseline:
                            assignments[left_day], assignments[right_day] = left_trial, right_trial
                            improved = True
                            break
                    if improved:
                        break
                if improved:
                    break
            if improved:
                break

    parts: list[pd.DataFrame] = []
    daily_summary: list[dict[str, object]] = []
    total_miles = 0.0
    for day_number, day in enumerate(dates, start=1):
        route = route_for(day, assignments[day])
        day_total = route_cost(day, assignments[day])
        displayed_day_total = round(day_total, 1)
        total_miles += displayed_day_total
        anchor = anchors_by_date[day]
        daily_summary.append({
            "date": day,
            "day": day_number,
            "stops": len(route),
            "start_label": anchor["start_label"],
            "end_label": anchor["end_label"],
            "total_miles": displayed_day_total,
        })
        route["planned_date"] = day
        route["day"] = day_number
        route["daily_stop"] = range(1, len(route) + 1)
        route["appointment_locked"] = route["account_key"].isin(locks)
        route["day_start_label"] = anchor["start_label"]
        route["day_end_label"] = anchor["end_label"]
        route["day_total_miles"] = round(day_total, 1)
        parts.append(route)
    planned = pd.concat(parts, ignore_index=True) if parts else work.head(0)
    planned.attrs.update(
        total_miles=round(total_miles, 1),
        daily_anchors=daily_anchors,
        daily_summary=daily_summary,
        routing_basis="air distance",
    )
    return planned


def optimize_arrival_house_departure_plan(
    accounts: pd.DataFrame,
    *,
    daily_anchors: list[dict[str, object]],
    max_stops_per_day: int,
    appointment_dates: dict[str, str] | None = None,
) -> pd.DataFrame:
    """Keep the southern corridor on airport edge days and house loops inland/north."""
    if len(daily_anchors) < 3 or accounts.empty:
        return optimize_daily_anchor_plan(
            accounts,
            daily_anchors=daily_anchors,
            max_stops_per_day=max_stops_per_day,
            appointment_dates=appointment_dates,
        )
    if len(accounts) > len(daily_anchors) * max_stops_per_day:
        raise ValueError("Selected route exceeds available daily capacity")
    work = accounts.copy().reset_index(drop=True)
    work["account_key"] = work["account_key"].astype(str)
    latitude = pd.to_numeric(work["latitude"], errors="coerce")
    if latitude.isna().any():
        missing = work.loc[latitude.isna(), "account_key"].tolist()
        raise ValueError(f"Route accounts missing coordinates: {missing}")

    dates = [str(anchor["date"]) for anchor in daily_anchors]
    if len(set(dates)) != len(dates):
        raise ValueError("Daily anchor dates must be globally unique")
    edge_dates = {dates[0], dates[-1]}
    middle_dates = set(dates[1:-1])
    locks = {str(key): str(value) for key, value in (appointment_dates or {}).items()}
    unknown = sorted(set(locks) - set(work["account_key"]))
    if unknown:
        raise ValueError(f"Appointment locks reference accounts outside the route: {unknown}")
    outside = sorted({value for value in locks.values() if value not in set(dates)})
    if outside:
        raise ValueError(f"Appointment dates fall outside the trip window: {outside}")

    base, remainder = divmod(len(work), len(dates))
    target_counts = [base + (1 if index < remainder else 0) for index in range(len(dates))]
    if max(target_counts, default=0) > max_stops_per_day:
        raise ValueError("Selected route exceeds available daily capacity")
    desired_edge_target = target_counts[0] + target_counts[-1]
    forced_edge = {key for key, day in locks.items() if day in edge_dates}
    forced_middle = {key for key, day in locks.items() if day in middle_dates}
    edge_capacity = 2 * max_stops_per_day
    middle_capacity = (len(dates) - 2) * max_stops_per_day
    minimum_edge_target = max(len(forced_edge), len(work) - middle_capacity)
    maximum_edge_target = min(edge_capacity, len(work) - len(forced_middle))
    if minimum_edge_target > maximum_edge_target:
        raise ValueError("Appointment locks cannot fit the airport-corridor day capacity")
    edge_target = min(max(desired_edge_target, minimum_edge_target), maximum_edge_target)

    available = work[~work["account_key"].isin(forced_edge | forced_middle)].copy()
    available["_latitude"] = pd.to_numeric(available["latitude"], errors="coerce")
    chosen = available.sort_values(["_latitude", "account_key"], kind="stable").head(edge_target - len(forced_edge))
    edge_keys = forced_edge | set(chosen["account_key"])
    edge_accounts = work[work["account_key"].isin(edge_keys)].copy()
    middle_accounts = work[~work["account_key"].isin(edge_keys)].copy()

    edge_anchors = [daily_anchors[0], daily_anchors[-1]]
    middle_anchors = daily_anchors[1:-1]
    edge_locks = {key: day for key, day in locks.items() if day in edge_dates}
    middle_locks = {key: day for key, day in locks.items() if day in middle_dates}
    edge_plan = optimize_daily_anchor_plan(
        edge_accounts,
        daily_anchors=edge_anchors,
        max_stops_per_day=max_stops_per_day,
        appointment_dates=edge_locks,
    )
    middle_plan = optimize_daily_anchor_plan(
        middle_accounts,
        daily_anchors=middle_anchors,
        max_stops_per_day=max_stops_per_day,
        appointment_dates=middle_locks,
    )
    planned = pd.concat([edge_plan, middle_plan], ignore_index=True)
    day_order = {day: index + 1 for index, day in enumerate(dates)}
    planned["day"] = planned["planned_date"].map(day_order)
    planned = planned.sort_values(["day", "daily_stop"], kind="stable").reset_index(drop=True)
    total_miles = round(float(edge_plan.attrs.get("total_miles", 0.0)) + float(middle_plan.attrs.get("total_miles", 0.0)), 1)
    summary_by_date = {
        str(row["date"]): row
        for row in edge_plan.attrs.get("daily_summary", []) + middle_plan.attrs.get("daily_summary", [])
    }
    daily_summary = [
        {**summary_by_date[day], "day": index + 1}
        for index, day in enumerate(dates)
    ]
    planned.attrs.update(
        total_miles=total_miles,
        daily_anchors=daily_anchors,
        daily_summary=daily_summary,
        routing_basis="air distance",
    )
    return planned


def partition_route(route: pd.DataFrame, *, days: int, max_stops_per_day: int) -> pd.DataFrame:
    if days < 1 or max_stops_per_day < 1:
        raise ValueError("days and max_stops_per_day must be positive")
    if len(route) > days * max_stops_per_day:
        raise ValueError("Selected route exceeds available daily capacity")
    result = route.copy().reset_index(drop=True)
    if result.empty:
        result["day"] = pd.Series(dtype=int)
        return result
    base, remainder = divmod(len(result), days)
    counts = [base + (1 if index < remainder else 0) for index in range(days)]
    if max(counts) > max_stops_per_day:
        raise ValueError("Selected route exceeds available daily capacity")
    assignments: list[int] = []
    for day, count in enumerate(counts, start=1):
        assignments.extend([day] * count)
    result["day"] = assignments
    return result


def partition_route_with_appointments(
    route: pd.DataFrame,
    *,
    trip_dates: list[str],
    max_stops_per_day: int,
    appointment_dates: dict[str, str] | None = None,
) -> pd.DataFrame:
    """Assign route rows to dates while honoring exact appointment-day locks."""
    if not trip_dates or max_stops_per_day < 1:
        raise ValueError("Trip dates and daily capacity are required")
    if len(set(trip_dates)) != len(trip_dates):
        raise ValueError("Trip dates must be unique")
    if len(route) > len(trip_dates) * max_stops_per_day:
        raise ValueError("Selected route exceeds available daily capacity")
    if route["account_key"].duplicated().any():
        raise ValueError("Route accounts must be unique")

    locks = {str(key): str(value) for key, value in (appointment_dates or {}).items()}
    route_keys = set(route["account_key"].astype(str))
    unknown = sorted(set(locks) - route_keys)
    if unknown:
        raise ValueError(f"Appointment locks reference accounts outside the route: {unknown}")
    outside = sorted({value for value in locks.values() if value not in set(trip_dates)})
    if outside:
        raise ValueError(f"Appointment dates fall outside the trip window: {outside}")

    result = route.copy().reset_index(drop=True)
    result["_route_order"] = range(len(result))
    result["_key"] = result["account_key"].astype(str)
    assignments: dict[str, list[int]] = {day: [] for day in trip_dates}
    locked_indices: set[int] = set()
    for index, row in result.iterrows():
        key = row["_key"]
        if key not in locks:
            continue
        day = locks[key]
        assignments[day].append(index)
        locked_indices.add(index)
    overloaded = [day for day, indices in assignments.items() if len(indices) > max_stops_per_day]
    if overloaded:
        raise ValueError(f"Appointment locks exceed daily capacity: {overloaded}")

    base, remainder = divmod(len(result), len(trip_dates))
    target_counts = [base + (1 if index < remainder else 0) for index in range(len(trip_dates))]
    locked_counts = [len(assignments[day]) for day in trip_dates]
    for index, locked_count in enumerate(locked_counts):
        target_counts[index] = max(target_counts[index], locked_count)
    minimum_counts = [
        max(locked_count, 1 if len(result) >= len(trip_dates) else 0)
        for locked_count in locked_counts
    ]
    while sum(target_counts) > len(result):
        candidates = [
            index for index, target in enumerate(target_counts)
            if target > minimum_counts[index]
        ]
        if not candidates:
            raise ValueError("Appointment locks cannot fit the available trip days")
        reduce_index = max(candidates, key=lambda index: (target_counts[index], index))
        target_counts[reduce_index] -= 1
    if any(target > max_stops_per_day for target in target_counts):
        raise ValueError("Appointment locks exceed daily capacity")

    for index in result.index:
        if index in locked_indices:
            continue
        target_day = next(
            (
                day for day_index, day in enumerate(trip_dates)
                if len(assignments[day]) < target_counts[day_index]
            ),
            None,
        )
        if target_day is None:
            raise ValueError("Selected route exceeds available daily capacity")
        assignments[target_day].append(index)

    parts: list[pd.DataFrame] = []
    for day_number, day in enumerate(trip_dates, start=1):
        indices = sorted(assignments[day], key=lambda index: int(result.loc[index, "_route_order"]))
        part = result.loc[indices].copy()
        part["planned_date"] = day
        part["day"] = day_number
        part["daily_stop"] = range(1, len(part) + 1)
        part["appointment_locked"] = part["_key"].isin(locks)
        parts.append(part)
    planned = pd.concat(parts, ignore_index=True) if parts else result.head(0)
    return planned.drop(columns=["_route_order", "_key"])

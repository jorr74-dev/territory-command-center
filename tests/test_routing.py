from __future__ import annotations

import pandas as pd

from territory_command_center.routing import (
    optimize_arrival_house_departure_plan,
    optimize_daily_anchor_plan,
    optimize_open_path,
    partition_route,
    partition_route_with_appointments,
)


def test_open_path_respects_fixed_anchors_and_visits_every_account_once():
    accounts = pd.DataFrame(
        [
            {"account_key": "east", "account": "East", "latitude": 0.0, "longitude": 2.0},
            {"account_key": "west", "account": "West", "latitude": 0.0, "longitude": 1.0},
            {"account_key": "north", "account": "North", "latitude": 1.0, "longitude": 2.0},
        ]
    )

    route = optimize_open_path(accounts, start=(0.0, 0.0), end=(0.0, 3.0))

    assert route["account_key"].tolist() == ["west", "north", "east"] or route["account_key"].tolist() == ["west", "east", "north"]
    assert route["account_key"].nunique() == 3
    assert route["stop_number"].tolist() == [1, 2, 3]
    assert route["leg_miles"].ge(0).all()
    assert route.attrs["start"] == (0.0, 0.0)
    assert route.attrs["end"] == (0.0, 3.0)
    assert route.attrs["total_miles"] > 0


def test_partition_route_preserves_sequence_and_caps_each_day():
    route = pd.DataFrame(
        [{"account_key": str(i), "stop_number": i + 1} for i in range(7)]
    )

    planned = partition_route(route, days=3, max_stops_per_day=3)

    assert planned["account_key"].tolist() == [str(i) for i in range(7)]
    assert planned.groupby("day").size().max() == 3
    assert planned["day"].tolist() == [1, 1, 1, 2, 2, 3, 3]


def test_open_path_can_use_validated_road_matrix_instead_of_air_distance():
    accounts = pd.DataFrame(
        [
            {"account_key": "a", "account": "A", "latitude": 0.0, "longitude": 1.0},
            {"account_key": "b", "account": "B", "latitude": 0.0, "longitude": 2.0},
        ]
    )
    # Matrix order is start, account a, account b, end.
    road_miles = [
        [0.0, 10.0, 1.0, 99.0],
        [10.0, 0.0, 1.0, 1.0],
        [1.0, 1.0, 0.0, 10.0],
        [99.0, 1.0, 10.0, 0.0],
    ]

    route = optimize_open_path(
        accounts,
        start=(0.0, 0.0),
        end=(0.0, 3.0),
        distance_matrix=road_miles,
    )

    assert route["account_key"].tolist() == ["b", "a"]
    assert route["leg_miles"].tolist() == [1.0, 1.0]
    assert route.attrs["total_miles"] == 3.0
    assert route.attrs["routing_basis"] == "road matrix"


def test_appointment_partition_locks_accounts_to_exact_trip_dates():
    route = pd.DataFrame(
        [
            {"account_key": "a", "account": "A", "stop_number": 1},
            {"account_key": "b", "account": "B", "stop_number": 2},
            {"account_key": "c", "account": "C", "stop_number": 3},
            {"account_key": "d", "account": "D", "stop_number": 4},
        ]
    )

    planned = partition_route_with_appointments(
        route,
        trip_dates=["2026-08-25", "2026-08-26"],
        max_stops_per_day=2,
        appointment_dates={"a": "2026-08-26", "d": "2026-08-25"},
    )

    by_key = planned.set_index("account_key")
    assert by_key.loc["a", "planned_date"] == "2026-08-26"
    assert by_key.loc["d", "planned_date"] == "2026-08-25"
    assert bool(by_key.loc["a", "appointment_locked"]) is True
    assert bool(by_key.loc["d", "appointment_locked"]) is True
    assert planned["account_key"].nunique() == 4
    assert planned.groupby("planned_date").size().max() == 2
    assert planned.groupby("planned_date")["daily_stop"].apply(list).tolist() == [[1, 2], [1, 2]]


def test_appointment_partition_rejects_out_of_window_and_over_capacity_locks():
    route = pd.DataFrame(
        [
            {"account_key": "a", "stop_number": 1},
            {"account_key": "b", "stop_number": 2},
        ]
    )

    for locks, message in [
        ({"a": "2026-08-27"}, "outside"),
        ({"a": "2026-08-25", "b": "2026-08-25"}, "capacity"),
    ]:
        try:
            partition_route_with_appointments(
                route,
                trip_dates=["2026-08-25", "2026-08-26"],
                max_stops_per_day=1,
                appointment_dates=locks,
            )
        except ValueError as exc:
            assert message in str(exc).lower()
        else:
            raise AssertionError(f"Expected {message} validation error")


def test_appointment_partition_balances_unlocked_stops_across_trip_days():
    route = pd.DataFrame(
        [{"account_key": str(index), "stop_number": index + 1} for index in range(10)]
    )

    planned = partition_route_with_appointments(
        route,
        trip_dates=["2026-08-25", "2026-08-26", "2026-08-27", "2026-08-28"],
        max_stops_per_day=5,
    )

    counts = planned.groupby("planned_date").size().tolist()
    assert counts == [3, 3, 2, 2]


def test_daily_anchor_plan_uses_each_days_real_start_and_end():
    accounts = pd.DataFrame(
        [
            {"account_key": str(index), "account": f"Account {index}", "latitude": 0.0, "longitude": float(index + 1)}
            for index in range(8)
        ]
    )
    anchors = [
        {
            "date": "2026-09-01",
            "start": (0.0, 0.0),
            "end": (0.0, 4.5),
            "start_label": "SAN airport",
            "end_label": "Field-base house",
        },
        {
            "date": "2026-09-02",
            "start": (0.0, 4.5),
            "end": (0.0, 0.0),
            "start_label": "Field-base house",
            "end_label": "SAN airport",
        },
    ]

    planned = optimize_daily_anchor_plan(accounts, daily_anchors=anchors, max_stops_per_day=4)

    assert planned["account_key"].nunique() == 8
    assert planned.groupby("planned_date").size().to_dict() == {"2026-09-01": 4, "2026-09-02": 4}
    assert planned.groupby("planned_date")["daily_stop"].apply(list).tolist() == [[1, 2, 3, 4], [1, 2, 3, 4]]
    first = planned[planned["planned_date"] == "2026-09-01"]
    second = planned[planned["planned_date"] == "2026-09-02"]
    assert set(first["day_start_label"]) == {"SAN airport"}
    assert set(first["day_end_label"]) == {"Field-base house"}
    assert set(second["day_start_label"]) == {"Field-base house"}
    assert set(second["day_end_label"]) == {"SAN airport"}
    assert planned.attrs["total_miles"] == round(sum(planned.groupby("planned_date")["day_total_miles"].first()), 1)
    assert planned.attrs["total_miles"] > planned["leg_miles"].sum()


def test_daily_anchor_plan_honors_exact_appointment_dates():
    accounts = pd.DataFrame(
        [
            {"account_key": "south", "account": "South", "latitude": 0.0, "longitude": 1.0},
            {"account_key": "north", "account": "North", "latitude": 0.0, "longitude": 9.0},
        ]
    )
    anchors = [
        {"date": "2026-09-01", "start": (0.0, 0.0), "end": (0.0, 5.0)},
        {"date": "2026-09-02", "start": (0.0, 5.0), "end": (0.0, 5.0)},
    ]

    planned = optimize_daily_anchor_plan(
        accounts,
        daily_anchors=anchors,
        max_stops_per_day=1,
        appointment_dates={"north": "2026-09-01"},
    ).set_index("account_key")

    assert planned.loc["north", "planned_date"] == "2026-09-01"
    assert bool(planned.loc["north", "appointment_locked"]) is True
    assert planned.loc["south", "planned_date"] == "2026-09-02"


def test_daily_anchor_plan_rejects_capacity_overflow():
    accounts = pd.DataFrame(
        [
            {"account_key": str(index), "account": str(index), "latitude": 0.0, "longitude": float(index)}
            for index in range(3)
        ]
    )

    try:
        optimize_daily_anchor_plan(
            accounts,
            daily_anchors=[{"date": "2026-09-01", "start": (0.0, 0.0), "end": (0.0, 0.0)}],
            max_stops_per_day=2,
        )
    except ValueError as exc:
        assert "capacity" in str(exc).lower()
    else:
        raise AssertionError("Expected capacity validation error")


def test_arrival_house_departure_plan_keeps_southern_corridor_on_flight_days():
    accounts = pd.DataFrame([
        {"account_key": str(index), "account": str(index), "latitude": float(index + 1), "longitude": 0.0}
        for index in range(8)
    ])
    anchors = [
        {"date": "d1", "start": (0.0, 0.0), "end": (5.0, 0.0), "start_label": "Airport", "end_label": "House"},
        {"date": "d2", "start": (5.0, 0.0), "end": (5.0, 0.0), "start_label": "House", "end_label": "House"},
        {"date": "d3", "start": (5.0, 0.0), "end": (5.0, 0.0), "start_label": "House", "end_label": "House"},
        {"date": "d4", "start": (5.0, 0.0), "end": (0.0, 0.0), "start_label": "House", "end_label": "Airport"},
    ]

    planned = optimize_arrival_house_departure_plan(accounts, daily_anchors=anchors, max_stops_per_day=2)

    edge = planned[planned["planned_date"].isin(["d1", "d4"])]
    middle = planned[planned["planned_date"].isin(["d2", "d3"])]
    assert set(edge["account_key"]) == {"0", "1", "2", "3"}
    assert set(middle["account_key"]) == {"4", "5", "6", "7"}
    assert planned.groupby("planned_date").size().to_dict() == {"d1": 2, "d2": 2, "d3": 2, "d4": 2}


def test_daily_anchor_plan_includes_empty_day_anchor_mileage_and_summary():
    accounts = pd.DataFrame([
        {"account_key": "only", "account": "Only", "latitude": 1.0, "longitude": 0.0},
    ])
    anchors = [
        {"date": "d1", "start": (0.0, 0.0), "end": (2.0, 0.0), "start_label": "Airport", "end_label": "House"},
        {"date": "d2", "start": (2.0, 0.0), "end": (2.0, 0.0), "start_label": "House", "end_label": "House"},
        {"date": "d3", "start": (2.0, 0.0), "end": (2.0, 0.0), "start_label": "House", "end_label": "House"},
        {"date": "d4", "start": (2.0, 0.0), "end": (0.0, 0.0), "start_label": "House", "end_label": "Airport"},
    ]

    planned = optimize_daily_anchor_plan(accounts, daily_anchors=anchors, max_stops_per_day=5)
    summary = planned.attrs["daily_summary"]

    assert [row["date"] for row in summary] == ["d1", "d2", "d3", "d4"]
    assert [row["stops"] for row in summary] == [1, 0, 0, 0]
    assert summary[-1]["total_miles"] > 0
    assert planned.attrs["total_miles"] == round(sum(row["total_miles"] for row in summary), 1)


def test_arrival_house_departure_plan_rejects_globally_duplicate_dates():
    accounts = pd.DataFrame([
        {"account_key": "a", "account": "A", "latitude": 1.0, "longitude": 0.0},
    ])
    anchors = [
        {"date": "d1", "start": (0.0, 0.0), "end": (2.0, 0.0)},
        {"date": "d1", "start": (2.0, 0.0), "end": (2.0, 0.0)},
        {"date": "d3", "start": (2.0, 0.0), "end": (2.0, 0.0)},
        {"date": "d4", "start": (2.0, 0.0), "end": (0.0, 0.0)},
    ]

    try:
        optimize_arrival_house_departure_plan(accounts, daily_anchors=anchors, max_stops_per_day=5)
    except ValueError as exc:
        assert "unique" in str(exc).lower()
    else:
        raise AssertionError("Expected globally duplicate daily-anchor dates to fail")


def test_daily_anchor_total_equals_sum_of_displayed_daily_miles():
    accounts = pd.DataFrame(columns=["account_key", "account", "latitude", "longitude"])
    anchors = [
        {"date": f"d{index}", "start": (0.0, 0.0), "end": (0.001, 0.0)}
        for index in range(1, 5)
    ]

    planned = optimize_daily_anchor_plan(accounts, daily_anchors=anchors, max_stops_per_day=5)
    displayed_sum = round(sum(row["total_miles"] for row in planned.attrs["daily_summary"]), 1)

    assert planned.attrs["total_miles"] == displayed_sum


def test_arrival_house_departure_plan_expands_corridor_for_feasible_appointment_locks():
    accounts = pd.DataFrame([
        {"account_key": str(index), "account": str(index), "latitude": float(index + 1), "longitude": 0.0}
        for index in range(8)
    ])
    anchors = [
        {"date": "d1", "start": (0.0, 0.0), "end": (5.0, 0.0)},
        {"date": "d2", "start": (5.0, 0.0), "end": (5.0, 0.0)},
        {"date": "d3", "start": (5.0, 0.0), "end": (5.0, 0.0)},
        {"date": "d4", "start": (5.0, 0.0), "end": (0.0, 0.0)},
    ]
    locks = {**{str(index): "d1" for index in range(5)}, **{str(index): "d2" for index in range(5, 8)}}

    planned = optimize_arrival_house_departure_plan(
        accounts,
        daily_anchors=anchors,
        max_stops_per_day=5,
        appointment_dates=locks,
    )

    assert planned.groupby("planned_date").size().to_dict() == {"d1": 5, "d2": 3}
    assert planned["appointment_locked"].all()

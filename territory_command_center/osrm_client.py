from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from pathlib import Path
from typing import Any

import requests


OSRM_TABLE_URL = "https://router.project-osrm.org/table/v1/driving"
METERS_PER_MILE = 1609.344


class OSRMError(RuntimeError):
    pass


def _cache_key(points: list[tuple[float, float]]) -> str:
    stable = [[round(float(lat), 6), round(float(lon), 6)] for lat, lon in points]
    return hashlib.sha256(json.dumps(stable, separators=(",", ":")).encode("utf-8")).hexdigest()


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix="osrm-", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
            handle.write("\n")
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def _validate_meters(raw: Any, size: int) -> list[list[float]]:
    if not isinstance(raw, list) or len(raw) != size or any(not isinstance(row, list) or len(row) != size for row in raw):
        raise OSRMError(f"OSRM returned an invalid {size}x{size} distance matrix")
    matrix: list[list[float]] = []
    for row in raw:
        converted: list[float] = []
        for value in row:
            if value is None:
                raise OSRMError("OSRM returned an unreachable leg; no zero-distance substitution was made")
            number = float(value)
            if not math.isfinite(number) or number < 0:
                raise OSRMError("OSRM returned an invalid distance value")
            converted.append(round(number / METERS_PER_MILE, 3))
        matrix.append(converted)
    return matrix


def get_road_miles_matrix(
    points: list[tuple[float, float]],
    *,
    cache_dir: Path,
    session: Any = requests,
    endpoint: str = OSRM_TABLE_URL,
) -> list[list[float]]:
    """Return a validated traffic-free OSRM matrix in miles.

    Point tuples are explicitly ``(latitude, longitude)``. The OSRM wire format
    is converted to ``longitude,latitude`` at this infrastructure boundary.
    """
    if len(points) < 2:
        raise ValueError("At least two points are required for a road matrix")
    key = _cache_key(points)
    cache_path = cache_dir / f"{key}.json"
    if cache_path.exists():
        try:
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
            return _validate_meters(
                [[float(value) * METERS_PER_MILE for value in row] for row in payload["miles"]],
                len(points),
            )
        except Exception:
            cache_path.unlink(missing_ok=True)

    coordinates = ";".join(f"{float(lon):.6f},{float(lat):.6f}" for lat, lon in points)
    response = session.get(
        f"{endpoint.rstrip('/')}/{coordinates}?annotations=distance",
        timeout=120,
        headers={"User-Agent": "Territory Command Center/1.0"},
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("code") != "Ok":
        raise OSRMError(f"OSRM request failed: {payload}")
    miles = _validate_meters(payload.get("distances"), len(points))
    _atomic_write(cache_path, {"points_lat_lon": points, "miles": miles})
    return miles

from __future__ import annotations

import json
import math
from pathlib import Path


def load_private_anchor(path: Path) -> tuple[tuple[float, float], str] | None:
    """Load an operator-local anchor without embedding its location in source."""
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        latitude = float(payload["latitude"])
        longitude = float(payload["longitude"])
        label = str(payload["label"]).strip()
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid private anchor configuration: {path}") from exc
    if not math.isfinite(latitude) or not math.isfinite(longitude):
        raise ValueError("Private anchor coordinates must be finite")
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise ValueError("Private anchor coordinates are out of range")
    if not label:
        raise ValueError("Private anchor label is required")
    return (latitude, longitude), label

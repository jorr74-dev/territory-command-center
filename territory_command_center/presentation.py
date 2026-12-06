from __future__ import annotations

from html import escape
from typing import Any

import pandas as pd


_FORMULA_PREFIXES = ("=", "+", "-", "@")


def escape_map_text(value: Any) -> str:
    if value is None or pd.isna(value):
        return ""
    return escape(str(value), quote=True)


def _safe_csv_value(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    stripped = value.lstrip()
    if stripped.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def safe_csv_bytes(frame: pd.DataFrame) -> bytes:
    safe = frame.copy()
    for column in safe.select_dtypes(include=["object", "string"]).columns:
        safe[column] = safe[column].map(_safe_csv_value)
    return safe.to_csv(index=False).encode("utf-8-sig")

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Mapping

import pandas as pd


ADDRESS_FIELDS = ("address", "city", "state", "zip")
ACT_ADDRESS_FIELDS = ("act_address", "act_city", "act_state", "act_zip")


def load_geocode_overrides(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    overrides = payload.get("overrides")
    if not isinstance(overrides, dict):
        raise ValueError("Geocode override file must contain an 'overrides' mapping")

    validated: dict[str, dict[str, Any]] = {}
    for account_key, raw in overrides.items():
        if not isinstance(raw, dict):
            raise ValueError(f"Invalid geocode override for {account_key}")
        if isinstance(raw.get("latitude"), bool) or isinstance(raw.get("longitude"), bool):
            raise ValueError(f"Invalid geocode override for {account_key}")
        try:
            latitude = float(raw["latitude"])
            longitude = float(raw["longitude"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Invalid geocode override for {account_key}") from exc
        if not math.isfinite(latitude) or not math.isfinite(longitude):
            raise ValueError(f"Invalid geocode override for {account_key}")
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise ValueError(f"Out-of-range geocode override for {account_key}")
        validated[str(account_key)] = {**raw, "latitude": latitude, "longitude": longitude}
    return validated


def apply_geocode_overrides(
    accounts: pd.DataFrame,
    overrides: Mapping[str, Mapping[str, Any]],
) -> pd.DataFrame:
    """Fill missing canonical coordinates from reviewed local overrides.

    Source coordinates remain authoritative when already present. Optional
    address fields are explicit reviewed corrections to the display address.
    """
    result = accounts.copy()
    if result.empty or not overrides:
        return result

    for index, row in result.iterrows():
        override = overrides.get(str(row.get("account_key")))
        if not override:
            continue
        replace_coordinates = override.get("replace_coordinates") is True
        if replace_coordinates or pd.isna(row.get("latitude")):
            result.at[index, "latitude"] = float(override["latitude"])
        if replace_coordinates or pd.isna(row.get("longitude")):
            result.at[index, "longitude"] = float(override["longitude"])
        for field in (*ADDRESS_FIELDS, *ACT_ADDRESS_FIELDS):
            if field in override:
                result.at[index, field] = str(override[field]).strip()
        contact_id = str(override.get("source_act_contact_id") or "").strip()
        if contact_id:
            if "act_contact_id" not in result.columns:
                result["act_contact_id"] = ""
            result.at[index, "act_contact_id"] = contact_id
    return result

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any, Mapping, Sequence

import pandas as pd


def _text(value: Any) -> str:
    if value is None or pd.isna(value):
        return ""
    return str(value).strip()


def _norm_name(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _text(value).lower().replace("&", " and ")).strip()


def _coords(raw: Mapping[str, Any], label: str) -> tuple[float, float]:
    if isinstance(raw.get("latitude"), bool) or isinstance(raw.get("longitude"), bool):
        raise ValueError(f"Invalid wholesaler coordinates for {label}")
    try:
        latitude = float(raw["latitude"])
        longitude = float(raw["longitude"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Invalid wholesaler coordinates for {label}") from exc
    if not math.isfinite(latitude) or not math.isfinite(longitude):
        raise ValueError(f"Invalid wholesaler coordinates for {label}")
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise ValueError(f"Out-of-range wholesaler coordinates for {label}")
    return latitude, longitude


def load_wholesaler_targets(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    targets = payload.get("targets")
    if not isinstance(targets, list):
        raise ValueError("Wholesaler target file must contain a 'targets' list")

    validated: list[dict[str, Any]] = []
    for index, raw in enumerate(targets):
        if not isinstance(raw, dict):
            raise ValueError(f"Invalid wholesaler target at index {index}")
        name = _text(raw.get("name"))
        if not name:
            raise ValueError(f"Wholesaler target at index {index} is missing a name")
        latitude, longitude = _coords(raw, name)
        territories = raw.get("territories") or []
        if not isinstance(territories, list) or any(not _text(item) for item in territories):
            raise ValueError(f"Wholesaler target {name} has invalid territories")
        buyers = raw.get("buyers") or []
        if not isinstance(buyers, list):
            raise ValueError(f"Wholesaler target {name} has invalid buyers")
        validated.append(
            {
                **raw,
                "name": name,
                "city": _text(raw.get("city")),
                "state": _text(raw.get("state")).upper(),
                "address": _text(raw.get("address")),
                "latitude": latitude,
                "longitude": longitude,
                "territories": [_text(item) for item in territories],
                "buyers": [_text(item) for item in buyers if _text(item)],
                "act_contact_id": _text(raw.get("act_contact_id")),
                "reason": _text(raw.get("reason")) or "Named wholesale house",
                "source": _text(raw.get("source")) or "operator",
                "arizona_region": _text(raw.get("arizona_region")),
            }
        )
    return validated


def _match_account(target: Mapping[str, Any], accounts: pd.DataFrame) -> dict[str, Any] | None:
    if accounts.empty:
        return None
    contact_id = _text(target.get("act_contact_id"))
    if contact_id:
        hits = accounts[accounts["account_key"].astype(str).eq(contact_id)]
        if not hits.empty:
            return hits.iloc[0].to_dict()
    name = _norm_name(target.get("name"))
    city = _text(target.get("city")).upper()
    for row in accounts.to_dict("records"):
        if _norm_name(row.get("account")) != name:
            continue
        if city and _text(row.get("city")).upper() != city:
            continue
        return row
    return None


def build_wholesaler_opportunities(
    targets: Sequence[Mapping[str, Any]],
    accounts: pd.DataFrame,
) -> pd.DataFrame:
    """Build zero-sales wholesale hunt rows from named operator targets.

    Shipping-current matches stay on A/B/C and never publish here.
    This class is not COMP and is not a revenue tier.
    """
    output: list[dict[str, Any]] = []
    for target in targets:
        match = _match_account(target, accounts)
        if match is not None and bool(match.get("is_current")):
            continue
        latitude = float(target["latitude"])
        longitude = float(target["longitude"])
        territories = tuple(target.get("territories") or ())
        configured_key = _text(target.get("act_contact_id"))
        matched_key = _text(match.get("account_key")) if match else configured_key
        if match and _text(match.get("territory")):
            territory = _text(match.get("territory"))
        elif "Southern California" in territories:
            territory = "Southern California"
        elif territories:
            territory = territories[0]
        else:
            territory = ""
        reason = _text(target.get("reason")) or "Named wholesale house"
        if match and matched_key:
            reason = f"{reason.rstrip('. ')}; ACT O MATCH"
        elif configured_key:
            reason = f"{reason.rstrip('. ')}; ACT TARGET"
        slug = re.sub(r"[^a-z0-9]+", "-", _text(target["name"]).lower()).strip("-")
        output.append(
            {
                "account_key": matched_key or f"wholesale:{slug}:{latitude:.5f}:{longitude:.5f}",
                "account": _text(target["name"]),
                "company": _text(target["name"]),
                "address": _text(target.get("address")),
                "city": _text(target.get("city")),
                "state": _text(target.get("state")).upper(),
                "zip": _text(match.get("zip")) if match else "",
                "latitude": latitude,
                "longitude": longitude,
                "territory": territory,
                "territories": territories,
                "record_class": "WHOLESALE",
                "status_code": "WHOLESALE",
                "lifecycle": "Wholesale hunt",
                "is_current": False,
                "current_sales": 0.0,
                "route_eligible": False,
                "buyers": tuple(target.get("buyers") or ()),
                "act_o_match": matched_key,
                "opportunity_reason": reason,
                "source": _text(target.get("source")) or "operator",
                "arizona_region": _text(target.get("arizona_region")),
            }
        )

    columns = [
        "account_key", "account", "company", "address", "city", "state", "zip",
        "latitude", "longitude", "territory", "territories", "record_class",
        "status_code", "lifecycle", "is_current", "current_sales", "route_eligible",
        "buyers", "act_o_match", "opportunity_reason", "source", "arizona_region",
    ]
    return pd.DataFrame(output, columns=columns).sort_values("account").reset_index(drop=True)


_ZONE_PARENTS = {
    "L.A.": "Southern California",
    "San Diego": "Southern California",
    "Phoenix": "Arizona — Statewide",
    "Tucson": "Arizona — Statewide",
}


def _scope_names(row: pd.Series) -> set[str]:
    names: set[str] = set()
    if _text(row.get("territory")):
        names.add(_text(row.get("territory")))
    extra = row.get("territories")
    if isinstance(extra, (list, tuple)):
        names.update(_text(item) for item in extra if _text(item))
    names.update(parent for zone, parent in _ZONE_PARENTS.items() if zone in names)
    return names


def scope_wholesalers(
    frame: pd.DataFrame,
    selected_territory: str,
    selected_arizona_region: str = "All Arizona regions",
) -> pd.DataFrame:
    if frame.empty:
        return frame.copy()
    scoped = frame.copy()
    if selected_territory == "All Territories":
        return scoped
    if selected_territory == "Arizona — Statewide":
        scoped = scoped[scoped["state"].fillna("").astype(str).str.upper().eq("AZ")]
        if selected_arizona_region != "All Arizona regions" and "arizona_region" in scoped.columns:
            scoped = scoped[scoped["arizona_region"].fillna("").astype(str).eq(selected_arizona_region)]
        return scoped.reset_index(drop=True)
    return scoped[scoped.apply(lambda row: selected_territory in _scope_names(row), axis=1)].reset_index(drop=True)

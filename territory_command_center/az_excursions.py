from __future__ import annotations

import os
from typing import Any

import pandas as pd

from territory_command_center.cadence import select_trip_accounts
from territory_command_center.private_identities import IDENTITIES


AZ_ONLY = "AZ_ONLY"
AZ_VEGAS = "AZ_VEGAS"
AZ_NM = "AZ_NM"

HOME_TERRITORIES = {"Phoenix"}

def _home_anchor() -> tuple[float, float]:
    """Operator home base as ``lat,lon`` from TCC_HOME_ANCHOR; defaults to central Phoenix."""
    raw = os.getenv("TCC_HOME_ANCHOR", "").strip()
    if raw:
        try:
            latitude, longitude = (float(part) for part in raw.split(","))
        except ValueError as exc:
            raise ValueError(f"TCC_HOME_ANCHOR must be 'lat,lon': {raw!r}") from exc
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise ValueError(f"TCC_HOME_ANCHOR is out of range: {raw!r}")
        return latitude, longitude
    return (33.4484, -112.0740)


# Name fragment of the single current open Las Vegas account (operator-private; sample default).
VEGAS_OPEN_NAME = (os.getenv("TCC_VEGAS_OPEN_ACCOUNT", "").strip() or str(IDENTITIES["vegas_open_account"])).casefold()
HOME_BASE = _home_anchor()
LAS = (36.0840, -115.1537)
ABQ = (35.0402, -106.6090)

PLANNER_CHOICES = (
    (AZ_ONLY, "Stay fully in Arizona"),
    (AZ_VEGAS, "Arizona + two-day Las Vegas"),
    (AZ_NM, "Arizona + two-day New Mexico"),
)


def planner_choices() -> tuple[tuple[str, str], ...]:
    return PLANNER_CHOICES


def classify_home_week_excursion(title: str, overlay: str = "") -> str:
    """Classify a 2-day AZ home-week excursion without inventing a dedicated OUT week."""
    blob = " ".join(part for part in (title, overlay) if part).upper()
    blob = " ".join(blob.split())
    if not blob:
        return AZ_ONLY
    if "NICA" in blob or "PHILLY" in blob or "PHILA" in blob or "PCA" in blob:
        return AZ_ONLY
    if "AZ/NM" in blob or "ALBUQUERQUE" in blob:
        return AZ_NM
    if "VEGAS" in blob or "AZ/LV" in blob:
        return AZ_VEGAS
    return AZ_ONLY


def excursion_anchors(mode: str) -> dict[str, Any]:
    if mode == AZ_VEGAS:
        return {
            "start": HOME_BASE,
            "end": LAS,
            "start_label": "Home base",
            "end_label": "LAS airport",
            "caption": "Arizona home week + two-day Las Vegas excursion",
        }
    if mode == AZ_NM:
        return {
            "start": HOME_BASE,
            "end": ABQ,
            "start_label": "Home base",
            "end_label": "ABQ airport",
            "caption": "Arizona home week + two-day New Mexico excursion",
        }
    return {
        "start": HOME_BASE,
        "end": HOME_BASE,
        "start_label": "Home base",
        "end_label": "Home base",
        "caption": "Arizona home week",
    }


def split_home_week_capacity(mode: str, stops_per_day: int = 5) -> dict[str, int]:
    if stops_per_day < 1:
        raise ValueError("stops_per_day must be at least 1")
    if mode == AZ_ONLY:
        arizona_days, excursion_days = 4, 0
    elif mode in {AZ_VEGAS, AZ_NM}:
        arizona_days, excursion_days = 2, 2
    else:
        raise ValueError(f"Unknown Arizona home-week mode: {mode}")
    return {
        "field_days": arizona_days + excursion_days,
        "arizona_days": arizona_days,
        "excursion_days": excursion_days,
        "arizona_stops": arizona_days * stops_per_day,
        "excursion_stops": excursion_days * stops_per_day,
    }


def _is_vegas_open_account(value: object) -> bool:
    return VEGAS_OPEN_NAME in str(value or "").casefold()


def _has_vegas_zone(row: pd.Series) -> bool:
    if str(row.get("territory") or "") == "Las Vegas":
        return True
    zones = row.get("route_zones")
    if isinstance(zones, (list, tuple, set)):
        return "Las Vegas" in set(zones)
    return False


def _is_vegas_prospect(row: pd.Series) -> bool:
    if _is_vegas_open_account(row.get("account")):
        return False
    if _has_vegas_zone(row):
        return True
    blob = " ".join(str(row.get(column) or "") for column in ("account", "city", "state", "territory"))
    return "vegas" in blob.casefold() or str(row.get("state") or "").upper() == "NV"


def _tag(rows: pd.DataFrame, leg: str) -> pd.DataFrame:
    tagged = rows.copy()
    if tagged.empty:
        tagged["excursion_leg"] = pd.Series(dtype=str)
        return tagged
    tagged["excursion_leg"] = leg
    return tagged


def plan_arizona_home_week(
    accounts: pd.DataFrame,
    mode: str,
    *,
    stops_per_day: int = 5,
    cycle_index: int = 0,
    opportunity_slots: int = 0,
    required_keys: set[str] | None = None,
) -> dict[str, Any]:
    """Build an AZ home-week roster. Vegas/NM never consume a dedicated OUT week."""
    if mode not in {AZ_ONLY, AZ_VEGAS, AZ_NM}:
        raise ValueError(f"Unknown Arizona home-week mode: {mode}")
    capacity = split_home_week_capacity(mode, stops_per_day=stops_per_day)
    unique = accounts.drop_duplicates("account_key").copy()
    arizona = unique[unique["territory"].isin(HOME_TERRITORIES) & ~unique["account"].map(_is_vegas_open_account)]
    arizona_required = set(required_keys or ()) & set(arizona["account_key"])
    arizona_selected = _tag(
        select_trip_accounts(
            arizona,
            max_stops=max(1, capacity["arizona_stops"]),
            cycle_index=cycle_index,
            required_keys=arizona_required,
            opportunity_slots=0,
        ),
        "Arizona",
    )

    excursion = unique.head(0)
    if mode == AZ_VEGAS:
        crown = unique[unique["account"].map(_is_vegas_open_account)]
        if {"city", "state", "territory"}.issubset(unique.columns):
            prospects = unique[~unique["is_current"].astype(bool) & unique.apply(_is_vegas_prospect, axis=1)]
        else:
            prospects = unique[
                ~unique["is_current"].astype(bool)
                & unique["account"].astype(str).str.contains("vegas", case=False, na=False)
            ]
        vegas_pool = pd.concat([crown, prospects], ignore_index=True).drop_duplicates("account_key")
        locked = set(crown["account_key"]) | (set(required_keys or ()) & set(vegas_pool["account_key"]))
        excursion = _tag(
            select_trip_accounts(
                vegas_pool,
                max_stops=max(1, capacity["excursion_stops"]),
                cycle_index=cycle_index,
                required_keys=locked,
                opportunity_slots=max(int(opportunity_slots), capacity["excursion_stops"] - len(locked)),
            ),
            "Las Vegas",
        )
    elif mode == AZ_NM:
        nm_pool = unique[unique["territory"].eq("New Mexico")]
        excursion = _tag(
            select_trip_accounts(
                nm_pool,
                max_stops=max(1, capacity["excursion_stops"]),
                cycle_index=cycle_index,
                required_keys=required_keys,
                opportunity_slots=opportunity_slots,
            ),
            "New Mexico",
        )

    selected = pd.concat([arizona_selected, excursion], ignore_index=True) if not excursion.empty else arizona_selected
    return {
        "mode": mode,
        "consumes_out_week": False,
        "capacity": capacity,
        "anchors": excursion_anchors(mode),
        "selected": selected.reset_index(drop=True),
    }


def finalize_trip_selection(
    accounts: pd.DataFrame,
    *,
    mode: str,
    days: int,
    stops_per_day: int,
    cycle_index: int,
    opportunity_slots: int,
    required_keys: set[str] | None,
) -> pd.DataFrame:
    """Return the trip roster. Excursion plans are not re-selected by the generic picker."""
    required = set(required_keys or ())
    if mode == AZ_ONLY:
        pool = accounts[accounts["territory"].isin(HOME_TERRITORIES)].copy()
        return select_trip_accounts(
            pool,
            max_stops=max(1, int(days) * int(stops_per_day)),
            cycle_index=int(cycle_index),
            required_keys=required,
            opportunity_slots=int(opportunity_slots),
        )
    plan = plan_arizona_home_week(
        accounts,
        mode,
        stops_per_day=int(stops_per_day),
        cycle_index=int(cycle_index),
        opportunity_slots=int(opportunity_slots),
        required_keys=required,
    )
    selected = plan["selected"].copy()
    missing = required - set(selected["account_key"])
    if missing:
        extra = accounts[accounts["account_key"].isin(missing)].copy()
        if "excursion_leg" not in extra.columns:
            extra["excursion_leg"] = "Arizona"
        if "selection_reason" not in extra.columns:
            extra["selection_reason"] = "Required appointment/manual inclusion"
        selected = pd.concat([selected, extra], ignore_index=True)
    return selected.reset_index(drop=True)

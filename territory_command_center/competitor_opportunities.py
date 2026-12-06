from __future__ import annotations

from difflib import SequenceMatcher
import json
import math
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

import pandas as pd


_REQUIRED_EVIDENCE = {
    "brand",
    "store_name",
    "address",
    "city",
    "state",
    "latitude",
    "longitude",
    "source_id",
    "source_url",
    "observed_at",
}
_NAME_NOISE = {
    "and",
    "az",
    "cigar",
    "cigars",
    "company",
    "emporium",
    "fine",
    "inc",
    "llc",
    "lounge",
    "shop",
    "smoke",
    "store",
    "tobacco",
}
_REGION_ANCHORS = {
    "Phoenix Metro": (33.4484, -112.0740, 85.0),
    "Tucson": (32.2226, -110.9747, 70.0),
    "Prescott / Northern Arizona": (34.5400, -112.4685, 95.0),
}
ALLOWED_EVIDENCE_STATES = frozenset({"AZ", "CA", "CO"})
CALIFORNIA_NORTH_LATITUDE = 35.5


def _text(value: Any) -> str:
    if value is None or pd.isna(value):
        return ""
    return str(value).strip()


def _normalized_words(value: Any, *, drop_noise: bool = False) -> tuple[str, ...]:
    words = re.findall(r"[A-Z0-9]+", _text(value).upper().replace("&", " AND "))
    if drop_noise:
        words = [word for word in words if word.lower() not in _NAME_NOISE]
    return tuple(words)


def _name_similarity(left: Any, right: Any) -> float:
    a = " ".join(_normalized_words(left, drop_noise=True))
    b = " ".join(_normalized_words(right, drop_noise=True))
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def _street_number(value: Any) -> str:
    match = re.search(r"\b\d+\b", _text(value))
    return match.group(0) if match else ""


def _miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 3958.8
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)
    value = (
        math.sin(delta_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2
    )
    return 2 * radius * math.asin(math.sqrt(value))


def classify_arizona_region(latitude: float, longitude: float) -> str:
    distances = {
        name: _miles(latitude, longitude, anchor_lat, anchor_lon)
        for name, (anchor_lat, anchor_lon, _limit) in _REGION_ANCHORS.items()
    }
    name = min(distances, key=distances.get)
    if distances[name] <= _REGION_ANCHORS[name][2]:
        return name
    return "Arizona — Other"


def classify_competitor_territory(state: str, latitude: float, longitude: float) -> tuple[str, str]:
    code = _text(state).upper()
    if code == "AZ":
        return "Arizona", classify_arizona_region(latitude, longitude)
    if code == "CO":
        return "Colorado", "n/a"
    if code == "CA":
        if float(latitude) < CALIFORNIA_NORTH_LATITUDE:
            return "Southern California", "n/a"
        return "Northern California", "n/a"
    raise ValueError(f"Unsupported competitor evidence state: {state!r}")


def _same_store(left: dict[str, Any], right: dict[str, Any]) -> bool:
    distance = _miles(
        float(left["latitude"]),
        float(left["longitude"]),
        float(right["latitude"]),
        float(right["longitude"]),
    )
    if distance > 0.25:
        return False
    same_number = bool(_street_number(left["address"])) and _street_number(left["address"]) == _street_number(right["address"])
    similar_name = _name_similarity(left["store_name"], right["store_name"]) >= 0.55
    return same_number or similar_name


def _cluster_evidence(evidence: pd.DataFrame) -> list[list[dict[str, Any]]]:
    clusters: list[list[dict[str, Any]]] = []
    for row in evidence.to_dict("records"):
        matching_indexes = [
            index
            for index, cluster in enumerate(clusters)
            if any(_same_store(row, member) for member in cluster)
        ]
        if not matching_indexes:
            clusters.append([row])
            continue
        merged = [row]
        for index in reversed(matching_indexes):
            merged.extend(clusters.pop(index))
        clusters.append(merged)
    return clusters


def _account_locations(account: dict[str, Any]) -> list[dict[str, Any]]:
    locations: list[dict[str, Any]] = []
    primary_state = _text(account.get("state")).upper()
    if primary_state in ALLOWED_EVIDENCE_STATES:
        locations.append(
            {
                "address": account.get("address"),
                "city": account.get("city"),
                "latitude": account.get("latitude"),
                "longitude": account.get("longitude"),
            }
        )
    shipping_state = _text(account.get("shipping_state")).upper()
    if shipping_state in ALLOWED_EVIDENCE_STATES:
        locations.append(
            {
                "address": account.get("shipping_address"),
                "city": account.get("shipping_city"),
                "latitude": None,
                "longitude": None,
            }
        )
    return locations


def _account_names(account: dict[str, Any]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(
        value
        for value in (_text(account.get("account")), _text(account.get("company")))
        if value
    ))


def _account_match(cluster: list[dict[str, Any]], account: dict[str, Any]) -> bool:
    locations = _account_locations(account)
    if not locations:
        return False
    account_names = _account_names(account)
    for row in cluster:
        similarity = max((_name_similarity(row["store_name"], name) for name in account_names), default=0.0)
        for location in locations:
            same_number = bool(_street_number(row["address"])) and _street_number(row["address"]) == _street_number(location["address"])
            same_city = _text(row["city"]).upper() == _text(location["city"]).upper()
            try:
                distance = _miles(
                    float(row["latitude"]),
                    float(row["longitude"]),
                    float(location.get("latitude")),
                    float(location.get("longitude")),
                )
            except (TypeError, ValueError):
                distance = math.inf
            if similarity >= 0.55 and ((same_number and same_city) or distance <= 0.20):
                return True
    return False


def _ambiguous_current_identity(cluster: list[dict[str, Any]], account: dict[str, Any]) -> bool:
    locations = _account_locations(account)
    if not locations:
        return False
    return any(
        _text(row["city"]).upper() == _text(location["city"]).upper()
        and max((_name_similarity(row["store_name"], name) for name in _account_names(account)), default=0.0) >= 0.88
        for row in cluster
        for location in locations
    )


def load_competitor_exclusions(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    exclusions = payload.get("exclusions")
    if not isinstance(exclusions, list):
        raise ValueError("Competitor exclusion file must contain an 'exclusions' list")

    validated: list[dict[str, Any]] = []
    for index, raw in enumerate(exclusions):
        if not isinstance(raw, dict):
            raise ValueError(f"Invalid competitor exclusion at index {index}")
        name = _text(raw.get("name"))
        if not name:
            raise ValueError(f"Competitor exclusion at index {index} is missing a name")
        entry = {**raw, "name": name, "city": _text(raw.get("city")), "address": _text(raw.get("address"))}
        if "latitude" in raw or "longitude" in raw:
            if isinstance(raw.get("latitude"), bool) or isinstance(raw.get("longitude"), bool):
                raise ValueError(f"Invalid competitor exclusion coordinates for {name}")
            try:
                latitude = float(raw["latitude"])
                longitude = float(raw["longitude"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"Invalid competitor exclusion coordinates for {name}") from exc
            if not math.isfinite(latitude) or not math.isfinite(longitude):
                raise ValueError(f"Invalid competitor exclusion coordinates for {name}")
            if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
                raise ValueError(f"Out-of-range competitor exclusion coordinates for {name}")
            entry["latitude"] = latitude
            entry["longitude"] = longitude
        validated.append(entry)
    return validated


def _cluster_is_excluded(cluster: list[dict[str, Any]], exclusions: Sequence[Mapping[str, Any]]) -> bool:
    for exclusion in exclusions:
        synthetic = {
            "store_name": exclusion["name"],
            "address": exclusion.get("address", ""),
            "city": exclusion.get("city", ""),
            "latitude": exclusion.get("latitude"),
            "longitude": exclusion.get("longitude"),
        }
        for row in cluster:
            same_city = _text(row["city"]).upper() == _text(synthetic["city"]).upper()
            if not same_city:
                continue
            try:
                if _same_store(row, synthetic):
                    return True
            except (TypeError, ValueError):
                similar_name = _name_similarity(row["store_name"], synthetic["store_name"]) >= 0.55
                same_number = bool(_street_number(row["address"])) and _street_number(row["address"]) == _street_number(synthetic["address"])
                if similar_name and same_number:
                    return True
    return False


def build_competitor_opportunities(
    evidence: pd.DataFrame,
    accounts: pd.DataFrame,
    *,
    minimum_competitors: int = 2,
    exclusions: Sequence[Mapping[str, Any]] | None = None,
) -> pd.DataFrame:
    """Build zero-sales, competitor-backed AZ / CA / CO prospects.

    Current accounts are excluded. Matching ACT-only records remain prospects
    and carry their ACT key as context. Operator-confirmed closed stores never
    publish.
    """
    missing = _REQUIRED_EVIDENCE - set(evidence.columns)
    if missing:
        raise ValueError(f"Competitor evidence is missing required columns: {sorted(missing)}")
    if minimum_competitors < 1:
        raise ValueError("minimum_competitors must be positive")

    scoped = evidence[evidence["state"].fillna("").astype(str).str.upper().isin(ALLOWED_EVIDENCE_STATES)].copy()
    current_rows = accounts[accounts["is_current"].fillna(False).astype(bool)].to_dict("records")
    act_o_rows = accounts[
        ~accounts["is_current"].fillna(False).astype(bool)
        & accounts["status_code"].fillna("").astype(str).eq("O")
    ].to_dict("records")

    output: list[dict[str, Any]] = []
    for cluster in _cluster_evidence(scoped):
        brands = tuple(sorted({_text(row["brand"]) for row in cluster if _text(row["brand"])}))
        if len(brands) < minimum_competitors:
            continue
        if any(_account_match(cluster, account) for account in current_rows):
            continue
        if any(_ambiguous_current_identity(cluster, account) for account in current_rows):
            continue
        if exclusions and _cluster_is_excluded(cluster, exclusions):
            continue

        representative = min(cluster, key=lambda row: (len(_text(row["store_name"])), _text(row["store_name"])))
        act_match = next((row for row in act_o_rows if _account_match(cluster, row)), None)
        latitude = float(representative["latitude"])
        longitude = float(representative["longitude"])
        state = _text(representative["state"]).upper()
        territory, arizona_region = classify_competitor_territory(state, latitude, longitude)
        reason = f"{len(brands)} competing brands found; no Shipping-current match"
        if act_match:
            reason += "; ACT O MATCH"
        confidence = "STRONG" if len(brands) >= 3 else "QUALIFIED"
        source_urls = tuple(sorted({_text(row["source_url"]) for row in cluster if _text(row["source_url"])}))
        evidence_ids = tuple(sorted(f"{_text(row['brand'])}:{_text(row['source_id'])}" for row in cluster))
        output.append(
            {
                "account_key": "competitor:" + re.sub(r"[^a-z0-9]+", "-", _text(representative["store_name"]).lower()).strip("-") + f":{latitude:.5f}:{longitude:.5f}",
                "account": _text(representative["store_name"]),
                "company": _text(representative["store_name"]),
                "address": _text(representative["address"]),
                "city": _text(representative["city"]),
                "state": state,
                "zip": _text(representative.get("zip")),
                "latitude": latitude,
                "longitude": longitude,
                "territory": territory,
                "arizona_region": arizona_region,
                "record_class": "COMP",
                "status_code": "COMP",
                "lifecycle": "Competitor-backed prospect",
                "is_current": False,
                "current_sales": 0.0,
                "route_eligible": True,
                "competitor_count": len(brands),
                "competitor_brands": brands,
                "confidence": confidence,
                "act_o_match": _text(act_match.get("account_key")) if act_match else "",
                "opportunity_reason": reason,
                "source_urls": source_urls,
                "evidence_ids": evidence_ids,
                "last_observed_at": max(_text(row["observed_at"]) for row in cluster),
            }
        )

    columns = [
        "account_key", "account", "company", "address", "city", "state", "zip",
        "latitude", "longitude", "territory", "arizona_region", "record_class",
        "status_code", "lifecycle", "is_current", "current_sales", "route_eligible",
        "competitor_count", "competitor_brands", "confidence", "act_o_match",
        "opportunity_reason", "source_urls", "evidence_ids", "last_observed_at",
    ]
    return pd.DataFrame(output, columns=columns).sort_values(
        ["competitor_count", "account"], ascending=[False, True]
    ).reset_index(drop=True)


def scope_competitors(
    frame: pd.DataFrame,
    selected_territory: str,
    selected_arizona_region: str = "All Arizona regions",
) -> pd.DataFrame:
    """Filter COMP rows by the dashboard Territory selector.

    L.A. and San Diego are route zones, not COMP Territory labels.
    Phoenix and Tucson keep their Arizona-region slices.
    """
    if frame.empty:
        return frame.copy()
    scoped = frame.copy()
    if selected_territory == "All Territories":
        return scoped
    if selected_territory == "Arizona — Statewide":
        scoped = scoped[scoped["territory"].fillna("").astype(str).eq("Arizona")]
        if selected_arizona_region != "All Arizona regions":
            scoped = scoped[scoped["arizona_region"].fillna("").astype(str).eq(selected_arizona_region)]
        return scoped.reset_index(drop=True)
    if selected_territory == "Phoenix":
        return scoped[scoped["arizona_region"].fillna("").astype(str).eq("Phoenix Metro")].reset_index(drop=True)
    if selected_territory == "Tucson":
        return scoped[scoped["arizona_region"].fillna("").astype(str).eq("Tucson")].reset_index(drop=True)
    return scoped[scoped["territory"].fillna("").astype(str).eq(selected_territory)].reset_index(drop=True)

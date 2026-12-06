from __future__ import annotations

from html import unescape
import json
import math
import os
from pathlib import Path
import re
from typing import Any, Callable
from urllib.parse import urlencode
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import pandas as pd


PADRON_FEED_URL = "https://padron.com/wp-content/uploads/ssf-wp-uploads/ssf-data.json"
PADRON_LOCATOR_URL = "https://padron.com/retailer-search/"
FUENTE_FEED_URL = "https://arturofuente.com/wp-content/uploads/ssf-wp-uploads/ssf-data.json"
FUENTE_LOCATOR_URL = "https://arturofuente.com/store-finder/"
ROCKY_LOCATOR_URL = "https://www.rockypatel.com/retailers/"
ALLOWED_SOURCE_HOSTS = {"padron.com", "www.padron.com", "arturofuente.com", "www.arturofuente.com", "www.rockypatel.com"}
MAX_RESPONSE_BYTES = 10 * 1024 * 1024
ALLOWED_EVIDENCE_STATES = frozenset({"AZ", "CA", "CO"})
COMPETITOR_SCOPE = "AZ + CA + CO"
# Floors sit above the last Arizona-only snapshot (Padron 14, Fuente 43, Rocky 38)
# so a CA+CO expansion cannot silently collapse to AZ-only and still publish.
DEFAULT_MINIMUM_SOURCE_COUNTS = {"Padron": 20, "Arturo Fuente": 55, "Rocky Patel": 50}


def _coordinate(value: Any, *, field: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid {field}: {value!r}") from exc
    if not math.isfinite(number):
        raise ValueError(f"Invalid {field}: {value!r}")
    if field == "latitude" and not -90 <= number <= 90:
        raise ValueError(f"Invalid latitude: {value!r}")
    if field == "longitude" and not -180 <= number <= 180:
        raise ValueError(f"Invalid longitude: {value!r}")
    return number


def _parse_superstore_address(value: Any) -> tuple[str, str, str, str] | None:
    text = "  ".join(str(value or "").strip().splitlines())
    state_alt = "|".join(sorted(ALLOWED_EVIDENCE_STATES))
    match = re.match(
        rf"^(.*)\s{{2,}}([^,]+),\s*({state_alt})\s+(\d{{5}}(?:-\d{{4}})?)\s*$",
        text,
        re.IGNORECASE,
    )
    if not match:
        return None
    address = " ".join(match.group(1).split())
    city = " ".join(match.group(2).split())
    return address, city, match.group(3).upper(), match.group(4)


def parse_superstore_payload(
    payload: dict[str, Any],
    *,
    brand: str,
    source_url: str,
    observed_at: str,
) -> list[dict[str, Any]]:
    items = payload.get("item")
    if not isinstance(items, list):
        raise ValueError("Super Store Finder payload must contain an item list")
    output: list[dict[str, Any]] = []
    for row in items:
        if not isinstance(row, dict):
            continue
        parsed = _parse_superstore_address(row.get("address"))
        if not parsed:
            continue
        address, city, state, postal_code = parsed
        source_id = str(row.get("storeId") or "").strip()
        if not source_id:
            raise ValueError(f"{brand} locator row is missing a source ID")
        output.append(
            {
                "brand": brand,
                "store_name": unescape(str(row.get("location") or "")).strip(),
                "address": address,
                "city": city,
                "state": state,
                "zip": postal_code,
                "latitude": _coordinate(row.get("latitude"), field="latitude"),
                "longitude": _coordinate(row.get("longitude"), field="longitude"),
                "source_id": source_id,
                "source_url": source_url,
                "observed_at": observed_at,
            }
        )
    return output


def parse_rocky_payload(
    payload: dict[str, Any],
    *,
    source_url: str,
    observed_at: str,
) -> list[dict[str, Any]]:
    if payload.get("success") is not True or not isinstance(payload.get("response"), list):
        raise ValueError("Rocky Patel locator payload is not a successful response")
    output: list[dict[str, Any]] = []
    for row in payload["response"]:
        if not isinstance(row, dict):
            continue
        state = str(row.get("state") or "").strip().upper()
        if state not in ALLOWED_EVIDENCE_STATES:
            continue
        source_id = str(row.get("id") or "").strip()
        if not source_id:
            raise ValueError("Rocky Patel locator row is missing a source ID")
        address = " ".join(
            part.strip() for part in [str(row.get("address") or ""), str(row.get("address2") or "")] if part.strip()
        )
        output.append(
            {
                "brand": "Rocky Patel",
                "store_name": unescape(str(row.get("name") or "")).strip(),
                "address": address,
                "city": str(row.get("city") or "").strip(),
                "state": state,
                "zip": str(row.get("zip") or "").strip(),
                "latitude": _coordinate(row.get("lat"), field="latitude"),
                "longitude": _coordinate(row.get("lng"), field="longitude"),
                "source_id": source_id,
                "source_url": source_url,
                "observed_at": observed_at,
            }
        )
    return output


COMPETITOR_SEARCH_ANCHORS = (
    ("Phoenix", "AZ", 33.4484, -112.0740),
    ("Tucson", "AZ", 32.2226, -110.9747),
    ("Prescott", "AZ", 34.5400, -112.4685),
    ("Flagstaff", "AZ", 35.1983, -111.6513),
    ("Yuma", "AZ", 32.6927, -114.6277),
    ("Lake Havasu City", "AZ", 34.4839, -114.3225),
    ("San Diego", "CA", 32.7157, -117.1611),
    ("Los Angeles", "CA", 34.0522, -118.2437),
    ("Irvine", "CA", 33.6846, -117.8265),
    ("San Jose", "CA", 37.3382, -121.8863),
    ("Sacramento", "CA", 38.5816, -121.4944),
    ("San Francisco", "CA", 37.7749, -122.4194),
    ("Denver", "CO", 39.7392, -104.9903),
    ("Colorado Springs", "CO", 38.8339, -104.8214),
)


def _validate_source_url(url: str, *, allowed_hosts: set[str] = ALLOWED_SOURCE_HOSTS, label: str = "source URL") -> str:
    parsed = urlsplit(str(url))
    host = (parsed.hostname or "").lower()
    if parsed.scheme.lower() != "https" or host not in allowed_hosts or parsed.username or parsed.password:
        raise ValueError(f"Invalid {label}: HTTPS on an approved first-party host is required")
    return str(url)


class _SafeRedirectHandler(HTTPRedirectHandler):
    def __init__(self, allowed_hosts: set[str]):
        super().__init__()
        self.allowed_hosts = allowed_hosts

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        _validate_source_url(newurl, allowed_hosts=self.allowed_hosts, label="redirect target")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_request(request: Request, *, timeout: int, allowed_hosts: set[str]) -> Any:
    opener = build_opener(_SafeRedirectHandler(allowed_hosts))
    return opener.open(request, timeout=timeout)


def _read_response(response: Any, *, allowed_hosts: set[str], accepted_types: tuple[str, ...]) -> bytes:
    final_url = response.geturl()
    _validate_source_url(final_url, allowed_hosts=allowed_hosts, label="redirect target")
    content_type = str(response.headers.get("Content-Type") or "").lower()
    if content_type and not any(content_type.startswith(value) for value in accepted_types):
        raise ValueError(f"Unexpected locator content type: {content_type}")
    content_length = response.headers.get("Content-Length")
    if content_length and int(content_length) > MAX_RESPONSE_BYTES:
        raise ValueError("Locator response exceeds the maximum allowed size")
    data = response.read(MAX_RESPONSE_BYTES + 1)
    if len(data) > MAX_RESPONSE_BYTES:
        raise ValueError("Locator response exceeds the maximum allowed size")
    return data


def _default_get_text(url: str) -> str:
    _validate_source_url(url)
    request = Request(url, headers={"User-Agent": "Mozilla/5.0 TerritoryCommandCenter/1.0"})
    with _open_request(request, timeout=45, allowed_hosts=ALLOWED_SOURCE_HOSTS) as response:
        data = _read_response(response, allowed_hosts=ALLOWED_SOURCE_HOSTS, accepted_types=("text/html", "text/plain"))
    return data.decode("utf-8", "replace")


def _default_get_json(url: str) -> dict[str, Any]:
    _validate_source_url(url)
    request = Request(url, headers={"User-Agent": "Mozilla/5.0 TerritoryCommandCenter/1.0"})
    with _open_request(request, timeout=45, allowed_hosts=ALLOWED_SOURCE_HOSTS) as response:
        data = _read_response(response, allowed_hosts=ALLOWED_SOURCE_HOSTS, accepted_types=("application/json", "text/json", "text/plain"))
    return json.loads(data.decode("utf-8", "replace"))


def _default_post_form(url: str, payload: dict[str, Any], referer: str) -> dict[str, Any]:
    rocky_hosts = {"www.rockypatel.com"}
    _validate_source_url(url, allowed_hosts=rocky_hosts, label="Rocky Patel ajaxurl")
    _validate_source_url(referer, allowed_hosts=rocky_hosts, label="Rocky Patel referer")
    request = Request(
        url,
        data=urlencode(payload).encode("utf-8"),
        headers={
            "User-Agent": "Mozilla/5.0 TerritoryCommandCenter/1.0",
            "Referer": referer,
            "X-Requested-With": "XMLHttpRequest",
        },
    )
    with _open_request(request, timeout=60, allowed_hosts=rocky_hosts) as response:
        data = _read_response(response, allowed_hosts=rocky_hosts, accepted_types=("application/json", "text/json", "text/plain"))
    return json.loads(data.decode("utf-8", "replace"))


def _rocky_config(page: str) -> dict[str, Any]:
    match = re.search(r"(?:var\s+)?slplus\s*=\s*", page)
    if not match:
        raise ValueError("Rocky Patel locator configuration was not found")
    config, _end = json.JSONDecoder().raw_decode(page[match.end():])
    if not isinstance(config, dict) or not config.get("ajaxurl") or not config.get("nonce"):
        raise ValueError("Rocky Patel locator configuration is incomplete")
    _validate_source_url(str(config["ajaxurl"]), allowed_hosts={"www.rockypatel.com"}, label="Rocky Patel ajaxurl")
    return config


def _write_cache(path: Path, evidence: pd.DataFrame, metadata: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    payload = {"metadata": metadata, "evidence": evidence.to_dict("records")}
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


def load_competitor_cache(path: Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    if not path.exists():
        return pd.DataFrame(), {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("metadata"), dict) or not isinstance(payload.get("evidence"), list):
        raise ValueError("Competitor cache has an invalid schema")
    return pd.DataFrame(payload["evidence"]), payload["metadata"]


def refresh_competitor_evidence(
    cache_path: Path,
    *,
    observed_at: str,
    get_json: Callable[[str], dict[str, Any]] = _default_get_json,
    get_text: Callable[[str], str] = _default_get_text,
    post_form: Callable[[str, dict[str, Any], str], dict[str, Any]] = _default_post_form,
    minimum_source_counts: dict[str, int] | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    rows.extend(
        parse_superstore_payload(
            get_json(PADRON_FEED_URL),
            brand="Padron",
            source_url=PADRON_LOCATOR_URL,
            observed_at=observed_at,
        )
    )
    rows.extend(
        parse_superstore_payload(
            get_json(FUENTE_FEED_URL),
            brand="Arturo Fuente",
            source_url=FUENTE_LOCATOR_URL,
            observed_at=observed_at,
        )
    )

    config = _rocky_config(get_text(ROCKY_LOCATOR_URL))
    for label, state, latitude, longitude in COMPETITOR_SEARCH_ANCHORS:
        payload = {
            "action": "csl_ajax_search",
            "address": f"{label}, {state}",
            "formdata": "",
            "lat": str(latitude),
            "lng": str(longitude),
            "radius": "120",
            "nonce": config["nonce"],
            "options": json.dumps(config.get("options", {})),
        }
        rows.extend(
            parse_rocky_payload(
                post_form(str(config["ajaxurl"]), payload, ROCKY_LOCATOR_URL),
                source_url=ROCKY_LOCATOR_URL,
                observed_at=observed_at,
            )
        )

    evidence = pd.DataFrame(rows)
    if not evidence.empty:
        evidence = evidence.drop_duplicates(["brand", "source_id"], keep="last").sort_values(
            ["brand", "store_name", "source_id"]
        ).reset_index(drop=True)
    counts = evidence["brand"].value_counts().to_dict() if not evidence.empty else {}
    required_counts = minimum_source_counts or DEFAULT_MINIMUM_SOURCE_COUNTS
    completeness_failures = [
        f"{brand} {int(counts.get(brand, 0))} < {int(required)}"
        for brand, required in required_counts.items()
        if int(counts.get(brand, 0)) < int(required)
    ]
    if cache_path.exists():
        try:
            _previous_evidence, previous_metadata = load_competitor_cache(cache_path)
            previous_counts = previous_metadata.get("source_counts", {})
            completeness_failures.extend(
                f"{brand} collapsed from {int(previous)} to {int(counts.get(brand, 0))}"
                for brand, previous in previous_counts.items()
                if int(previous) > 0 and int(counts.get(brand, 0)) < math.ceil(int(previous) * 0.5)
            )
        except (OSError, ValueError, json.JSONDecodeError):
            pass
    if completeness_failures:
        raise ValueError("Competitor source completeness check failed: " + "; ".join(dict.fromkeys(completeness_failures)))
    metadata = {
        "observed_at": observed_at,
        "scope": COMPETITOR_SCOPE,
        "source_counts": {brand: int(counts.get(brand, 0)) for brand in ("Padron", "Arturo Fuente", "Rocky Patel")},
        "evidence_count": int(len(evidence)),
        "source_urls": [PADRON_LOCATOR_URL, FUENTE_LOCATOR_URL, ROCKY_LOCATOR_URL],
    }
    _write_cache(cache_path, evidence, metadata)
    return evidence, metadata


refresh_arizona_evidence = refresh_competitor_evidence

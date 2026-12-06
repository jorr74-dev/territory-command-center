from __future__ import annotations

from collections import defaultdict
import re
from typing import Any

import pandas as pd

from territory_command_center.private_identities import IDENTITIES
from territory_command_center.sales_history import history_path, normalize_account, supplemental_current_rows


SOUTHERN_CALIFORNIA_ZONES = {"L.A.", "San Diego"}
# Account-specific identities are operator-private (see private_identities.py); defaults are fictional samples.
COLORADO_CHAIN_SATELLITE_IDS = set(IDENTITIES["colorado_chain_satellite_ids"])
ARIZONA_PARENT_ORDER_SATELLITE_IDS = set(IDENTITIES["arizona_parent_order_satellite_ids"])
PARENT_ORDER_ACTION = str(IDENTITIES["parent_order_action"])
CONFIRMED_CHAIN_SATELLITE_IDS = COLORADO_CHAIN_SATELLITE_IDS | ARIZONA_PARENT_ORDER_SATELLITE_IDS
SATELLITE_STATUS_RE = re.compile(
    r"^(?P<tier>A|B|C)\s+SATELLITE\s*\|\s*ORDERS\s+(?P<day>MONDAY|TUESDAY|WEDNESDAY|THURSDAY|FRIDAY)$",
    re.IGNORECASE,
)


def _satellite_status(value: Any) -> tuple[str, str] | None:
    match = SATELLITE_STATUS_RE.fullmatch(_text(value))
    if not match:
        return None
    return match.group("tier").upper(), match.group("day").upper()


def _confirmed_satellite(key: str, act_status: Any) -> tuple[str, str] | None:
    if key not in CONFIRMED_CHAIN_SATELLITE_IDS:
        return None
    parsed = _satellite_status(act_status)
    if parsed:
        tier, order_day = parsed
        return tier, f"CALL {order_day} — ORDER DAY"
    if key in ARIZONA_PARENT_ORDER_SATELLITE_IDS:
        return "A", PARENT_ORDER_ACTION
    return None


def _excluded_account_norms(history: pd.DataFrame) -> set[str]:
    if history.empty or "included_in_provisional_total" not in history.columns:
        return set()
    names = history.loc[history["included_in_provisional_total"].eq("NO"), "account"]
    return {normalize_account(value) for value in names}


def _is_excluded_identity(name: str, excluded_norms: set[str]) -> bool:
    needle = normalize_account(name)
    if not needle:
        return False
    if needle in excluded_norms:
        return True
    return any(needle in excluded or excluded in needle for excluded in excluded_norms if min(len(needle), len(excluded)) >= 10)


def _text(value: Any) -> str:
    if value is None or pd.isna(value):
        return ""
    return str(value).strip()


def _postal_code(value: Any) -> str:
    text = _text(value)
    if re.fullmatch(r"\d+\.0+", text):
        return text.split(".", 1)[0]
    return text


def _number(value: Any) -> float:
    try:
        if value is None or pd.isna(value) or _text(value) == "":
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _normalize_name(value: Any) -> str:
    return " ".join(_text(value).upper().split())


def _management_territory(route_zones: tuple[str, ...]) -> str:
    zones = set(route_zones)
    if zones & SOUTHERN_CALIFORNIA_ZONES:
        return "Southern California"
    if len(route_zones) == 1:
        return route_zones[0]
    if route_zones:
        return " + ".join(route_zones)
    return "Ungrouped / Other"


def _address_fields(contact: dict[str, Any]) -> dict[str, Any]:
    address = contact.get("businessAddress") or {}
    return {
        "address": _text(address.get("line1")),
        "city": _text(address.get("city")),
        "state": _text(address.get("state")).upper(),
        "zip": _postal_code(address.get("postalCode")),
        "latitude": _number(address.get("latitude")) or None,
        "longitude": _number(address.get("longitude")) or None,
    }


def _history_fields(history_row: dict[str, Any], *, fallback_tier: str, fallback_sales: float) -> dict[str, Any]:
    if not history_row:
        return {
            "is_supplemental": False,
            "sales_2024": 0.0, "tier_2024": "UNKNOWN",
            "sales_2025": 0.0, "tier_2025": "UNKNOWN",
            "sales_2026_ytd": fallback_sales, "tier_2026_ytd": fallback_tier,
            "projected_sales_2026": fallback_sales, "projected_tier_2026": fallback_tier,
            "pct_of_2025_attained": None, "projected_vs_2025_pct": None,
            "trend": "", "recommended_action": "", "historical_protection": False,
            "scope_class": "", "account_status": "", "status_reason": "", "history_2024_2025": "",
            "source_type": "", "evidence_source": "", "analysis_in_scope": False,
            "tier_path": f"UNKNOWN → UNKNOWN → {fallback_tier} → {fallback_tier}",
        }
    unknown_prior = _text(history_row.get("history_2024_2025")).upper().startswith("UNKNOWN")
    tier_2024 = "UNKNOWN" if unknown_prior else (_text(history_row.get("tier_2024")) or "UNKNOWN")
    tier_2025 = "UNKNOWN" if unknown_prior else (_text(history_row.get("tier_2025")) or "UNKNOWN")
    return {
        "is_supplemental": False,
        "sales_2024": _number(history_row.get("sales_2024")), "tier_2024": tier_2024,
        "sales_2025": _number(history_row.get("sales_2025")), "tier_2025": tier_2025,
        "sales_2026_ytd": _number(history_row.get("sales_2026_ytd")),
        "tier_2026_ytd": _text(history_row.get("tier_2026_ytd")) or "NO SALES",
        "projected_sales_2026": _number(history_row.get("straight_line_2026_projection")),
        "projected_tier_2026": _text(history_row.get("projected_tier_2026")) or fallback_tier,
        "pct_of_2025_attained": history_row.get("pct_of_2025_attained"),
        "projected_vs_2025_pct": history_row.get("projected_vs_2025_pct"),
        "trend": _text(history_row.get("trend")),
        "recommended_action": _text(history_row.get("recommended_action")),
        "scope_class": _text(history_row.get("scope_class")),
        "account_status": _text(history_row.get("account_status")),
        "status_reason": _text(history_row.get("status_reason")),
        "history_2024_2025": _text(history_row.get("history_2024_2025")),
        "source_type": _text(history_row.get("source_type")),
        "evidence_source": _text(history_row.get("evidence_source")),
        "analysis_in_scope": _text(history_row.get("included_in_provisional_total")) == "YES",
        "historical_protection": tier_2024 in {"A", "B"} or tier_2025 in {"A", "B"},
        "tier_path": history_path(pd.Series(history_row)),
    }


def _reject_ambiguous_name_allocation(
    master_rows: dict[str, dict[str, Any]],
    lookup: dict[str, Any],
    normalize: Any,
    source: str,
) -> None:
    """Fail closed when one name-keyed amount would be allocated to several current-account keys."""
    keys_by_name: dict[str, list[str]] = defaultdict(list)
    for key, row in master_rows.items():
        name = normalize(_text(row.get("Office Account")))
        if name and name in lookup:
            keys_by_name[name].append(key)
    for name, keys in keys_by_name.items():
        if len(keys) > 1:
            raise ValueError(f"Ambiguous {source} allocation for account {name!r}: shared by keys {sorted(keys)}")


def build_canonical_accounts(
    master: pd.DataFrame,
    ledger: pd.DataFrame,
    group_contacts: dict[str, list[dict[str, Any]]],
    sales_history: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Build one row per ACT contact/current Jimmy account.

    Shipping controls base membership. The canonical multi-year analysis replaces
    stale ledger money/tiering and contributes explicitly confirmed supplemental
    Jimmy accounts. ACT groups remain geographic enrichment only.
    """
    history = sales_history if sales_history is not None else pd.DataFrame()
    history_by_account = {normalize_account(row.get("account")): row for row in history.to_dict("records")}
    excluded_norms = _excluded_account_norms(history)

    master_rows: dict[str, dict[str, Any]] = {}
    for row in master.to_dict("records"):
        contact_id = _text(row.get("ACT Contact ID"))
        key = contact_id or f"shipping:{_normalize_name(row.get('Office Account'))}"
        if key in master_rows:
            raise ValueError(f"Duplicate current-account key: {key}")
        master_rows[key] = row

    ledger_by_account = {_normalize_name(row.get("Account")): row for row in ledger.to_dict("records")}
    _reject_ambiguous_name_allocation(master_rows, ledger_by_account, _normalize_name, "ledger")
    _reject_ambiguous_name_allocation(master_rows, history_by_account, normalize_account, "sales history")
    contacts: dict[str, dict[str, Any]] = {}
    zones_by_id: dict[str, set[str]] = defaultdict(set)
    for zone, rows in group_contacts.items():
        for contact in rows:
            contact_id = _text(contact.get("id"))
            if not contact_id:
                continue
            contacts.setdefault(contact_id, contact)
            zones_by_id[contact_id].add(zone)

    all_keys = list(master_rows)
    all_keys.extend(key for key in contacts if key not in master_rows)
    output: list[dict[str, Any]] = []
    for key in all_keys:
        current = master_rows.get(key)
        contact = contacts.get(key, {})
        route_zones = tuple(sorted(zones_by_id.get(key, set())))
        if current:
            account_name = _text(current.get("Office Account"))
            ledger_row = ledger_by_account.get(_normalize_name(account_name), {})
            history_row = history_by_account.get(normalize_account(account_name), {})
            fallback_tier = _text(ledger_row.get("Current Tier")) or _text(current.get("Recommended Tier")) or "NO SALES"
            fallback_sales = _number(ledger_row.get("Running Total")) if _text(ledger_row.get("Running Total")) else _number(current.get("YTD Sales"))
            history_values = _history_fields(history_row, fallback_tier=fallback_tier, fallback_sales=fallback_sales)
            sales = history_values["sales_2026_ytd"] if history_row else fallback_sales
            tier = history_values["projected_tier_2026"] if history_row else fallback_tier
            if tier not in {"A", "B", "C", "NO SALES"}:
                tier = "NO SALES"
            contact_address = _address_fields(contact)
            output.append({
                "account_key": key, "account": account_name,
                "company": _text(current.get("ACT Company")) or _text(contact.get("company")) or account_name,
                "territory": _management_territory(route_zones), "route_zones": route_zones,
                "is_flex": len(route_zones) > 1, "status_code": tier, "lifecycle": "Current",
                "act_status": _text(contact.get("idStatus")) or _text(current.get("ACT ID/Status")),
                "is_current": True, "current_sales": sales,
                "route_eligible": _text(current.get("Route Eligible")).upper() == "YES",
                "account_role": _text(current.get("Account Role")), "match_status": _text(current.get("Match Status")),
                "shipping_address": _text(current.get("Office Address")), "shipping_city": _text(current.get("Office City")),
                "shipping_state": _text(current.get("Office State")).upper(), "shipping_zip": _postal_code(current.get("Office ZIP")),
                "act_address": _text(current.get("ACT Address")) or contact_address["address"],
                "act_city": _text(current.get("ACT City")) or contact_address["city"],
                "act_state": _text(current.get("ACT State")).upper() or contact_address["state"],
                "act_zip": _postal_code(current.get("ACT ZIP")) or _postal_code(contact_address["zip"]),
                "address": _text(current.get("ACT Address")) or contact_address["address"] or _text(current.get("Office Address")),
                "city": _text(current.get("ACT City")) or contact_address["city"] or _text(current.get("Office City")),
                "state": _text(current.get("ACT State")).upper() or contact_address["state"] or _text(current.get("Office State")).upper(),
                "zip": _postal_code(current.get("ACT ZIP")) or _postal_code(contact_address["zip"]) or _postal_code(current.get("Office ZIP")),
                "latitude": _number(current.get("Latitude")) or contact_address["latitude"],
                "longitude": _number(current.get("Longitude")) or contact_address["longitude"],
                **history_values,
            })
        else:
            fields = _address_fields(contact)
            act_status = _text(contact.get("idStatus"))
            satellite = _confirmed_satellite(key, act_status)
            if satellite:
                tier, recommended_action = satellite
                output.append({
                    "account_key": key,
                    "account": _text(contact.get("company")) or _text(contact.get("fullName")) or key,
                    "company": _text(contact.get("company")) or _text(contact.get("fullName")) or key,
                    "territory": _management_territory(route_zones), "route_zones": route_zones,
                    "is_flex": len(route_zones) > 1, "status_code": tier,
                    "lifecycle": "Current — chain satellite", "act_status": act_status,
                    "is_current": True, "current_sales": 0.0, "route_eligible": True,
                    "account_role": "Chain satellite — parent sales non-additive",
                    "match_status": "USER_CONFIRMED_SATELLITE",
                    "shipping_address": "", "shipping_city": "", "shipping_state": "", "shipping_zip": "",
                    "act_address": fields["address"], "act_city": fields["city"],
                    "act_state": fields["state"], "act_zip": fields["zip"], **fields,
                    "is_supplemental": False, "sales_2024": 0.0, "tier_2024": "UNKNOWN",
                    "sales_2025": 0.0, "tier_2025": "UNKNOWN", "sales_2026_ytd": 0.0,
                    "tier_2026_ytd": tier, "projected_sales_2026": 0.0, "projected_tier_2026": tier,
                    "pct_of_2025_attained": None, "projected_vs_2025_pct": None,
                    "trend": "PARENT-ACCOUNT SATELLITE",
                    "recommended_action": recommended_action,
                    "historical_protection": tier in {"A", "B"},
                    "tier_path": f"UNKNOWN → UNKNOWN → {tier} (PARENT) → {tier} (PARENT)",
                    "scope_class": "CONFIRMED CHAIN SATELLITE", "account_status": act_status,
                    "status_reason": "Tier inherited from parent account; sales remain on parent only.",
                    "history_2024_2025": "UNKNOWN — PARENT ACCOUNT", "source_type": "ACT GROUP",
                    "evidence_source": "ACT ID/Status", "analysis_in_scope": False,
                })
                continue
            account_name = _text(contact.get("company")) or _text(contact.get("fullName")) or key
            if _is_excluded_identity(account_name, excluded_norms):
                continue
            output.append({
                "account_key": key,
                "account": account_name,
                "company": _text(contact.get("company")) or _text(contact.get("fullName")) or key,
                "territory": _management_territory(route_zones), "route_zones": route_zones,
                "is_flex": len(route_zones) > 1, "status_code": "O", "lifecycle": "Opportunity",
                "act_status": act_status, "is_current": False, "current_sales": 0.0,
                "route_eligible": False, "account_role": "ACT-only opportunity", "match_status": "ACT_ONLY",
                "shipping_address": "", "shipping_city": "", "shipping_state": "", "shipping_zip": "",
                "act_address": fields["address"], "act_city": fields["city"], "act_state": fields["state"], "act_zip": fields["zip"],
                **fields,
                "is_supplemental": False, "sales_2024": 0.0, "tier_2024": "UNKNOWN",
                "sales_2025": 0.0, "tier_2025": "UNKNOWN", "sales_2026_ytd": 0.0,
                "tier_2026_ytd": "O", "projected_sales_2026": 0.0, "projected_tier_2026": "O",
                "pct_of_2025_attained": None, "projected_vs_2025_pct": None,
                "trend": "ACT-ONLY OPPORTUNITY", "recommended_action": "REVIEW OPPORTUNITY",
                "historical_protection": False, "tier_path": "O",
                "scope_class": "ACT ONLY", "account_status": "", "status_reason": "",
                "history_2024_2025": "", "source_type": "ACT GROUP", "evidence_source": "ACT",
                "analysis_in_scope": False,
            })

    existing_keys = {row["account_key"] for row in output}
    for history_row in supplemental_current_rows(history).to_dict("records"):
        account_name = _text(history_row.get("account"))
        key = f"supplemental:{normalize_account(account_name)}"
        if key in existing_keys:
            raise ValueError(f"Duplicate supplemental account key: {key}")
        tier = _text(history_row.get("projected_tier_2026")) or "NO SALES"
        sales = _number(history_row.get("sales_2026_ytd"))
        values = _history_fields(history_row, fallback_tier=tier, fallback_sales=sales)
        values["is_supplemental"] = True
        output.append({
            "account_key": key, "account": account_name, "company": account_name,
            "territory": "Ungrouped / Other", "route_zones": tuple(), "is_flex": False,
            "status_code": tier, "lifecycle": "Current — confirmed supplemental",
            "act_status": _text(history_row.get("account_status")), "is_current": True, "current_sales": sales,
            "route_eligible": False, "account_role": "Confirmed Jimmy account — outside current Shipping master",
            "match_status": "SUPPLEMENTAL_CONFIRMED",
            "shipping_address": "", "shipping_city": "", "shipping_state": _text(history_row.get("state")).upper(), "shipping_zip": "",
            "act_address": "", "act_city": "", "act_state": "", "act_zip": "",
            "address": "", "city": "", "state": _text(history_row.get("state")).upper(), "zip": "", "latitude": None, "longitude": None,
            **values,
        })
        existing_keys.add(key)

    columns = [
        "account_key", "account", "company", "territory", "route_zones", "is_flex",
        "status_code", "lifecycle", "act_status", "is_current", "current_sales",
        "route_eligible", "account_role", "match_status",
        "shipping_address", "shipping_city", "shipping_state", "shipping_zip",
        "act_address", "act_city", "act_state", "act_zip",
        "address", "city", "state", "zip", "latitude", "longitude",
        "is_supplemental", "sales_2024", "tier_2024", "sales_2025", "tier_2025",
        "sales_2026_ytd", "tier_2026_ytd", "projected_sales_2026", "projected_tier_2026",
        "pct_of_2025_attained", "projected_vs_2025_pct", "trend", "recommended_action",
        "historical_protection", "tier_path",
        "scope_class", "account_status", "status_reason", "history_2024_2025",
        "source_type", "evidence_source", "analysis_in_scope",
    ]
    return pd.DataFrame(output, columns=columns)


LIVE_LEDGER_TIERS = {"A", "B", "C"}


def apply_live_ledger_tiers(accounts: pd.DataFrame, ledger: pd.DataFrame) -> pd.DataFrame:
    """Make the live ledger ``Current Tier`` authoritative for every matched current account.

    The operator's ledger (rebuilt daily) is the tier authority; TCC/MCC
    snapshot status codes and pace projections are stale for tiers. Matching reuses
    the canonical normalized-name keys. Confirmed chain satellites keep their
    parent-inherited tier (parent-order satellites = A), ACT-only O rows stay O, and a ledger row
    with no positive running total never promotes an account out of NO SALES.
    """
    if accounts.empty or ledger is None or ledger.empty or "Current Tier" not in ledger.columns:
        return accounts
    by_name: dict[str, tuple[str, float]] = {}
    for row in ledger.to_dict("records"):
        tier = _text(row.get("Current Tier")).upper()
        if tier not in LIVE_LEDGER_TIERS:
            continue
        total = _number(row.get("Running Total"))
        for norm in {_normalize_name(row.get("Account")), normalize_account(row.get("Account"))}:
            if norm:
                by_name[norm] = (tier, total)
    out = accounts.copy()
    if "ledger_tier" not in out.columns:
        out["ledger_tier"] = ""
    for idx, row in out.iterrows():
        if not bool(row.get("is_current")) or _text(row.get("match_status")) == "USER_CONFIRMED_SATELLITE":
            continue
        if _text(row.get("status_code")) == "O":
            continue
        hit = None
        for value in (row.get("account"), row.get("company")):
            for norm in (_normalize_name(value), normalize_account(value)):
                if norm in by_name:
                    hit = by_name[norm]
                    break
            if hit:
                break
        if not hit:
            continue
        tier, total = hit
        if total <= 0:
            continue
        out.at[idx, "status_code"] = tier
        out.at[idx, "ledger_tier"] = tier
    return out

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd


ZONE_ROOT_NAMES = {
    "Phoenix": "Phoenix",
    "Tucson": "Tucson",
    "Colorado": "Colorado",
    "New Mexico": "New Mexico",
    "Northern California": "Northern California",
    "L.A.": "L.A.",
    "San Diego": "San Diego",
    # Exact ACT root name. Do not bind the empty West Coast child named "las vegas".
    "Las Vegas": "LAS VEGAS",
}
LEAF_ONLY_ZONES = {"L.A.", "San Diego"}


class SourceDataError(RuntimeError):
    pass


def _descendants(root_id: str, groups: list[dict[str, Any]]) -> tuple[str, ...]:
    ordered = [root_id]
    seen = {root_id}
    changed = True
    while changed:
        changed = False
        for group in groups:
            group_id = str(group.get("id") or "").strip()
            parent_id = str(group.get("parentID") or "").strip()
            if group_id and group_id not in seen and parent_id in seen:
                ordered.append(group_id)
                seen.add(group_id)
                changed = True
    return tuple(ordered)


def resolve_zone_group_ids(groups: list[dict[str, Any]]) -> dict[str, tuple[str, ...]]:
    """Resolve configured operational zones to exact ACT group IDs."""
    ids_by_name: dict[str, str] = {}
    for group in groups:
        name = str(group.get("name") or "").strip()
        group_id = str(group.get("id") or "").strip()
        if name and group_id and name not in ids_by_name:
            ids_by_name[name] = group_id
    resolved: dict[str, tuple[str, ...]] = {}
    for zone, name in ZONE_ROOT_NAMES.items():
        root_id = ids_by_name.get(name)
        if not root_id:
            continue
        resolved[zone] = (root_id,) if zone in LEAF_ONLY_ZONES else _descendants(root_id, groups)
    if not resolved:
        raise SourceDataError("No configured ACT territory groups were found")
    return resolved


def load_territory_master(master_path: Path) -> pd.DataFrame:
    try:
        master = pd.read_excel(master_path, sheet_name="Master Accounts")
    except Exception as exc:
        raise SourceDataError(f"Could not load territory master {master_path}: {exc}") from exc
    required_master = {"Office Account", "ACT Contact ID", "YTD Sales"}
    if not required_master.issubset(master.columns):
        raise SourceDataError(f"Territory master missing columns: {sorted(required_master - set(master.columns))}")
    return master


def load_master_and_ledger(master_path: Path, ledger_path: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    master = load_territory_master(master_path)
    try:
        ledger = pd.read_excel(ledger_path, sheet_name="Accounts")
    except Exception as exc:
        raise SourceDataError(f"Could not load sales ledger {ledger_path}: {exc}") from exc

    required_ledger = {"Account", "Running Total", "Current Tier"}
    if not required_ledger.issubset(ledger.columns):
        raise SourceDataError(f"Sales ledger missing columns: {sorted(required_ledger - set(ledger.columns))}")
    return master, ledger


def load_cached_group_contacts(cache_dir: Path) -> dict[str, list[dict[str, Any]]]:
    """Load per-zone ACT snapshots and deduplicate contacts within each zone."""
    if not cache_dir.exists():
        raise SourceDataError(f"ACT group cache does not exist: {cache_dir}")
    output: dict[str, list[dict[str, Any]]] = {}
    for path in sorted(cache_dir.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise SourceDataError(f"Invalid ACT group cache {path}: {exc}") from exc
        if not isinstance(payload, dict):
            continue
        zone = str(payload.get("zone") or path.stem).strip()
        contacts = payload.get("contacts")
        if not zone or not isinstance(contacts, list):
            continue
        deduped: list[dict[str, Any]] = []
        seen: set[str] = set()
        for contact in contacts:
            if not isinstance(contact, dict):
                continue
            contact_id = str(contact.get("id") or "").strip()
            if not contact_id or contact_id in seen:
                continue
            seen.add(contact_id)
            deduped.append(contact)
        output[zone] = deduped
    if not output:
        raise SourceDataError(f"No ACT group snapshots found in {cache_dir}")
    return output

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

import requests

from .sources import SourceDataError, resolve_zone_group_ids


def load_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def authorize(
    values: dict[str, str],
    *,
    base_url: str,
    session: Any = requests,
) -> tuple[str, str]:
    username = values.get("ACT_USERNAME", "").strip()
    password = values.get("ACT_PASSWORD", "").strip()
    database = values.get("ACT_DATABASE", "DEMO01").strip() or "DEMO01"
    if not username or not password:
        raise SourceDataError("ACT_USERNAME and ACT_PASSWORD are required in the Hermes .env")
    response = session.get(
        f"{base_url.rstrip('/')}/authorize",
        auth=(username, password),
        headers={"Act-Database-Name": database},
        timeout=45,
    )
    response.raise_for_status()
    try:
        payload = response.json()
    except (TypeError, ValueError):
        payload = response.text
    if isinstance(payload, dict):
        token = payload.get("token") or payload.get("access_token")
        if not token and payload:
            token = next(iter(payload.values()))
    else:
        token = payload
    token = str(token or "").strip().strip('"')
    if not token:
        raise SourceDataError("ACT authorization returned no token")
    return token, database


def _response_rows(payload: Any) -> list[dict[str, Any]]:
    """Accept a JSON list of records or a ``{"value": [...]}`` envelope; reject anything else."""
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict) and isinstance(payload.get("value"), list):
        rows = payload["value"]
    else:
        raise SourceDataError(f"ACT returned an unrecognized payload shape: {type(payload).__name__}")
    for row in rows:
        if not isinstance(row, dict):
            raise SourceDataError(f"ACT returned a non-object record: {type(row).__name__}")
    return rows


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.stem + "-", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def refresh_zone_cache(
    *,
    groups: list[dict[str, Any]],
    cache_dir: Path,
    token: str,
    database: str,
    base_url: str,
    session: Any = requests,
    refreshed_at: str,
    page_size: int = 5000,
) -> dict[str, int]:
    """Fetch configured ACT group contacts with GET requests only."""
    zone_group_ids = resolve_zone_group_ids(groups)
    headers = {
        "Authorization": f"Bearer {token}",
        "Act-Database-Name": database,
    }
    counts: dict[str, int] = {}
    pending: list[tuple[Path, dict[str, Any]]] = []
    for zone, group_ids in zone_group_ids.items():
        contacts: list[dict[str, Any]] = []
        seen: set[str] = set()
        for group_id in group_ids:
            skip = 0
            pages = 0
            while True:
                response = session.get(
                    f"{base_url.rstrip('/')}/api/groups/{group_id}/contacts?$top={page_size}&$skip={skip}",
                    headers=headers,
                    timeout=90,
                )
                response.raise_for_status()
                batch = _response_rows(response.json())
                for contact in batch:
                    contact_id = str(contact.get("id") or "").strip()
                    if not contact_id or contact_id in seen:
                        continue
                    seen.add(contact_id)
                    contacts.append(contact)
                pages += 1
                if len(batch) < page_size:
                    break
                if pages >= 100:
                    raise SourceDataError(f"ACT group pagination exceeded safety limit for {group_id}")
                skip += page_size
        payload = {
            "zone": zone,
            "refreshed_at": refreshed_at,
            "source_group_ids": list(group_ids),
            "contacts": contacts,
        }
        pending.append((cache_dir / f"{zone}.json", payload))
        counts[zone] = len(contacts)
    # Write only after every zone fetched and validated; each file is replaced atomically.
    for path, payload in pending:
        _atomic_json(path, payload)
    return counts


def refresh_task_cache(
    *,
    cache_path: Path,
    token: str,
    database: str,
    base_url: str,
    owner_id: str,
    start_utc: str,
    end_utc: str,
    refreshed_at: str,
    session: Any = requests,
    page_size: int = 1000,
) -> int:
    """Fetch one ACT owner's scheduled tasks with GET requests only."""
    headers = {
        "Authorization": f"Bearer {token}",
        "Act-Database-Name": database,
    }
    tasks: list[dict[str, Any]] = []
    seen: set[str] = set()
    skip = 0
    pages = 0
    while True:
        response = session.get(
            f"{base_url.rstrip('/')}/api/tasks",
            headers=headers,
            params={
                "$filter": (
                    f"scheduledForId eq {owner_id} and "
                    f"startTime ge {start_utc} and startTime lt {end_utc}"
                ),
                "$top": page_size,
                "$skip": skip,
            },
            timeout=90,
        )
        response.raise_for_status()
        batch = _response_rows(response.json())
        for task in batch:
            task_id = str(task.get("id") or "").strip()
            if not task_id or task_id in seen:
                continue
            seen.add(task_id)
            tasks.append(task)
        pages += 1
        if len(batch) < page_size:
            break
        if pages >= 100:
            raise SourceDataError("ACT task pagination exceeded safety limit")
        skip += page_size
    _atomic_json(
        cache_path,
        {
            "refreshed_at": refreshed_at,
            "owner_id": owner_id,
            "window": {"start_utc": start_utc, "end_utc": end_utc},
            "tasks": tasks,
        },
    )
    return len(tasks)


def refresh_note_cache(
    *,
    cache_path: Path,
    contact_ids: list[str],
    token: str,
    database: str,
    base_url: str,
    refreshed_at: str,
    session: Any = requests,
    page_size: int = 500,
) -> dict[str, int]:
    """Fetch contact notes with GET requests only, retaining contact provenance."""
    headers = {
        "Authorization": f"Bearer {token}",
        "Act-Database-Name": database,
    }
    notes_by_contact: dict[str, list[dict[str, Any]]] = {}
    counts: dict[str, int] = {}
    for contact_id in sorted({str(value).strip() for value in contact_ids if str(value).strip()}):
        notes: list[dict[str, Any]] = []
        seen: set[str] = set()
        skip = 0
        pages = 0
        while True:
            response = session.get(
                f"{base_url.rstrip('/')}/api/contacts/{contact_id}/notes",
                headers=headers,
                params={"format": "text", "$top": page_size, "$skip": skip},
                timeout=90,
            )
            response.raise_for_status()
            batch = _response_rows(response.json())
            for note in batch:
                note_id = str(note.get("id") or "").strip()
                if not note_id or note_id in seen:
                    continue
                seen.add(note_id)
                notes.append(note)
            pages += 1
            if len(batch) < page_size:
                break
            if pages >= 100:
                raise SourceDataError(f"ACT note pagination exceeded safety limit for {contact_id}")
            skip += page_size
        notes_by_contact[contact_id] = notes
        counts[contact_id] = len(notes)
    _atomic_json(
        cache_path,
        {
            "refreshed_at": refreshed_at,
            "contact_count": len(notes_by_contact),
            "notes_by_contact": notes_by_contact,
        },
    )
    return counts

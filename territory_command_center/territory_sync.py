from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from .az_excursions import AZ_ONLY, classify_home_week_excursion


CALENDAR_COLUMNS = [
    "week_of",
    "raw_title",
    "primary_territory",
    "overlay",
    "expenses",
    "rhythm_state",
    "source_status",
    "source_task_id",
    "correction_reason",
    "excursion",
]
ISSUE_COLUMNS = ["week_of", "issue", "detail"]


def canonical_territory_name(name: str) -> str:
    text = str(name or "").strip()
    if text == "Philadelphia":
        return "Pennsylvania"
    return text


def classify_territory_title(title: str) -> str:
    """Classify Jimmy's compact ACT Sunday territory marker titles."""
    text = re.sub(r"\s+", " ", str(title or "").strip()).upper()
    if not text:
        return ""
    if "NICA" in text:
        return "Nicaragua"
    if "PHILLY" in text or "PHILA" in text:
        return "Pennsylvania"
    if "NORCAL" in text:
        return "Northern California"
    if "SAN DIEGO" in text or "SAN DEIGO" in text:
        return "San Diego"
    if text.startswith("COLO"):
        return "Colorado"
    if text.startswith("LA"):
        return "Los Angeles"
    if "AZ/NM" in text:
        return "Arizona"
    if text.startswith("NM"):
        return "New Mexico"
    if "PCA" in text:
        return "New Orleans"
    if text == "AZ" or text.startswith("AZ/"):
        return "Arizona"
    return ""


def load_territory_overrides(path: Path) -> dict[str, dict[str, str]]:
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = payload.get("overrides", []) if isinstance(payload, dict) else []
    return {
        str(row.get("week_of") or ""): {
            "primary_territory": canonical_territory_name(str(row.get("primary_territory") or "")),
            "reason": str(row.get("reason") or ""),
        }
        for row in rows
        if isinstance(row, dict) and row.get("week_of") and row.get("primary_territory")
    }


def _task_local_date(task: dict[str, Any]) -> datetime | None:
    text = str(task.get("startTime") or "").strip().replace("Z", "+00:00")
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(ZoneInfo("America/Phoenix"))


def _fallback_map(fallback: pd.DataFrame) -> dict[str, dict[str, Any]]:
    if fallback.empty or "week_of" not in fallback.columns:
        return {}
    return {
        str(row["week_of"]): row.to_dict()
        for _, row in fallback.drop_duplicates("week_of", keep="last").iterrows()
    }


def build_synced_territory_calendar(
    tasks: list[dict[str, Any]],
    *,
    overrides: dict[str, dict[str, str]],
    fallback: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Merge ACT Sunday markers, human corrections, and workbook fallback."""
    fallback_by_week = _fallback_map(fallback)
    candidates: dict[str, list[dict[str, Any]]] = {}
    for task in tasks:
        if str(task.get("activityTypeName") or "").strip().casefold() != "to-do":
            continue
        local_start = _task_local_date(task)
        if local_start is None or local_start.weekday() != 6:
            continue
        week = local_start.date().isoformat()
        title = str(task.get("subject") or "").strip()
        classified = classify_territory_title(title)
        if not classified and week not in overrides:
            continue
        candidates.setdefault(week, []).append(
            {
                "task_id": str(task.get("id") or "").strip(),
                "title": title,
                "classified": classified,
            }
        )
    rows: list[dict[str, Any]] = []
    issues: list[dict[str, str]] = []
    all_weeks = sorted(set(candidates) | set(fallback_by_week) | set(overrides))
    for week in all_weeks:
        markers = sorted(candidates.get(week, []), key=lambda row: (row["task_id"], row["title"]))
        fallback_row = fallback_by_week.get(week, {})
        override = overrides.get(week)
        if len(markers) > 1:
            issues.append(
                {
                    "week_of": week,
                    "issue": "MULTIPLE ACT SUNDAY MARKERS",
                    "detail": " | ".join(f"{row['task_id']}:{row['title']}" for row in markers),
                }
            )
        if markers:
            raw_title = " | ".join(dict.fromkeys(row["title"] for row in markers))
            task_ids = " | ".join(row["task_id"] for row in markers)
            classified = next((row["classified"] for row in markers if row["classified"]), "")
            primary = canonical_territory_name(classified or str(fallback_row.get("primary_territory") or ""))
            source_status = "ACT CONFLICT" if len(markers) > 1 else "ACT BOOKED"
        else:
            raw_title = str(fallback_row.get("raw_title") or "")
            task_ids = ""
            primary = canonical_territory_name(str(fallback_row.get("primary_territory") or ""))
            source_status = "WORKBOOK FALLBACK"
        correction_reason = ""
        if override:
            primary = canonical_territory_name(override["primary_territory"])
            correction_reason = override.get("reason", "")
            source_status = "LOCALLY CORRECTED"
        if not primary:
            issues.append({"week_of": week, "issue": "UNRESOLVED TERRITORY", "detail": raw_title})
            continue
        overlay = str(fallback_row.get("overlay") or "")
        rhythm = "BACK / HOME" if primary == "Arizona" else "OUT"
        excursion = classify_home_week_excursion(raw_title, overlay) if rhythm == "BACK / HOME" else AZ_ONLY
        rows.append(
            {
                "week_of": week,
                "raw_title": raw_title,
                "primary_territory": primary,
                "overlay": overlay,
                "expenses": str(fallback_row.get("expenses") or ""),
                "rhythm_state": rhythm,
                "source_status": source_status,
                "source_task_id": task_ids,
                "correction_reason": correction_reason,
                "excursion": excursion,
            }
        )
    calendar = pd.DataFrame(rows, columns=CALENDAR_COLUMNS)
    if not calendar.empty:
        calendar = calendar.sort_values("week_of", kind="stable").reset_index(drop=True)
    issue_frame = pd.DataFrame(issues, columns=ISSUE_COLUMNS)
    if not issue_frame.empty:
        issue_frame = issue_frame.sort_values(["week_of", "issue"], kind="stable").reset_index(drop=True)
    return calendar, issue_frame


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


def save_territory_calendar_cache(
    path: Path,
    calendar: pd.DataFrame,
    issues: pd.DataFrame,
    *,
    refreshed_at: str,
    metadata: dict[str, Any] | None = None,
) -> None:
    payload = {
        "refreshed_at": refreshed_at,
        "calendar": calendar.to_dict("records"),
        "issues": issues.to_dict("records"),
    }
    if metadata:
        payload.update(metadata)
    _atomic_json(path, payload)


def load_territory_calendar_cache(path: Path) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    if not path.exists():
        return pd.DataFrame(columns=CALENDAR_COLUMNS), pd.DataFrame(columns=ISSUE_COLUMNS), {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("calendar"), list):
        raise ValueError(f"Invalid territory calendar cache: {path}")
    calendar = pd.DataFrame(payload["calendar"])
    if not calendar.empty and "primary_territory" in calendar.columns:
        calendar["primary_territory"] = calendar["primary_territory"].map(canonical_territory_name)
    if not calendar.empty and "excursion" not in calendar.columns:
        calendar["excursion"] = [
            classify_home_week_excursion(str(row.get("raw_title") or ""), str(row.get("overlay") or ""))
            if str(row.get("rhythm_state") or "") == "BACK / HOME"
            else AZ_ONLY
            for row in calendar.to_dict("records")
        ]
    issues = pd.DataFrame(payload.get("issues", []))
    return calendar, issues, payload

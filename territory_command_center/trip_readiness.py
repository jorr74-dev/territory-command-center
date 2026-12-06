from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd


COMMITMENT_COLUMNS = ["week_of", "kind", "status", "provider", "start", "end", "source", "evidence"]
REQUIRED_TRAVEL = ("FLIGHT", "HOTEL", "GROUND")
_METADATA_KEYS = ("refreshed_at", "source", "search_scope")


def load_travel_commitments(path: Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Load a private operational cache without retaining confirmation codes."""
    if not path.exists():
        return pd.DataFrame(columns=COMMITMENT_COLUMNS), {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = payload.get("commitments", []) if isinstance(payload, dict) else []
    cleaned: list[dict[str, str]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        cleaned.append(
            {
                "week_of": str(row.get("week_of") or ""),
                "kind": str(row.get("kind") or "").strip().upper(),
                "status": str(row.get("status") or "").strip().upper(),
                "provider": str(row.get("provider") or ""),
                "start": str(row.get("start") or ""),
                "end": str(row.get("end") or ""),
                "source": str(row.get("source") or "").strip().upper(),
                "evidence": str(row.get("evidence") or ""),
            }
        )
    metadata = {key: payload[key] for key in _METADATA_KEYS if isinstance(payload, dict) and key in payload}
    return pd.DataFrame(cleaned, columns=COMMITMENT_COLUMNS), metadata


def _to_date(value: Any) -> date | None:
    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.date()


def _intersects_week(start_text: Any, end_text: Any, week: str) -> bool:
    week_start = _to_date(week)
    if week_start is None:
        return False
    week_end = week_start + timedelta(days=6)
    start = _to_date(start_text)
    end = _to_date(end_text)
    if start is None and end is None:
        return False
    if start is None:
        start = end
    if end is None:
        end = start
    return bool(start <= week_end and end >= week_start)


def _confirmed(commitments: pd.DataFrame, week: str, kind: str) -> pd.DataFrame:
    if commitments.empty or not {"week_of", "kind", "status"}.issubset(commitments.columns):
        return pd.DataFrame(columns=commitments.columns)
    matched = commitments[
        commitments["week_of"].astype(str).eq(week)
        & commitments["kind"].astype(str).str.upper().eq(kind)
        & commitments["status"].astype(str).str.upper().eq("CONFIRMED")
    ]
    if matched.empty:
        return matched
    start_series = matched["start"] if "start" in matched.columns else pd.Series("", index=matched.index)
    end_series = matched["end"] if "end" in matched.columns else pd.Series("", index=matched.index)
    keep = [
        _intersects_week(start, end, week)
        for start, end in zip(start_series.tolist(), end_series.tolist())
    ]
    return matched.loc[keep]


def build_trip_readiness(
    forward_plan: pd.DataFrame,
    *,
    commitments: pd.DataFrame,
) -> pd.DataFrame:
    """Build a fail-closed readiness checklist for every OUT week."""
    if forward_plan.empty:
        return pd.DataFrame()
    road = forward_plan[forward_plan["rhythm_state"].eq("OUT")].copy()
    rows: list[dict[str, Any]] = []
    for row in road.itertuples(index=False):
        week = str(row.week_of)
        statuses: dict[str, str] = {}
        provider_by_kind: dict[str, str] = {}
        providers: list[str] = []
        for kind in REQUIRED_TRAVEL:
            matched = _confirmed(commitments, week, kind)
            statuses[kind] = "CONFIRMED" if not matched.empty else "MISSING"
            kind_providers = [str(value) for value in matched["provider"].tolist() if str(value)] if not matched.empty else []
            provider_by_kind[kind] = " / ".join(dict.fromkeys(kind_providers))
            if not matched.empty:
                providers.extend(kind_providers)
        event_commitment = _confirmed(commitments, week, "EVENT")
        event_status = "CONFIRMED" if not event_commitment.empty else "NOT REQUIRED"
        event_providers = [str(value) for value in event_commitment["provider"].tolist() if str(value)] if not event_commitment.empty else []
        if event_providers:
            providers.extend(event_providers)
        missing = [kind for kind in REQUIRED_TRAVEL if statuses[kind] == "MISSING"]
        plan_status = str(row.plan_status)
        if plan_status == "PROJECTED":
            overall = "TERRITORY PROJECTED"
        elif missing:
            overall = "TRAVEL NOT READY"
        else:
            overall = "READY FOR TRIP BUILD"
        meeting_count = int(getattr(row, "fixed_meetings", 0) or 0)
        due_count = int(getattr(row, "due_accounts", 0) or 0)
        rows.append(
            {
                "week_of": week,
                "territory": str(row.primary_territory),
                "plan_status": plan_status,
                "territory_source": str(getattr(row, "source_status", "") or ""),
                "field_start": str(getattr(row, "trip_start", "") or ""),
                "field_end": str(getattr(row, "trip_end", "") or ""),
                "appointment_status": f"{meeting_count} ACT MEETINGS" if meeting_count else "NO ACT MEETINGS",
                "due_accounts": due_count,
                "route_status": f"{due_count} ACCOUNTS DUE" if due_count else "NO DUE ACCOUNTS",
                "flight_status": statuses["FLIGHT"],
                "flight_provider": provider_by_kind["FLIGHT"],
                "hotel_status": statuses["HOTEL"],
                "hotel_provider": provider_by_kind["HOTEL"],
                "ground_status": statuses["GROUND"],
                "ground_provider": provider_by_kind["GROUND"],
                "event_status": event_status,
                "event_provider": " / ".join(dict.fromkeys(event_providers)),
                "missing_requirements": " / ".join(missing),
                "travel_providers": " / ".join(dict.fromkeys(providers)),
                "overall_status": overall,
            }
        )
    return pd.DataFrame(rows)

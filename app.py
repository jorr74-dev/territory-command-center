from __future__ import annotations

import json
import math
import os
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import pandas as pd
import pydeck as pdk
import streamlit as st

# Hot-reload shim: the 8512 service runs with fileWatcherType=none, so app.py is re-read on
# every run but package modules stay cached. If the running server predates the ledger
# quarantine release, reload the two changed modules once; after a restart this is a no-op.
import importlib as _importlib
import territory_command_center.quality as _tcc_quality
import territory_command_center.new_ledger_overlay as _tcc_overlay
if not hasattr(_tcc_quality, "LEDGER_QUARANTINE_CODE"):
    _importlib.reload(_tcc_overlay)
    _importlib.reload(_tcc_quality)
if not hasattr(_tcc_overlay, "RECONCILE_FIELDS"):  # 2026-11-30 tins reconciliation fix; one-time reload, no restart
    _importlib.reload(_tcc_overlay)

from territory_command_center.act_client import authorize, load_env_file, refresh_note_cache, refresh_task_cache, refresh_zone_cache
from territory_command_center.call_day_optimizer import analyze_scheduled_slots, cadence_span_minutes, optimize_call_day
from territory_command_center.cadence import select_trip_accounts, sync_recommended_opportunity_slots
from territory_command_center.coverage import build_coverage_status, build_territory_cadence_summary, build_weekly_coverage_rhythm, extract_visit_history, load_cached_notes, load_weekly_territory_calendar, note_refresh_contact_ids, revisit_interval_summary
from territory_command_center.competitor_opportunities import (
    build_competitor_opportunities,
    load_competitor_exclusions,
    scope_competitors,
)
from territory_command_center.competitor_refresh import load_competitor_cache, refresh_competitor_evidence
from territory_command_center.wholesaler_opportunities import (
    build_wholesaler_opportunities,
    load_wholesaler_targets,
    scope_wholesalers,
)
from territory_command_center.data_model import apply_live_ledger_tiers, build_canonical_accounts
from territory_command_center.new_ledger_overlay import NEW_LEDGER_MATCH, apply_new_ledger_current, load_new_ledger_overlay
from territory_command_center.deployment import compare_deployment_modes
from territory_command_center.forward_calendar import build_forward_calendar
from territory_command_center.freshness import assess_cache_freshness
from territory_command_center.geocode_overrides import apply_geocode_overrides, load_geocode_overrides
from territory_command_center.metrics import build_territory_scorecards
from territory_command_center.arizona_call_board import build_arizona_call_board
from territory_command_center.monday_calls import build_monday_call_queue
from territory_command_center.osrm_client import OSRMError, get_road_miles_matrix
from territory_command_center.operator_config import load_private_anchor
from territory_command_center.presentation import escape_map_text, safe_csv_bytes
from territory_command_center.quality import LEDGER_QUARANTINE_CODE, build_data_quality_issues
from territory_command_center.reconciliation import build_reconciliation_checks
from territory_command_center.routing import optimize_arrival_house_departure_plan, optimize_open_path, partition_route, partition_route_with_appointments
from territory_command_center.schedule import appointment_locks_for_trip, build_daily_capacity, load_cached_tasks, normalize_schedule
from territory_command_center.sales_history import build_action_queues, history_amount_display, history_path, load_sales_history
from territory_command_center.sources import (
    SourceDataError,
    load_cached_group_contacts,
    load_master_and_ledger,
)
from territory_command_center.az_excursions import HOME_BASE
from territory_command_center.az_excursions import (
    AZ_NM,
    AZ_ONLY,
    AZ_VEGAS,
    excursion_anchors,
    finalize_trip_selection,
    planner_choices,
    split_home_week_capacity,
)
from territory_command_center.territory_sync import (
    build_synced_territory_calendar,
    load_territory_calendar_cache,
    load_territory_overrides,
    save_territory_calendar_cache,
)
from territory_command_center.trip_handoff import apply_trip_handoff, resolve_trip_territory
from territory_command_center.rep_mode import (
    CONFIG_PATH as REP_CONFIG_PATH,
    RepModeError,
    load_config as load_rep_config,
    render_markdown as render_rep_plan_markdown,
    render_html as render_rep_plan_html,
    run_rep_mode,
)
from territory_command_center.trip_readiness import build_trip_readiness, load_travel_commitments


ROOT = Path(__file__).resolve().parent
MASTER_PATH = Path(os.getenv("TCC_MASTER_PATH", str(ROOT / "data" / "private" / "territory_master.xlsx")))
LEDGER_PATH = Path(os.getenv("TCC_LEDGER_PATH", str(ROOT / "data" / "private" / "account_ledger.xlsx")))
NEW_ACCOUNTS_PATH = Path(os.getenv("TCC_NEW_ACCOUNTS_PATH", str(ROOT / "data" / "private" / "new_accounts.csv")))
TRANSACTIONS_PATH = Path(os.getenv("TCC_TRANSACTIONS_PATH", str(ROOT / "data" / "private" / "transactions.csv")))
REPORT_STATE_PATH = Path(os.getenv("TCC_REPORT_STATE_PATH", str(ROOT / "data" / "private" / "current_report_state.json")))
GROUP_CACHE = Path(os.getenv("TCC_GROUP_CACHE", str(ROOT / "data" / "act_groups")))
OSRM_CACHE = Path(os.getenv("TCC_OSRM_CACHE", str(ROOT / "data" / "osrm")))
ACT_GROUPS_PATH = Path(os.getenv("TCC_ACT_GROUPS_PATH", str(ROOT / "data" / "private" / "act_groups.json")))
HERMES_ENV = Path(os.getenv("TCC_HERMES_ENV", str(ROOT / ".env")))
TASK_CACHE = Path(os.getenv("TCC_TASK_CACHE", str(ROOT / "data" / "act_schedule.json")))
NOTE_CACHE = Path(os.getenv("TCC_NOTE_CACHE", str(ROOT / "data" / "act_notes.json")))
WEEKLY_TERRITORY_PATH = Path(os.getenv("TCC_WEEKLY_TERRITORY_PATH", str(ROOT / "data" / "private" / "weekly_territory.xlsx")))
TERRITORY_CACHE = Path(os.getenv("TCC_TERRITORY_CACHE", str(ROOT / "data" / "act_territory_calendar.json")))
TERRITORY_OVERRIDES = Path(os.getenv("TCC_TERRITORY_OVERRIDES", str(ROOT / "config" / "territory_overrides.json")))
GEOCODE_OVERRIDES = Path(os.getenv("TCC_GEOCODE_OVERRIDES", str(ROOT / "config" / "geocode_overrides.json")))
COMPETITOR_CACHE = Path(os.getenv("TCC_COMPETITOR_CACHE", str(ROOT / "data" / "competitor_evidence.json")))
COMPETITOR_EXCLUSIONS = Path(os.getenv("TCC_COMPETITOR_EXCLUSIONS", str(ROOT / "config" / "competitor_exclusions.json")))
WHOLESALER_TARGETS = Path(os.getenv("TCC_WHOLESALER_TARGETS", str(ROOT / "config" / "wholesaler_targets.json")))
TRAVEL_CACHE = Path(os.getenv("TCC_TRAVEL_CACHE", str(ROOT / "data" / "travel_commitments.json")))
SALES_HISTORY_MANIFEST = Path(os.getenv(
    "TCC_SALES_HISTORY_MANIFEST",
    str(ROOT / "data" / "private" / "sales-history" / "CURRENT_ANALYSIS.json"),
))
# The ACT user GUID is operator-private: set TCC_ACT_OWNER_ID. The default is a non-functional placeholder.
ACT_OWNER_ID = os.getenv("TCC_ACT_OWNER_ID", "00000000-0000-4000-8000-000000000001")
ACT_BASE_URL = "https://apius.act.com/act.web.api"

ANCHORS = {
    "All Territories": (HOME_BASE, HOME_BASE, "Home-base loop"),
    "Phoenix": (HOME_BASE, HOME_BASE, "Home-base loop"),
    "Tucson": ((32.1161, -110.9410), (32.1161, -110.9410), "Tucson airport loop"),
    "Colorado": ((39.8561, -104.6737), (39.8561, -104.6737), "DEN airport loop"),
    "New Mexico": ((35.0402, -106.6090), (35.0402, -106.6090), "ABQ airport loop"),
    "Northern California": ((37.3639, -121.9289), (37.3639, -121.9289), "SJC airport loop"),
    "Southern California": ((32.7334, -117.1922), (34.2032, -118.3592), "SAN → BUR open jaw"),
    "Ungrouped / Other": (HOME_BASE, HOME_BASE, "Manual review"),
}
SAN_ANCHOR = (32.7334, -117.1922)
BUR_ANCHOR = (34.2032, -118.3592)
SAN_LABEL = "San Diego International Airport (SAN)"
PRIVATE_ANCHOR_PATH = Path(os.getenv(
    "TCC_SAN_DIEGO_HOUSE_CONFIG",
    str(ROOT / "data" / "private" / "san_diego_house.json"),
))
_private_house = load_private_anchor(PRIVATE_ANCHOR_PATH)
FIELD_BASE_HOUSE = _private_house[0] if _private_house else None
FIELD_BASE_HOUSE_LABEL = _private_house[1] if _private_house else "Private field base"
SOUTHERN_CALIFORNIA_MODES = {
    "SAN → SAN": (SAN_ANCHOR, SAN_ANCHOR),
    "BUR → BUR": (BUR_ANCHOR, BUR_ANCHOR),
    "SAN → BUR": (SAN_ANCHOR, BUR_ANCHOR),
    "BUR → SAN": (BUR_ANCHOR, SAN_ANCHOR),
}
STATUS_COLORS = {
    # Company ACT calendar scheme: A red, B orange, C pink, O blue — same account, same colour in both tools.
    "A": [255, 0, 67, 230],
    "B": [226, 69, 3, 230],
    "C": [226, 0, 113, 230],
    "O": [0, 85, 143, 230],
    # Hunt / dormant classes stay visually distinct from the ACT tiers.
    "COMP": [74, 222, 128, 235],
    "WHOLESALE": [23, 190, 187, 235],
    "NO SALES": [148, 163, 184, 230],
}
# Literal letter printed on every pin (accessibility: colour alone is never the label).
STATUS_LETTERS = {
    "A": "A",
    "B": "B",
    "C": "C",
    "O": "O",
    "COMP": "COMP",
    "WHOLESALE": "W",
    "NO SALES": "NS",
}
STATUS_WORDS = {
    "A": "A — current, $8,000+ (ACT red)",
    "B": "B — current, $3,000–$7,999 (ACT orange)",
    "C": "C — current, under $3,000 (ACT pink)",
    "O": "O — ACT-only record / Las Vegas prospect (ACT blue)",
    "COMP": "COMP — competitor retail prospect",
    "WHOLESALE": "W — named wholesale hunt",
    "NO SALES": "NS — zero-sales current account",
}
MAP_LABEL_COLOR = [255, 255, 255, 255]
MAP_LABEL_BACKGROUND = [7, 17, 31, 215]


def status_legend_html(codes: list[str] | None = None) -> str:
    """Swatch + letter + word legend chips; text carries the meaning, colour is secondary."""
    chips = []
    for code in codes or list(STATUS_COLORS):
        r, g, b, _a = STATUS_COLORS[code]
        chips.append(
            '<span class="tcc-legend-chip">'
            f'<span class="tcc-legend-swatch" style="background:rgb({r},{g},{b})">{STATUS_LETTERS[code]}</span>'
            f'<span class="tcc-legend-word">{STATUS_WORDS[code]}</span></span>'
        )
    return '<div class="tcc-legend">' + "".join(chips) + "</div>"


st.set_page_config(page_title="Territory Command Center", page_icon="🧭", layout="wide")
st.markdown(
    """
    <style>
    .stApp { background: linear-gradient(135deg, #07111f 0%, #0b1628 55%, #111827 100%); }
    [data-testid="stMetric"] { border: 1px solid #1f8f9d; border-radius: 12px; padding: 12px; background: rgba(8, 25, 43, .85); }
    [data-testid="stMetricLabel"] { color: #9edce5; }
    .tcc-kicker { color:#58d6dd; font-size:.83rem; letter-spacing:.14em; font-weight:700; }
    .tcc-note { border-left:4px solid #58d6dd; padding:.65rem .9rem; background:rgba(15,42,59,.72); border-radius:6px; }
    .tcc-legend { display:flex; flex-wrap:wrap; gap:.45rem .9rem; margin:.35rem 0 .6rem 0; }
    .tcc-legend-chip { display:inline-flex; align-items:center; gap:.4rem; font-size:.86rem; color:#e5eef5; }
    .tcc-legend-swatch { display:inline-flex; align-items:center; justify-content:center; min-width:2.1rem; height:1.5rem; padding:0 .35rem; border-radius:.75rem; border:2px solid #ffffff; color:#ffffff; font-weight:800; font-size:.8rem; letter-spacing:.04em; text-shadow:0 0 3px #000, 0 0 2px #000; }
    .tcc-legend-word { white-space:nowrap; }
    </style>
    """,
    unsafe_allow_html=True,
)


def path_signature(path: Path) -> tuple[str, int, int]:
    if not path.exists():
        return str(path), 0, 0
    stat = path.stat()
    return str(path), stat.st_mtime_ns, stat.st_size


def data_signature() -> tuple[object, ...]:
    groups = tuple(sorted(path_signature(path) for path in GROUP_CACHE.glob("*.json")))
    history_files = [path_signature(SALES_HISTORY_MANIFEST)]
    if SALES_HISTORY_MANIFEST.exists():
        try:
            manifest = json.loads(SALES_HISTORY_MANIFEST.read_text(encoding="utf-8"))
            for key in ("analysis_csv", "analysis_summary"):
                if manifest.get(key):
                    history_files.append(path_signature(SALES_HISTORY_MANIFEST.parent / str(manifest[key])))
        except Exception:
            pass
    return path_signature(MASTER_PATH), path_signature(LEDGER_PATH), groups, tuple(history_files), path_signature(GEOCODE_OVERRIDES), path_signature(NEW_ACCOUNTS_PATH), path_signature(TRANSACTIONS_PATH), path_signature(REPORT_STATE_PATH)


@st.cache_data(show_spinner=False)
def load_data(signature: tuple[object, ...]) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, dict]:
    del signature
    master, ledger = load_master_and_ledger(MASTER_PATH, LEDGER_PATH)
    groups = load_cached_group_contacts(GROUP_CACHE)
    sales_history, history_summary = load_sales_history(SALES_HISTORY_MANIFEST)
    overlay = load_new_ledger_overlay(NEW_ACCOUNTS_PATH, TRANSACTIONS_PATH, REPORT_STATE_PATH, sales_history)
    accounts = build_canonical_accounts(master, ledger, groups, sales_history)
    accounts = apply_live_ledger_tiers(apply_new_ledger_current(accounts, overlay, groups), ledger)  # live ledger Current Tier is tier authority
    # Credit only overlay rows actually promoted; already-current whitelist rows add nothing.
    applied = accounts.iloc[0:0]
    if "match_status" in accounts.columns:
        applied = accounts[accounts["match_status"].eq(NEW_LEDGER_MATCH) & accounts["is_current"].astype(bool)]
    history_summary = {
        **history_summary,
        "new_ledger_current_sales": round(float(pd.to_numeric(applied.get("current_sales", pd.Series(dtype=float)), errors="coerce").fillna(0).sum()), 2),
        "new_ledger_current_count": int(len(applied)),
        "new_ledger_as_of": overlay["as_of"],
        "new_ledger_rejected": list(overlay.get("rejected") or []),
    }
    accounts = apply_geocode_overrides(accounts, load_geocode_overrides(GEOCODE_OVERRIDES))
    scorecards = build_territory_scorecards(accounts)
    quality = build_data_quality_issues(accounts, overlay.get("rejected"))
    return master, ledger, accounts, scorecards, quality, sales_history, history_summary


@st.cache_data(show_spinner=False)
def load_coverage_snapshot(
    note_path: str,
    note_signature: tuple[str, int, int],
    current_accounts: pd.DataFrame,
    cadence_days: dict[str, int],
    as_of: date,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, object]]:
    del note_signature
    notes_by_contact, metadata = load_cached_notes(Path(note_path))
    visits = extract_visit_history(notes_by_contact, current_accounts)
    coverage = build_coverage_status(current_accounts, visits, as_of=as_of, cadence_days=cadence_days)
    return visits, coverage, metadata


def source_modified(path: Path) -> str:
    if not path.exists():
        return "Missing"
    return datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="minutes")


def latest_refresh() -> str:
    stamps: list[str] = []
    for path in GROUP_CACHE.glob("*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            stamp = str(payload.get("refreshed_at") or "")
            if stamp:
                stamps.append(stamp)
        except Exception:
            continue
    return max(stamps) if stamps else "Unknown"


def latest_schedule_refresh() -> str:
    try:
        _tasks, metadata = load_cached_tasks(TASK_CACHE)
        return str(metadata.get("refreshed_at") or "Unknown")
    except Exception:
        return "Unknown"


def latest_note_refresh() -> str:
    try:
        _notes, metadata = load_cached_notes(NOTE_CACHE)
        return str(metadata.get("refreshed_at") or "Unknown")
    except Exception:
        return "Unknown"


def latest_territory_refresh() -> str:
    try:
        _calendar, _issues, metadata = load_territory_calendar_cache(TERRITORY_CACHE)
        return str(metadata.get("refreshed_at") or "Workbook fallback")
    except Exception:
        return "Workbook fallback"


def utc_z(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def money(value: float) -> str:
    return f"${value:,.0f}"


def display_accounts(frame: pd.DataFrame) -> pd.DataFrame:
    columns = [
        "status_code", "account", "territory", "route_zones", "is_flex", "current_sales",
        "act_status", "city", "state", "match_status", "account_role",
    ]
    shown = frame.copy()
    for column in columns:
        if column not in shown:
            shown[column] = False if column == "is_flex" else ""
    shown["route_zones"] = shown["route_zones"].map(lambda value: " / ".join(value) if isinstance(value, tuple) else str(value))
    shown["is_flex"] = shown["is_flex"].map(lambda value: "FLEX" if bool(value) else "")
    shown["current_sales"] = shown["current_sales"].map(lambda value: f"${float(value):,.2f}")
    return shown[columns].rename(columns={
        "status_code": "Class",
        "account": "Account",
        "territory": "Territory",
        "route_zones": "Route Zones",
        "is_flex": "Flex",
        "current_sales": "Current Sales",
        "act_status": "ACT Status",
        "city": "City",
        "state": "State",
        "match_status": "Match",
        "account_role": "Role",
    })


def display_trajectory(frame: pd.DataFrame) -> pd.DataFrame:
    columns = [
        "account", "state", "tier_path", "sales_2024", "sales_2025", "sales_2026_ytd",
        "projected_sales_2026", "trend", "recommended_action", "historical_protection",
    ]
    shown = frame.copy()
    for column in columns:
        if column not in shown:
            shown[column] = False if column == "historical_protection" else ""
    for column in ("sales_2024", "sales_2025", "sales_2026_ytd", "projected_sales_2026"):
        shown[column] = shown.apply(lambda row: history_amount_display(row, column), axis=1)
    shown["historical_protection"] = shown["historical_protection"].fillna(False).map(lambda value: "PROTECTED" if bool(value) else "")
    return shown[columns].rename(columns={
        "account": "Account", "state": "State", "tier_path": "2024 → 2025 → 2026 YTD → Pace",
        "sales_2024": "2024", "sales_2025": "2025", "sales_2026_ytd": "2026 YTD",
        "projected_sales_2026": "2026 Directional Pace", "trend": "Trend",
        "recommended_action": "Action", "historical_protection": "Historical A/B",
    })


def render_map(frame: pd.DataFrame) -> None:
    mapped = frame.copy()
    mapped["latitude"] = pd.to_numeric(mapped["latitude"], errors="coerce")
    mapped["longitude"] = pd.to_numeric(mapped["longitude"], errors="coerce")
    unmapped = mapped[mapped["latitude"].isna() | mapped["longitude"].isna()].copy()
    mapped = mapped.dropna(subset=["latitude", "longitude"])
    if mapped.empty:
        st.info("No mappable accounts in the current filter.")
        if not unmapped.empty:
            st.dataframe(display_accounts(unmapped), width="stretch", hide_index=True)
        return
    mapped["map_color"] = mapped["status_code"].map(STATUS_COLORS)
    mapped["map_label"] = mapped["status_code"].map(STATUS_LETTERS).fillna(mapped["status_code"].astype(str))
    mapped["map_detail"] = mapped.get("opportunity_reason", pd.Series("", index=mapped.index)).fillna("")
    for column in ("status_code", "account", "territory", "city", "state", "map_detail", "map_label"):
        mapped[column] = mapped[column].map(escape_map_text)
    center_lat = float(mapped["latitude"].mean())
    center_lon = float(mapped["longitude"].mean())
    # Fit the initial view to the filtered pins (single territory ≈ zoom 7–9, whole West ≈ zoom 4–5)
    # so the printed class letters are legible without a manual zoom.
    lat_span = float(mapped["latitude"].max() - mapped["latitude"].min())
    lon_span = float(mapped["longitude"].max() - mapped["longitude"].min()) * max(0.2, math.cos(math.radians(center_lat)))
    span = max(lat_span, lon_span, 0.05)
    zoom = max(4.0, min(10.0, math.log2(360.0 / span) - 0.6))
    dense = len(mapped) > 80
    layer = pdk.Layer(
        "ScatterplotLayer",
        data=mapped,
        get_position="[longitude, latitude]",
        get_fill_color="map_color",
        get_line_color=[255, 255, 255, 200],
        stroked=True,
        line_width_min_pixels=1,
        radius_min_pixels=9,
        get_radius=7000 if dense else 3500,
        pickable=True,
        auto_highlight=True,
    )
    # Literal class letter on every pin: colour is never the only encoding (accessibility).
    label_layer = pdk.Layer(
        "TextLayer",
        data=mapped,
        get_position="[longitude, latitude]",
        get_text="map_label",
        get_color=MAP_LABEL_COLOR,
        get_size=12 if dense else 14,
        size_units=pdk.types.String("pixels"),
        size_min_pixels=10,
        size_max_pixels=18,
        get_text_anchor='"middle"',
        get_alignment_baseline='"center"',
        font_family=pdk.types.String("Arial, Helvetica, sans-serif"),
        font_weight=pdk.types.String("bold"),
        background=True,
        get_background_color=MAP_LABEL_BACKGROUND,
        background_padding=[3, 1, 3, 1],
        pickable=False,
    )
    tooltip = {
        "html": "<b>{map_label} · {status_code} · {account}</b><br/>{territory}<br/>{city}, {state}<br/>{map_detail}<br/>Sales: ${current_sales}",
        "style": {"backgroundColor": "#08192b", "color": "white"},
    }
    st.pydeck_chart(
        pdk.Deck(
            layers=[layer, label_layer],
            initial_view_state=pdk.ViewState(latitude=center_lat, longitude=center_lon, zoom=zoom, pitch=0),
            tooltip=tooltip,
            map_style=None,
        ),
        width="stretch",
    )
    present = [code for code in STATUS_COLORS if code in set(frame["status_code"].astype(str))]
    st.markdown(status_legend_html(present or None), unsafe_allow_html=True)
    st.caption("Every pin prints its class letter: A/B/C = current accounts · NS = zero-sales current · COMP = competitor retail prospect · W = named wholesale hunt · O = ACT-only record (Las Vegas O = ACT LAS VEGAS group prospects). Pin colours follow the ACT calendar scheme.")
    if not unmapped.empty:
        st.warning(f"Not mapped: {len(unmapped)} account(s) remain in totals and tables but lack usable coordinates.")
        st.dataframe(display_accounts(unmapped), width="stretch", hide_index=True)


st.markdown('<div class="tcc-kicker">PRIVATE LOCAL SALES INTELLIGENCE</div>', unsafe_allow_html=True)
st.title("Territory Command Center")
st.caption("READ-ONLY · ACT tells us what is geographically there. Shipping and confirmed supplements tell us what is current. The canonical three-year analysis tells us what matters. Routing turns it into action.")

try:
    master, ledger, accounts, scorecards, quality, sales_history, history_summary = load_data(data_signature())
except (SourceDataError, RuntimeError, ValueError) as exc:
    st.error(f"DATA LOAD FAILED — dashboard not rendered: {exc}")
    st.stop()


def render_freshness_banner() -> dict[str, object]:
    """Loud red banner when the ACT caches disagree (>1 h) or any is >30 h old, or ledger rows are quarantined."""
    stamps = {
        "ACT groups cache": latest_refresh(),
        "ACT schedule cache": latest_schedule_refresh(),
        "ACT notes cache": latest_note_refresh(),
        "ACT Sunday territory cache": latest_territory_refresh(),
    }
    verdict = assess_cache_freshness(stamps)
    if not verdict["ok"]:
        st.error(
            "REFRESH PROBLEM — ACT caches are not consistent. The last daily refresh did not complete end-to-end "
            "or has not run. Numbers below may mix dates. Check data/refresh.log, then use Refresh ACT data.\n\n- "
            + "\n- ".join(str(problem) for problem in verdict["problems"])
        )
    rejected = list(history_summary.get("new_ledger_rejected") or [])
    if rejected:
        st.error(
            f"LEDGER QUARANTINE — {len(rejected)} new-ledger transaction row(s) failed validation and are EXCLUDED from every total. "
            "Open the Data Quality tab (LEDGER_ROW_QUARANTINED) and repair the ledger / report state.\n\n- "
            + "\n- ".join(f"{item.get('order_date')} · {item.get('account')} · {item.get('source_file')} — {item.get('reason')}" for item in rejected)
        )
    return verdict


freshness_verdict = render_freshness_banner()

try:
    competitor_evidence, competitor_metadata = load_competitor_cache(COMPETITOR_CACHE)
    competitor_opportunities = (
        build_competitor_opportunities(
            competitor_evidence,
            accounts,
            minimum_competitors=2,
            exclusions=load_competitor_exclusions(COMPETITOR_EXCLUSIONS),
        )
        if not competitor_evidence.empty
        else pd.DataFrame()
    )
    observed_at = pd.to_datetime(competitor_metadata.get("observed_at"), errors="coerce", utc=True)
    competitor_age_days = (
        (pd.Timestamp.now(tz="UTC") - observed_at).total_seconds() / 86400
        if not pd.isna(observed_at)
        else None
    )
    competitor_error = ""
except Exception as exc:
    competitor_evidence = pd.DataFrame()
    competitor_opportunities = pd.DataFrame()
    competitor_metadata = {}
    competitor_age_days = None
    competitor_error = str(exc)

try:
    wholesaler_opportunities = build_wholesaler_opportunities(
        load_wholesaler_targets(WHOLESALER_TARGETS),
        accounts,
    )
    wholesaler_error = ""
except Exception as exc:
    wholesaler_opportunities = pd.DataFrame()
    wholesaler_error = str(exc)

reconciliation = build_reconciliation_checks(accounts, master, ledger, sales_history, history_summary)
try:
    cached_tasks, schedule_metadata = load_cached_tasks(TASK_CACHE)
    all_schedule = normalize_schedule(cached_tasks, accounts)
    schedule_load_error = ""
except Exception as exc:
    schedule_metadata = {}
    all_schedule = pd.DataFrame()
    schedule_load_error = str(exc)
if TERRITORY_CACHE.exists():
    try:
        territory_calendar, territory_issues, territory_metadata = load_territory_calendar_cache(TERRITORY_CACHE)
        if territory_calendar.empty:
            raise ValueError("Synced territory cache contains no weeks")
        territory_metadata = {**territory_metadata, "source": "ACT Sunday sync + local overrides"}
        territory_calendar_error = ""
    except Exception as exc:
        territory_calendar = pd.DataFrame()
        territory_issues = pd.DataFrame()
        territory_metadata = {}
        territory_calendar_error = str(exc)
else:
    try:
        territory_calendar, territory_metadata = load_weekly_territory_calendar(WEEKLY_TERRITORY_PATH)
        territory_issues = pd.DataFrame()
        territory_metadata = {**territory_metadata, "source": "Workbook fallback"}
        territory_calendar_error = ""
    except Exception as exc:
        territory_calendar = pd.DataFrame()
        territory_issues = pd.DataFrame()
        territory_metadata = {}
        territory_calendar_error = str(exc)
try:
    travel_commitments, travel_metadata = load_travel_commitments(TRAVEL_CACHE)
    travel_cache_error = ""
except Exception as exc:
    travel_commitments = pd.DataFrame()
    travel_metadata = {}
    travel_cache_error = str(exc)

with st.sidebar:
    st.header("Control Panel")
    territories = ["All Territories", "Arizona — Statewide"] + sorted(
        x for x in accounts["territory"].unique() if x not in {"All Territories", "Arizona — Statewide"}
    )
    selected_territory = st.selectbox("Territory", territories)
    selected_classes = st.multiselect(
        "Account classes",
        ["A", "B", "C", "NO SALES", "COMP", "WHOLESALE", "ACT O"],
        default=["A", "B", "C", "NO SALES", "COMP", "WHOLESALE"],
    )
    selected_arizona_region = st.selectbox(
        "Arizona region",
        ["All Arizona regions", "Phoenix Metro", "Tucson", "Prescott / Northern Arizona", "Arizona — Other"],
        disabled=selected_territory != "Arizona — Statewide",
    )
    search = st.text_input("Search account or city")
    st.caption(f"ACT groups refreshed: {latest_refresh()}")
    st.caption(f"ACT schedule refreshed: {latest_schedule_refresh()}")
    st.caption(f"ACT notes refreshed: {latest_note_refresh()}")
    st.caption(f"ACT Sunday territories refreshed: {latest_territory_refresh()}")
    st.caption(f"Competitor evidence refreshed: {competitor_metadata.get('observed_at', 'Not yet')}")
    if st.button("Refresh competitor research (AZ + CA + CO)", width="stretch"):
        try:
            evidence, metadata = refresh_competitor_evidence(
                COMPETITOR_CACHE,
                observed_at=datetime.now().astimezone().isoformat(timespec="seconds"),
            )
            st.success(
                f"Competitor research refreshed ({metadata.get('scope', 'AZ + CA + CO')}): {len(evidence)} evidence rows · "
                + " · ".join(f"{brand} {count}" for brand, count in metadata["source_counts"].items())
            )
            st.cache_data.clear()
            st.rerun()
        except Exception as exc:
            st.error(f"Competitor refresh failed: {exc}")
    if st.button("Refresh ACT data", width="stretch"):
        try:
            values = load_env_file(HERMES_ENV)
            token, database = authorize(values, base_url=ACT_BASE_URL)
            group_records = json.loads(ACT_GROUPS_PATH.read_text(encoding="utf-8"))
            counts = refresh_zone_cache(
                groups=group_records,
                cache_dir=GROUP_CACHE,
                token=token,
                database=database,
                base_url=ACT_BASE_URL,
                refreshed_at=datetime.now().astimezone().isoformat(timespec="seconds"),
            )
            now_utc = datetime.now(timezone.utc)
            refreshed_at = datetime.now().astimezone().isoformat(timespec="seconds")
            task_count = refresh_task_cache(
                cache_path=TASK_CACHE,
                token=token,
                database=database,
                base_url=ACT_BASE_URL,
                owner_id=ACT_OWNER_ID,
                start_utc=utc_z(datetime(now_utc.year, 1, 1, tzinfo=timezone.utc)),
                end_utc=utc_z(now_utc + timedelta(days=550)),
                refreshed_at=refreshed_at,
            )
            raw_tasks, _raw_task_metadata = load_cached_tasks(TASK_CACHE)
            fallback_calendar, _fallback_metadata = load_weekly_territory_calendar(WEEKLY_TERRITORY_PATH)
            synced_calendar, synced_issues = build_synced_territory_calendar(
                raw_tasks,
                overrides=load_territory_overrides(TERRITORY_OVERRIDES),
                fallback=fallback_calendar,
            )
            save_territory_calendar_cache(
                TERRITORY_CACHE,
                synced_calendar,
                synced_issues,
                refreshed_at=refreshed_at,
                metadata={"baseline_as_of": _fallback_metadata.get("as_of", "")},
            )
            current_contact_ids = note_refresh_contact_ids(accounts)
            note_counts = refresh_note_cache(
                cache_path=NOTE_CACHE,
                contact_ids=current_contact_ids,
                token=token,
                database=database,
                base_url=ACT_BASE_URL,
                refreshed_at=datetime.now().astimezone().isoformat(timespec="seconds"),
            )
            st.success("ACT refreshed: " + ", ".join(f"{key} {value}" for key, value in counts.items()) + f" · activities {task_count} · territory weeks {len(synced_calendar)} · territory issues {len(synced_issues)} · notes {sum(note_counts.values())}")
            st.cache_data.clear()
            st.rerun()
        except Exception as exc:
            st.error(f"ACT refresh failed: {exc}")
    st.markdown('<div class="tcc-note">Read-only system. No ACT records, groups, notes, appointments, tiers, or customer data are changed.</div>', unsafe_allow_html=True)

territory_accounts = accounts.copy()
if selected_territory == "Arizona — Statewide":
    state = territory_accounts.get("state", pd.Series("", index=territory_accounts.index)).fillna("").astype(str).str.upper()
    shipping_state = territory_accounts.get("shipping_state", pd.Series("", index=territory_accounts.index)).fillna("").astype(str).str.upper()
    territory_accounts = territory_accounts[
        state.eq("AZ") | shipping_state.eq("AZ") | territory_accounts["territory"].isin(["Phoenix", "Tucson"])
    ]
elif selected_territory != "All Territories":
    territory_accounts = territory_accounts[territory_accounts["territory"] == selected_territory]

canonical_statuses = [value for value in selected_classes if value in {"A", "B", "C", "NO SALES"}]
if "ACT O" in selected_classes:
    canonical_statuses.append("O")
vegas_opportunity_view = selected_territory == "Las Vegas"
if vegas_opportunity_view and "O" not in canonical_statuses:
    canonical_statuses.append("O")
filtered = territory_accounts[territory_accounts["status_code"].isin(canonical_statuses)].copy()
wholesale_keys = set()
if not wholesaler_opportunities.empty:
    wholesale_keys.update(wholesaler_opportunities["account_key"].fillna("").astype(str))
    wholesale_keys.update(
        key for key in wholesaler_opportunities["act_o_match"].fillna("").astype(str) if key
    )
    wholesale_keys.discard("")
if wholesale_keys:
    filtered = filtered[~filtered["account_key"].astype(str).isin(wholesale_keys)].copy()

filtered_competitors = scope_competitors(
    competitor_opportunities,
    selected_territory,
    selected_arizona_region,
)
if "COMP" not in selected_classes:
    filtered_competitors = filtered_competitors.iloc[0:0]

filtered_wholesalers = scope_wholesalers(
    wholesaler_opportunities,
    selected_territory,
    selected_arizona_region,
)
if "WHOLESALE" not in selected_classes:
    filtered_wholesalers = filtered_wholesalers.iloc[0:0]

if search.strip():
    needle = search.strip().lower()
    filtered = filtered[
        filtered["account"].str.lower().str.contains(needle, na=False)
        | filtered["city"].str.lower().str.contains(needle, na=False)
    ]
    if not filtered_competitors.empty:
        filtered_competitors = filtered_competitors[
            filtered_competitors["account"].str.lower().str.contains(needle, na=False)
            | filtered_competitors["city"].str.lower().str.contains(needle, na=False)
        ]
    if not filtered_wholesalers.empty:
        filtered_wholesalers = filtered_wholesalers[
            filtered_wholesalers["account"].str.lower().str.contains(needle, na=False)
            | filtered_wholesalers["city"].str.lower().str.contains(needle, na=False)
            | filtered_wholesalers["buyers"].map(lambda value: needle in " ".join(value).lower() if isinstance(value, tuple) else False)
        ]

map_filtered = pd.concat([filtered, filtered_competitors, filtered_wholesalers], ignore_index=True, sort=False)
summary = scorecards[scorecards["territory"] == selected_territory]
if summary.empty:
    summary = build_territory_scorecards(territory_accounts)
    summary = summary[summary["territory"] == "All Territories"]
row = summary.iloc[0] if not summary.empty else pd.Series(dtype=object)

cockpit, map_tab, accounts_tab, trends_tab, opportunities_tab, coverage_tab, forward_tab, readiness_tab, monday_tab, schedule_tab, trip_tab, deployment_tab, quality_tab, rep_tab = st.tabs(
    ["Cockpit", "Map", "Accounts", "Sales Trends", "Prospecting", "Coverage", "Forward Calendar", "Trip Readiness", "Monday Calls", "Schedule", "Trip Builder", "Deployment Compare", "Data Quality", "Rep Mode"]
)

with cockpit:
    c1, c2, c3, c4, c5, c6, c7 = st.columns(7)
    c1.metric("Current Sales", money(float(row.get("current_sales", 0))))
    c2.metric("Current Accounts", str(int(row.get("current_accounts", 0))))
    c3.metric("Competitor-backed", str(len(filtered_competitors)))
    c4.metric("Wholesalers", str(len(filtered_wholesalers)))
    c5.metric("ACT-only (O)", str(int(row.get("opportunities", 0))))
    c6.metric("Active Penetration", f"{float(row.get('active_penetration_pct', 0)):.1f}%")
    c7.metric("Route Ready", str(int(row.get("route_ready", 0))))
    if selected_territory == "All Territories" and history_summary.get("status") == "SUCCESS":
        y1, y2, y3, y4, y5 = st.columns(5)
        y1.metric("2024 Full Year", money(float(history_summary.get("provisional_2024_full_year", 0))))
        y2.metric("2025 Full Year", money(float(history_summary.get("provisional_2025_full_year", 0))))
        y3.metric("2026 YTD", money(float(history_summary.get("provisional_2026_ytd", 0))), f"{float(history_summary.get('pct_of_full_2025_attained', 0)):.1f}% of full 2025")
        y4.metric("2026 Directional Pace", money(float(history_summary.get("straight_line_2026_projection", 0))))
        y5.metric("Pace vs 2025", f"{float(history_summary.get('projected_vs_2025_pct', 0)):+.1f}%")
        row_projection = float(pd.to_numeric(sales_history.loc[sales_history["included_in_provisional_total"].eq("YES"), "straight_line_2026_projection"], errors="coerce").fillna(0).sum())
        projection_variance = row_projection - float(history_summary.get("straight_line_2026_projection", 0))
        st.caption(
            f"As of {history_summary.get('as_of', 'Unknown')} · Straight-line pace is directional, not seasonally adjusted. "
            f"Account-row rounding variance: ${projection_variance:+.2f}."
        )
    overlay_current = filtered.iloc[0:0].copy()
    if "match_status" in filtered.columns:
        overlay_current = filtered[
            filtered["match_status"].eq(NEW_LEDGER_MATCH) & filtered["is_current"].astype(bool)
        ].copy()
    overlay_count = int(len(overlay_current))
    overlay_sales = float(pd.to_numeric(overlay_current.get("current_sales", pd.Series(dtype=float)), errors="coerce").fillna(0).sum()) if overlay_count else 0.0
    overlay_as_of = history_summary.get("new_ledger_as_of") or "unknown"
    st.metric(
        "New ledger (out of master)",
        str(overlay_count),
        f"${overlay_sales:,.2f} YTD · as of {overlay_as_of}",
        delta_color="off",
    )
    st.caption(
        f"New ledger (out of master): {overlay_count} accounts · ${overlay_sales:,.2f} YTD · as of {overlay_as_of}. "
        "Supplemental current only; not included in the 2024/2025/2026 analysis headlines."
    )
    if overlay_count > 0:
        overlay_display = overlay_current[[
            "account", "territory", "status_code", "current_sales", "account_role", "trend",
        ]].copy()
        overlay_display["account_role"] = overlay_display["account_role"].map(
            lambda value: "Call-only" if str(value or "").lower().startswith("call-only") else "Field-current"
        )
        overlay_display["current_sales"] = overlay_display["current_sales"].map(lambda value: f"${float(value):,.2f}")
        overlay_display = overlay_display.rename(columns={
            "account": "Account",
            "territory": "Territory",
            "status_code": "Class",
            "current_sales": "2026 YTD",
            "account_role": "Call-only vs field-current",
            "trend": "Trend",
        }).sort_values(["Territory", "Account"])
        st.dataframe(overlay_display, width="stretch", hide_index=True)
    failed_checks = reconciliation[reconciliation["status"] == "FAIL"]
    if not failed_checks.empty:
        st.error(f"Reconciliation failed: {len(failed_checks)} invariant(s) are out of balance. Review the exact differences below.")
    with st.expander("Source authority, freshness, and reconciliation", expanded=not failed_checks.empty):
        st.markdown(
            f"**Current membership:** Shipping-backed master · `{MASTER_PATH}` · modified `{source_modified(MASTER_PATH)}`  \n"
            f"**Performance and tier:** canonical 2024–2026 analysis · `{SALES_HISTORY_MANIFEST}` · modified `{source_modified(SALES_HISTORY_MANIFEST)}`  \n"
            f"**Legacy running ledger (superseded for money/tier):** `{LEDGER_PATH}` · modified `{source_modified(LEDGER_PATH)}`  \n"
            f"**New ledger (out of master):** `{NEW_ACCOUNTS_PATH}` · modified `{source_modified(NEW_ACCOUNTS_PATH)}`  \n"
            f"**New-ledger transactions:** `{TRANSACTIONS_PATH}` · modified `{source_modified(TRANSACTIONS_PATH)}`  \n"
            f"**New-ledger report state:** `{REPORT_STATE_PATH}` · modified `{source_modified(REPORT_STATE_PATH)}`  \n"
            f"**Geographic universe:** ACT group cache · refreshed `{latest_refresh()}`  \n"
            f"**Sunday territory source:** {territory_metadata.get('source', 'Unknown')} · refreshed `{latest_territory_refresh()}` · issues `{len(territory_issues)}`  \n"
            "**Non-additive rule:** overlapping route zones and flex memberships are deduplicated by stable account key; branch totals must not be added."
        )
        st.dataframe(reconciliation, width="stretch", hide_index=True)
    st.subheader("Territory scorecards")
    score_display = scorecards.rename(columns={
        "territory": "Territory", "universe_accounts": "ACT Universe",
        "current_accounts": "Current", "opportunities": "O",
        "active_penetration_pct": "Active %", "current_sales": "Sales",
        "tier_a": "A", "tier_b": "B", "tier_c": "C", "tier_no_sales": "NO SALES", "route_ready": "Route Ready",
    }).copy()
    score_display["Sales"] = score_display["Sales"].map(lambda value: f"${value:,.2f}")
    st.dataframe(score_display, width="stretch", hide_index=True)
    current = filtered[filtered["is_current"]].sort_values("current_sales", ascending=False)
    st.subheader("Highest-value current accounts")
    st.dataframe(display_trajectory(current.head(15)), width="stretch", hide_index=True)

with map_tab:
    st.subheader(f"{selected_territory} map")
    render_map(map_filtered)
    st.dataframe(display_accounts(map_filtered.sort_values(["status_code", "current_sales"], ascending=[True, False])), width="stretch", hide_index=True)

with accounts_tab:
    st.subheader("Account 360")
    current_rows = filtered.sort_values(["is_current", "current_sales", "account"], ascending=[False, False, True])
    if current_rows.empty:
        st.info("No accounts match the current filter.")
    else:
        options = current_rows["account_key"].tolist()
        labels = current_rows.set_index("account_key")["account"].to_dict()
        selected_key = st.selectbox("Account", options, format_func=lambda key: labels.get(key, key))
        detail = current_rows[current_rows["account_key"] == selected_key].iloc[0]
        d1, d2, d3, d4 = st.columns(4)
        d1.metric("2024", f"{detail['tier_2024']} · {history_amount_display(detail, 'sales_2024')}")
        d2.metric("2025", f"{detail['tier_2025']} · {history_amount_display(detail, 'sales_2025')}")
        d3.metric("2026 YTD", f"{detail['tier_2026_ytd']} · {history_amount_display(detail, 'sales_2026_ytd')}")
        d4.metric("2026 Pace", f"{detail['projected_tier_2026']} · {history_amount_display(detail, 'projected_sales_2026')}")
        shipping_location = ", ".join(value for value in [detail["shipping_address"], detail["shipping_city"], detail["shipping_state"], detail["shipping_zip"]] if value)
        act_location = ", ".join(value for value in [detail["act_address"], detail["act_city"], detail["act_state"], detail["act_zip"]] if value)
        if detail["match_status"] in {"REVIEW", "UNMATCHED"}:
            st.warning("Verification required: Shipping identity/address remains visible and is not silently replaced by ACT enrichment.")
        st.write({
            "Stable account key": detail["account_key"],
            "Territory": detail["territory"],
            "Route zones": " / ".join(detail["route_zones"]),
            "Flex membership": "YES — intentional overlapping route-zone account" if detail["is_flex"] else "NO",
            "Shipping address": shipping_location or "Not available",
            "ACT address": act_location or "Not matched / not available",
            "Routing address": ", ".join(value for value in [detail["address"], detail["city"], detail["state"], detail["zip"]] if value),
            "ACT status": detail["act_status"] or "Not specified",
            "Shipping-to-ACT match": detail["match_status"],
            "Role": detail["account_role"],
            "Tier path": detail["tier_path"],
            "Historical A/B protection": "YES — do not judge this account only by incomplete-year YTD" if detail["historical_protection"] else "NO",
            "Trend": detail["trend"] or "No history classification",
            "Recommended action": detail["recommended_action"] or "No history action",
            "Scope": detail["scope_class"] or "Not classified",
            "Status reason": detail["status_reason"] or "Not specified",
            "Evidence": detail["evidence_source"] or "Not specified",
            "Selection meaning": {"A": "Protected current account", "B": "Regular current coverage", "C": "Rotational current coverage", "NO SALES": "Current account with no positive sales", "O": "ACT-only opportunity/review candidate"}[detail["status_code"]],
        })
        st.subheader("Filtered account ledger")
        st.dataframe(display_trajectory(current_rows), width="stretch", hide_index=True)

with trends_tab:
    st.subheader("Three-year trajectory and action queues")
    st.caption("Tier path is 2024 full year → 2025 full year → 2026 raw YTD → 2026 straight-line annualized pace. Historical A/B accounts remain protected even when raw YTD is C.")
    if sales_history.empty:
        st.error("Canonical sales history is missing. Trend queues are unavailable.")
    else:
        queues = build_action_queues(sales_history)
        queue_counts = history_summary.get("queue_counts", {})
        q1, q2, q3, q4, q5, q6 = st.columns(6)
        q1.metric("Growth", str(queue_counts.get("growth", len(queues["Growth"]))))
        q2.metric("Decline", str(queue_counts.get("decline", len(queues["Decline"]))))
        q3.metric("Lapsed", str(queue_counts.get("lapsed", len(queues["Lapsed"]))))
        q4.metric("Reactivated / New", str(queue_counts.get("reactivated_or_new", len(queues["Reactivated / New"]))))
        q5.metric("Dormant", str(queue_counts.get("dormant", len(queues["Dormant"]))))
        q6.metric("Known No-Recovery", str(queue_counts.get("known_nonrecovery", len(queues["Known No-Recovery"]))))
        queue_name = st.selectbox("Action queue", list(queues))
        queue = queues[queue_name].copy()
        if search.strip():
            queue = queue[queue["account"].str.contains(search.strip(), case=False, na=False)]
        queue["tier_path"] = queue.apply(history_path, axis=1)
        queue["projected_sales_2026"] = queue["straight_line_2026_projection"]
        queue["historical_protection"] = queue["tier_2024"].isin(["A", "B"]) | queue["tier_2025"].isin(["A", "B"])
        if queue.empty:
            st.info("No accounts in this queue match the current search.")
        else:
            sort_column = "projected_vs_2025_pct" if queue_name == "Decline" else "sales_2026_ytd"
            st.dataframe(display_trajectory(queue.sort_values(sort_column, ascending=queue_name == "Decline")), width="stretch", hide_index=True)
            st.download_button("Export selected action queue", safe_csv_bytes(queue), f"sales_{queue_name.lower().replace(' ', '_').replace('/', '_')}.csv", "text/csv")

with opportunities_tab:
    st.subheader("Wholesale hunt")
    st.caption(
        "Named wholesale houses to open. Separate from COMP retail locators and from A/B/C current accounts. "
        "Shipping-current matches stay on their revenue class and never appear here. Toggle WHOLESALE in Account classes."
    )
    if wholesaler_error:
        st.warning(f"Wholesale hunt list is unavailable: {wholesaler_error}")
    if filtered_wholesalers.empty:
        st.info("No wholesale hunt targets match the current territory, class, and search filters.")
    else:
        wholesale_display = filtered_wholesalers.copy()
        wholesale_display["buyers"] = wholesale_display["buyers"].map(
            lambda value: " / ".join(value) if isinstance(value, tuple) else str(value)
        )
        st.dataframe(
            wholesale_display[[
                "status_code", "account", "territory", "address", "city", "state",
                "buyers", "act_o_match", "opportunity_reason",
            ]].rename(columns={
                "status_code": "Class", "account": "House", "territory": "Territory",
                "address": "Address", "city": "City", "state": "State",
                "buyers": "Buyers", "act_o_match": "ACT Match",
                "opportunity_reason": "Why It Is Here",
            }),
            width="stretch",
            hide_index=True,
        )
        st.download_button(
            "Export wholesale hunt queue",
            safe_csv_bytes(filtered_wholesalers),
            "wholesale_hunt.csv",
            "text/csv",
        )

    st.subheader("Competitor-backed opportunities")
    st.caption(
        "Qualified stores appear only when at least two independent first-party competitor locators agree on the physical location and no Shipping-current account match is found. "
        "COMP Territory labels are Arizona, Southern California, Northern California, and Colorado. L.A. and San Diego are route zones, not COMP Territory labels."
    )
    if competitor_error:
        st.warning(f"Competitor research cache is unavailable: {competitor_error}")
    elif not competitor_metadata:
        st.warning("No competitor research cache is available. Run the competitor refresh (AZ + CA + CO).")
    else:
        st.caption(
            f"{competitor_metadata.get('scope', 'AZ + CA + CO')} evidence refreshed {competitor_metadata.get('observed_at', 'Unknown')} · "
            f"{competitor_metadata.get('evidence_count', 0)} source records · "
            + " · ".join(f"{brand} {count}" for brand, count in competitor_metadata.get("source_counts", {}).items())
        )
        if competitor_age_days is None:
            st.warning("Competitor evidence has no valid observation timestamp; refresh before using it for planning.")
        elif competitor_age_days > 14:
            st.warning(f"Competitor evidence is {competitor_age_days:.0f} days old. Refresh before relying on it for route planning.")
    if filtered_competitors.empty:
        st.info("No competitor-backed prospects match the current territory, region, class, and search filters.")
    else:
        prospect_display = filtered_competitors.copy()
        prospect_display["competitor_brands"] = prospect_display["competitor_brands"].map(lambda value: " / ".join(value))
        prospect_display["source_urls"] = prospect_display["source_urls"].map(lambda value: " | ".join(value))
        st.dataframe(
            prospect_display[[
                "status_code", "account", "territory", "arizona_region", "address", "city", "confidence",
                "competitor_count", "competitor_brands", "act_o_match", "opportunity_reason",
                "last_observed_at", "source_urls",
            ]].rename(columns={
                "status_code": "Class", "account": "Prospect", "territory": "Territory",
                "arizona_region": "Arizona Region",
                "address": "Address", "city": "City", "confidence": "Confidence",
                "competitor_count": "Competitor Count", "competitor_brands": "Competitor Evidence",
                "act_o_match": "ACT O Match", "opportunity_reason": "Why It Qualifies",
                "last_observed_at": "Last Observed", "source_urls": "Evidence URLs",
            }),
            width="stretch",
            hide_index=True,
        )
        st.download_button(
            "Export competitor-backed queue",
            safe_csv_bytes(filtered_competitors),
            "competitor_opportunities.csv",
            "text/csv",
        )

    st.subheader("ACT-only database cleanup")
    st.caption("These are ACT geographic contacts that are not current Shipping-backed accounts. They remain a separate cleanup layer and are not treated as verified opportunities.")
    act_cleanup = territory_accounts[
        ~territory_accounts["is_current"].fillna(False).astype(bool)
        & territory_accounts["status_code"].eq("O")
        & territory_accounts["territory"].ne("Las Vegas")
    ].sort_values(["act_status", "account"])
    if wholesale_keys:
        act_cleanup = act_cleanup[~act_cleanup["account_key"].astype(str).isin(wholesale_keys)]
    if "ACT O" not in selected_classes:
        act_cleanup = act_cleanup.iloc[0:0]
    if search.strip():
        act_cleanup = act_cleanup[
            act_cleanup["account"].str.contains(search.strip(), case=False, na=False)
            | act_cleanup["city"].str.contains(search.strip(), case=False, na=False)
        ]
    if act_cleanup.empty:
        st.info("No ACT-only cleanup records match the current territory and search.")
    else:
        st.dataframe(display_accounts(act_cleanup), width="stretch", hide_index=True)
        st.download_button("Export ACT-only cleanup queue", safe_csv_bytes(act_cleanup), "act_only_cleanup.csv", "text/csv")

    vegas_opportunities = territory_accounts[
        territory_accounts["territory"].eq("Las Vegas")
        & ~territory_accounts["is_current"].fillna(False).astype(bool)
        & territory_accounts["status_code"].eq("O")
    ].sort_values(["city", "account"])
    show_vegas_layer = vegas_opportunity_view or "ACT O" in selected_classes
    if search.strip() and not vegas_opportunities.empty:
        vegas_opportunities = vegas_opportunities[
            vegas_opportunities["account"].str.contains(search.strip(), case=False, na=False)
            | vegas_opportunities["city"].str.contains(search.strip(), case=False, na=False)
        ]
    if show_vegas_layer:
        st.subheader("Las Vegas opportunity layer")
        st.caption("ACT **LAS VEGAS** group. One current open account anchors the stop. Everyone else is a zero-sales prospect for the two-day AZ/LV home-week excursion — not a dedicated outbound week.")
        if vegas_opportunities.empty:
            st.info("No Las Vegas ACT-group prospects match the current filter.")
        else:
            st.dataframe(display_accounts(vegas_opportunities), width="stretch", hide_index=True)
            st.download_button(
                "Export Las Vegas opportunity layer",
                safe_csv_bytes(vegas_opportunities),
                "las_vegas_opportunities.csv",
                "text/csv",
            )

with coverage_tab:
    st.subheader("Coverage and cadence")
    st.caption("Verified field history comes only from ACT notes with explicit in-person language such as “Met with” or “Stopped by.” Calls, appointment-setting notes, and ambiguous prose do not count as visits.")
    st.info("Normal operating policy: every current account is seen about every six weeks. A/B/C affects sales priority—not the field-visit interval.")
    field_cadence_days = int(st.number_input("Field cadence days", min_value=1, max_value=365, value=42))
    cadence_days = {"A": field_cadence_days, "B": field_cadence_days, "C": field_cadence_days, "NO SALES": field_cadence_days}
    try:
        visit_history, coverage_status, note_metadata = load_coverage_snapshot(
            str(NOTE_CACHE),
            path_signature(NOTE_CACHE),
            accounts,
            cadence_days,
            date.today(),
        )
        if not note_metadata:
            raise ValueError("No ACT note cache is available")
    except Exception as exc:
        st.warning(f"Coverage history is unavailable: {exc}. Use Refresh ACT data in the sidebar.")
        visit_history = pd.DataFrame()
        coverage_status = pd.DataFrame()
    if not coverage_status.empty:
        future_meetings = all_schedule[
            all_schedule["is_field_appointment"].astype(bool)
            & ~all_schedule["is_cleared"].astype(bool)
            & all_schedule["account_key"].astype(str).ne("")
        ] if not all_schedule.empty else pd.DataFrame()
        if not future_meetings.empty:
            next_meeting = future_meetings.groupby("account_key")["local_date"].min().rename("next_act_meeting")
            coverage_status = coverage_status.merge(next_meeting, on="account_key", how="left")
        else:
            coverage_status["next_act_meeting"] = ""
        coverage_status["next_act_meeting"] = coverage_status["next_act_meeting"].fillna("")
        cadence_summary = build_territory_cadence_summary(
            coverage_status,
            accounts_per_day=5,
            field_days_per_trip=4,
        )
        if selected_territory == "All Territories":
            scoped_coverage = coverage_status
        elif selected_territory == "Arizona — Statewide":
            scoped_coverage = coverage_status[
                coverage_status["account_key"].astype(str).isin(set(territory_accounts["account_key"].astype(str)))
            ]
        else:
            scoped_coverage = coverage_status[coverage_status["territory"] == selected_territory]
        cv1, cv2, cv3, cv4, cv5 = st.columns(5)
        cv1.metric("Current accounts", str(len(scoped_coverage)))
        cv2.metric("No verified visit", str(int((scoped_coverage["coverage_state"] == "NO VERIFIED VISIT").sum())))
        cv3.metric("Overdue", str(int((scoped_coverage["coverage_state"] == "OVERDUE").sum())))
        cv4.metric("Due ≤30 days", str(int((scoped_coverage["coverage_state"] == "DUE ≤30D").sum())))
        cv5.metric("Verified visit notes", str(len(visit_history)))
        weekly_rhythm = build_weekly_coverage_rhythm(
            visit_history,
            as_of=date.today(),
            territory_calendar=territory_calendar,
        )
        baseline_text = territory_metadata.get("baseline_as_of") or territory_metadata.get("as_of")
        source_as_of = date.fromisoformat(str(baseline_text)) if baseline_text else date.today()
        source_rhythm = build_weekly_coverage_rhythm(
            visit_history,
            as_of=source_as_of,
            territory_calendar=territory_calendar,
        )
        interval_stats = revisit_interval_summary(visit_history, year=date.today().year)
        st.subheader(f"{date.today().year} out / back rhythm")
        st.caption(
            "OUT/BACK classification comes from "
            f"{territory_metadata.get('source', 'the Sunday territory source')}. "
            "ACT visit notes enrich account and field-day counts but do not decide whether a week was on the road."
        )
        r1, r2, r3, r4, r5 = st.columns(5)
        r1.metric("Six-week target", f"{field_cadence_days} days")
        r2.metric("Actual median revisit", f"{interval_stats['median_days']:.1f} days")
        source_label = f"{source_as_of:%b} {source_as_of.day}"
        r3.metric(f"Road weeks through {source_label}", str(int((source_rhythm["rhythm_state"] == "OUT").sum())))
        r4.metric(f"Home weeks through {source_label}", str(int((source_rhythm["rhythm_state"] == "BACK / HOME").sum())))
        r5.metric("Road weeks through today", str(int((weekly_rhythm["rhythm_state"] == "OUT").sum())))
        corrected_markers = territory_calendar[
            territory_calendar["raw_title"].str.upper().str.startswith("AZ")
            & ~territory_calendar["primary_territory"].eq("Arizona")
        ]
        if not corrected_markers.empty:
            corrected_text = "; ".join(
                f"{row.week_of} {row.primary_territory}"
                for row in corrected_markers.itertuples(index=False)
            )
            st.success(f"Corrected road markers honored despite AZ-based Sunday titles: {corrected_text}")
        pa_nicaragua = territory_calendar[
            territory_calendar["primary_territory"].isin(["Pennsylvania", "Nicaragua"])
            & (pd.to_datetime(territory_calendar["week_of"]).dt.date <= source_as_of)
        ]
        if not pa_nicaragua.empty:
            included_text = "; ".join(
                f"{row.week_of} {row.primary_territory}"
                for row in pa_nicaragua.itertuples(index=False)
            )
            st.info(f"Pennsylvania/Nicaragua road weeks included in the {int((source_rhythm['rhythm_state'] == 'OUT').sum())}-week total: {included_text}")
        recent_rhythm = " → ".join(weekly_rhythm.tail(7)["rhythm_state"].tolist())
        st.markdown("**Normal seven-week sequence:** `OUT → BACK / HOME → OUT → BACK / HOME → OUT → OUT → BACK / HOME`")
        st.markdown(f"**Latest actual seven-week sequence:** `{recent_rhythm}`")
        st.dataframe(weekly_rhythm.iloc[::-1].rename(columns={
            "week_of": "Week of", "rhythm_state": "Rhythm", "accounts_visited": "Accounts",
            "field_days": "Field days", "territories": "Visit territories",
        }), width="stretch", hide_index=True)
        st.subheader("Annual territory baseline")
        st.caption("Field days assume five accounts/day; trip count uses the normal four-day pattern. Real trips may use the calendar exceptions already supported by Trip Builder.")
        st.dataframe(cadence_summary.rename(columns={
            "territory": "Territory", "current_accounts": "Current", "no_verified_visit": "No verified visit",
            "overdue": "Overdue", "due_30d": "Due ≤30d", "annual_visit_target": "Annual visits",
            "annual_field_days": "Field days", "normal_four_day_trips": "Normal 4-day trips",
        }), width="stretch", hide_index=True)
        queue = scoped_coverage[[
            "coverage_state", "status_code", "account", "territory", "current_sales",
            "last_visit_date", "days_since_visit", "cadence_days", "next_due_date",
            "coverage_debt_days", "next_act_meeting", "annual_visit_target",
        ]].copy()
        queue["current_sales"] = queue["current_sales"].map(lambda value: f"${float(value):,.2f}")
        st.subheader("Coverage queue")
        st.dataframe(queue.rename(columns={
            "coverage_state": "Coverage", "status_code": "A/B/C", "account": "Account",
            "territory": "Territory", "current_sales": "Sales", "last_visit_date": "Last verified visit",
            "days_since_visit": "Days since", "cadence_days": "Cadence days", "next_due_date": "Next due",
            "coverage_debt_days": "Debt days", "next_act_meeting": "Next ACT meeting",
            "annual_visit_target": "Annual target",
        }), width="stretch", hide_index=True)
        evidence_options = scoped_coverage["account_key"].tolist()
        if evidence_options:
            evidence_names = scoped_coverage.set_index("account_key")["account"].to_dict()
            evidence_key = st.selectbox(
                "Visit evidence account",
                evidence_options,
                format_func=lambda key: evidence_names.get(key, key),
                key="coverage_evidence_account",
            )
            evidence = visit_history[visit_history["account_key"] == evidence_key].sort_values("visit_date", ascending=False).head(10)
            if evidence.empty:
                st.info("No explicit in-person visit note was found for this account.")
            else:
                st.dataframe(evidence[["visit_date", "visit_time", "evidence"]].rename(columns={
                    "visit_date": "Date", "visit_time": "Time", "evidence": "ACT note evidence",
                }), width="stretch", hide_index=True)
        st.download_button(
            "Export coverage queue",
            safe_csv_bytes(queue),
            "territory_coverage_queue.csv",
            "text/csv",
        )

with forward_tab:
    st.subheader("Forward Territory Calendar")
    st.caption(f"Read-only projection. Sunday source: {territory_metadata.get('source', 'Unknown')}. Existing ACT markers and local corrections are preserved; missing weeks extend the normal out/back/out/back/out/out/back rhythm and regular road rotation.")
    if not territory_issues.empty:
        st.warning(f"{len(territory_issues)} Sunday territory source issue(s) require review. Nothing was written to ACT.")
        st.dataframe(territory_issues, width="stretch", hide_index=True)
    local_corrections = territory_calendar[territory_calendar.get("source_status", pd.Series(index=territory_calendar.index, dtype=str)).eq("LOCALLY CORRECTED")]
    if not local_corrections.empty:
        with st.expander(f"Human-corrected ACT Sunday markers ({len(local_corrections)})"):
            st.dataframe(local_corrections[[
                "week_of", "raw_title", "primary_territory", "correction_reason", "source_task_id",
            ]].rename(columns={
                "week_of": "Sunday", "raw_title": "Raw ACT title", "primary_territory": "Corrected territory",
                "correction_reason": "Why", "source_task_id": "ACT task ID",
            }), width="stretch", hide_index=True)
    default_through = date(date.today().year + 1, 1, 31)
    plan_through = st.date_input("Plan through", value=default_through, min_value=date.today(), key="forward_plan_through")
    if territory_calendar_error:
        st.error(f"Forward calendar source could not be loaded: {territory_calendar_error}")
        forward_plan = pd.DataFrame()
    elif coverage_status.empty:
        st.warning("Forward calendar needs the coverage cache. Use Refresh ACT data in the sidebar.")
        forward_plan = pd.DataFrame()
    else:
        try:
            forward_plan = build_forward_calendar(
                territory_calendar,
                coverage=coverage_status,
                schedule=all_schedule,
                as_of=date.today(),
                through=plan_through,
            )
        except Exception as exc:
            st.error(f"Forward calendar projection failed: {exc}")
            forward_plan = pd.DataFrame()
    if not forward_plan.empty:
        f1, f2, f3, f4 = st.columns(4)
        f1.metric("Booked weeks", str(int((forward_plan["plan_status"] == "BOOKED").sum())))
        f2.metric("Projected weeks", str(int((forward_plan["plan_status"] == "PROJECTED").sum())))
        f3.metric("Vacation weeks", str(int((forward_plan["plan_status"] == "VACATION").sum())))
        f4.metric("OUT weeks", str(int((forward_plan["rhythm_state"] == "OUT").sum())))
        f5, f6, f7 = st.columns(3)
        f5.metric("BACK / HOME", str(int((forward_plan["rhythm_state"] == "BACK / HOME").sum())))
        f6.metric("Booked rhythm exceptions", str(int(forward_plan["rhythm_exception"].astype(bool).sum())))
        f7.metric("Holiday collisions", str(int(forward_plan["holiday_collision"].astype(str).ne("").sum())))
        overloaded = forward_plan[forward_plan["due_accounts"] > 20]
        if not overloaded.empty:
            st.warning(f"{len(overloaded)} week(s) have more than 20 accounts due in the assigned territory. Those weeks need split coverage, lower stop targets, or an additional trip.")
        vacation_weeks = forward_plan[forward_plan["plan_status"].eq("VACATION")]
        if not vacation_weeks.empty:
            vacation_text = "; ".join(
                f"{row.week_of} {row.holiday_collision}"
                for row in vacation_weeks.itertuples(index=False)
            )
            st.success(f"Normal home vacation pauses the road rotation, then resumes it in January: {vacation_text}")
        holiday_weeks = forward_plan[
            forward_plan["holiday_collision"].astype(str).ne("")
            & ~forward_plan["plan_status"].eq("VACATION")
        ]
        if not holiday_weeks.empty:
            holiday_text = "; ".join(
                f"{row.week_of} {row.holiday_collision} ({row.primary_territory})"
                for row in holiday_weeks.itertuples(index=False)
            )
            st.warning(f"Holiday collisions are flagged, not silently moved: {holiday_text}")
        display_forward = forward_plan[[
            "week_of", "plan_status", "rhythm_state", "primary_territory", "excursion", "due_accounts",
            "fixed_meetings", "holiday_collision", "trip_start", "trip_end", "rhythm_exception", "reason", "overlay",
            "source_status", "correction_reason", "raw_title",
        ]].copy()
        display_forward["rhythm_exception"] = display_forward["rhythm_exception"].map(lambda value: "EXCEPTION" if bool(value) else "")
        st.dataframe(display_forward.rename(columns={
            "week_of": "Sunday", "plan_status": "Status", "rhythm_state": "Rhythm",
            "primary_territory": "Territory", "excursion": "AZ excursion", "due_accounts": "Accounts due by week-end",
            "fixed_meetings": "ACT meetings", "holiday_collision": "Holiday", "trip_start": "Normal field start", "trip_end": "Normal field end",
            "rhythm_exception": "Rhythm exception", "reason": "Why", "overlay": "Event / overlay",
            "source_status": "Source", "correction_reason": "Correction provenance", "raw_title": "Raw ACT Sunday title",
        }), width="stretch", hide_index=True)
        out_options = forward_plan[
            forward_plan["rhythm_state"].eq("OUT")
            & forward_plan["trip_start"].astype(str).ne("")
            & (pd.to_datetime(forward_plan["trip_start"], errors="coerce").dt.date >= date.today())
        ]["week_of"].tolist()
        if out_options:
            forward_lookup = forward_plan.set_index("week_of")
            selected_forward_week = st.selectbox(
                "Send week to Trip Builder",
                out_options,
                format_func=lambda week: f"{week} · {forward_lookup.loc[week, 'primary_territory']} · {forward_lookup.loc[week, 'plan_status']}",
                key="forward_selected_week",
            )
            if st.button("Load selected week into Trip Builder", key="forward_to_trip"):
                selected_row = forward_lookup.loc[selected_forward_week]
                apply_trip_handoff(
                    st.session_state,
                    field_start=date.fromisoformat(str(selected_row["trip_start"])),
                    primary=str(selected_row["primary_territory"]),
                )
                st.success(f"Loaded {selected_row['trip_start']} · {selected_row['primary_territory']} into Trip Builder. Open the Trip Builder tab to inspect and route it.")
        st.download_button(
            "Export forward calendar",
            safe_csv_bytes(display_forward),
            "territory_forward_calendar.csv",
            "text/csv",
        )

with readiness_tab:
    st.subheader("Trip Readiness")
    st.caption("Fail-closed road-warrior checklist. ACT remains the calendar; this surface only proves whether territory, meetings, flights, hotel, ground transport, and route workload are ready.")
    if travel_cache_error:
        st.error(f"Private travel cache could not be loaded: {travel_cache_error}")
    if forward_plan.empty:
        st.info("Trip readiness needs the Forward Calendar and coverage cache.")
        readiness = pd.DataFrame()
    else:
        readiness = build_trip_readiness(forward_plan, commitments=travel_commitments)
        if not readiness.empty:
            readiness = readiness[
                pd.to_datetime(readiness["field_end"], errors="coerce").dt.date >= date.today()
            ].reset_index(drop=True)
    if not readiness.empty:
        ready1, ready2, ready3, ready4 = st.columns(4)
        ready1.metric("Upcoming road weeks", str(len(readiness)))
        ready2.metric("Ready for trip build", str(int(readiness["overall_status"].eq("READY FOR TRIP BUILD").sum())))
        ready3.metric("Travel not ready", str(int(readiness["overall_status"].eq("TRAVEL NOT READY").sum())))
        ready4.metric("Territory projected", str(int(readiness["overall_status"].eq("TERRITORY PROJECTED").sum())))
        if travel_commitments.empty:
            st.info("No confirmed reservation evidence is loaded. A mail integration can pull starred reservation emails from an authenticated mailbox and update the private cache; confirmation codes are intentionally never stored.")
        else:
            st.success(f"Private reservation evidence refreshed: {travel_metadata.get('refreshed_at', 'Unknown')} · {len(travel_commitments)} commitment(s)")
        readiness_options = readiness["week_of"].tolist()
        readiness_lookup = readiness.set_index("week_of")
        selected_readiness_week = st.selectbox(
            "Readiness week",
            readiness_options,
            format_func=lambda week: f"{week} · {readiness_lookup.loc[week, 'territory']} · {readiness_lookup.loc[week, 'overall_status']}",
            key="trip_readiness_week",
        )
        selected_readiness = readiness_lookup.loc[selected_readiness_week]
        st.markdown(f"### {selected_readiness_week} · {selected_readiness['territory']} · {selected_readiness['overall_status']}")
        checklist = pd.DataFrame([
            {"Requirement": "Territory marker", "Status": selected_readiness["plan_status"], "Evidence": selected_readiness["territory_source"]},
            {"Requirement": "ACT appointments", "Status": selected_readiness["appointment_status"], "Evidence": "Read-only ACT schedule"},
            {"Requirement": "Flight", "Status": selected_readiness["flight_status"], "Evidence": selected_readiness["flight_provider"]},
            {"Requirement": "Hotel", "Status": selected_readiness["hotel_status"], "Evidence": selected_readiness["hotel_provider"]},
            {"Requirement": "Ground transport", "Status": selected_readiness["ground_status"], "Evidence": selected_readiness["ground_provider"]},
            {"Requirement": "Event commitment", "Status": selected_readiness["event_status"], "Evidence": selected_readiness["event_provider"] or "Sunday overlay / private reservation cache"},
            {"Requirement": "Coverage workload", "Status": selected_readiness["route_status"], "Evidence": "42-day account cadence"},
        ])
        st.dataframe(checklist, width="stretch", hide_index=True)
        week_commitments = travel_commitments[travel_commitments["week_of"].astype(str).eq(selected_readiness_week)] if not travel_commitments.empty else pd.DataFrame()
        if not week_commitments.empty:
            st.dataframe(week_commitments, width="stretch", hide_index=True)
        if st.button("Load readiness week into Trip Builder", key="readiness_to_trip"):
            apply_trip_handoff(
                st.session_state,
                field_start=date.fromisoformat(str(selected_readiness["field_start"])),
                primary=str(selected_readiness["territory"]),
            )
            st.success(f"Loaded {selected_readiness['field_start']} · {selected_readiness['territory']} into Trip Builder. ACT remains unchanged.")
        st.download_button(
            "Export trip readiness",
            safe_csv_bytes(readiness),
            "territory_trip_readiness.csv",
            "text/csv",
        )

with monday_tab:
    st.subheader("Monday Call Day")
    st.caption("Read-only operating queue. Calls use Jimmy's Arizona clock, not each customer's timezone. Monday combines next-week planning calls with three-week follow-up calls, then shows every existing ACT Call that falls outside those two systematic scopes as overflow/backlog—not as an error.")
    today = date.today()
    next_monday = today + timedelta(days=(7 - today.weekday()) % 7)
    call_monday = st.date_input("Call-day Monday", value=next_monday, key="call_day_monday", help="Scope anchor. A holiday Monday uses Tuesday for call recommendations, without changing ACT.")
    if call_monday.weekday() != 0:
        st.error("Call-day date must be a Monday.")
        call_queue = pd.DataFrame()
        call_metadata = {}
    elif territory_calendar_error:
        st.error(f"Monday call rotation could not load the territory calendar: {territory_calendar_error}")
        call_queue = pd.DataFrame()
        call_metadata = {}
    else:
        try:
            call_forward_plan = build_forward_calendar(
                territory_calendar,
                coverage=coverage_status,
                schedule=all_schedule,
                as_of=call_monday - timedelta(days=22),
                through=call_monday + timedelta(days=13),
            )
            call_queue, call_metadata = build_monday_call_queue(
                call_forward_plan,
                accounts=accounts,
                schedule=all_schedule,
                monday=call_monday,
            )
        except Exception as exc:
            st.error(f"Monday call queue failed: {exc}")
            call_queue = pd.DataFrame()
            call_metadata = {}
    effective_call_date = call_metadata.get("effective_call_date", call_monday.isoformat())
    call_day_label = "Tuesday" if call_metadata.get("holiday") else "Monday"
    if call_metadata.get("holiday"):
        st.warning(
            f"{call_metadata['holiday']}: call day is Tuesday {effective_call_date}; territory scopes remain anchored to Monday {call_monday}. "
            f"{call_metadata['unmoved_monday_calls']} open ACT Calls remain on the holiday Monday and are retained below for review; "
            f"{call_metadata['effective_day_scheduled_calls']} are already on Tuesday. Recommendations only—ACT has not been moved."
        )
    if call_metadata:
        st.info(
            f"Next-week planning: **{call_metadata['planning_territory']}** ({call_metadata['next_week']}) · "
            f"Three-week follow-up: **{call_metadata['followup_territory']}** ({call_metadata['followup_week']})"
        )
        call_minutes = int(call_metadata["scheduled_calls"]) * 10
        c1, c2, c3, c4, c5, c6 = st.columns(6)
        c1.metric("ACT Calls Monday + Tuesday" if call_metadata.get("holiday") else "ACT Calls Monday", str(call_metadata["scheduled_calls"]))
        c2.metric("Systematic targets", str(call_metadata["recommended_targets"]))
        c3.metric("Overlap targets", str(call_metadata["overlap_targets"]))
        c4.metric("Unscheduled targets", str(call_metadata["unscheduled_targets"]))
        c5.metric("Overflow / backlog", str(call_metadata["overflow_calls"]))
        c6.metric("10-minute call load", f"{call_minutes // 60}h {call_minutes % 60:02d}m")
        if call_metadata["overlap_targets"]:
            st.success(f"{call_metadata['overlap_targets']} account(s) belong to both next-week planning and three-week follow-up. They appear once with both reasons.")
        if call_metadata["overflow_calls"]:
            st.warning(f"{call_metadata['overflow_calls']} existing ACT Call(s) are outside the normal next-week/three-week rotation. Keep them visible as overlap, carryover, or backlog until reviewed Monday.")
    if call_metadata.get("planning_territory") == "Arizona":
        try:
            az_board, az_board_meta = build_arizona_call_board(
                accounts,
                schedule=all_schedule,
                monday=call_monday,
            )
        except Exception as exc:
            st.error(f"Arizona numbered call board failed: {exc}")
            az_board = pd.DataFrame()
            az_board_meta = {}
        if az_board_meta:
            st.subheader("Arizona numbered call board")
            st.caption("4 days × 4 stops (10/12/2/4), Phoenix metro current first, hold block second, O held, read-only.")
            az1, az2, az3, az4 = st.columns(4)
            az1.metric("Phoenix metro current", str(az_board_meta["phoenix_metro_current_count"]))
            az2.metric("Hold", str(az_board_meta["hold_count"]))
            az3.metric("Held O", str(az_board_meta["held_o_count"]))
            az4.metric("16-slot week", str(az_board_meta["week_slots"]))
            if az_board.empty:
                st.info("No Arizona A/B/C accounts qualified for the numbered dump board.")
            else:
                st.dataframe(
                    az_board[["board_number", "board_block", "status_code", "line"]].rename(columns={
                        "board_number": "Number",
                        "board_block": "Block",
                        "status_code": "A/B/C",
                        "line": "Line",
                    }),
                    width="stretch",
                    hide_index=True,
                )
            st.download_button(
                "Export Arizona numbered call board",
                safe_csv_bytes(az_board),
                "arizona_numbered_call_board.csv",
                "text/csv",
            )
            st.download_button(
                "Export Arizona board Telegram text",
                str(az_board_meta.get("telegram_full") or "").encode("utf-8"),
                "arizona_numbered_call_board.txt",
                "text/plain",
            )
    st.subheader(f"Practical {call_day_label} capacity")
    window1, window2 = st.columns(2)
    practical_start = window1.time_input("Practical start", value=time(8, 0), key="call_optimizer_start")
    practical_end = window2.time_input("Practical end", value=time(18, 0), key="call_optimizer_end")
    if not call_queue.empty:
        scheduled_breakdown = (
            call_queue[call_queue["queue_status"].eq("ACT SCHEDULED")]
            .groupby(["call_reason", "territory"], as_index=False)
            .size()
            .sort_values("size", ascending=False, kind="stable")
        )
        st.subheader("Scheduled-call load by reason and territory")
        st.dataframe(scheduled_breakdown.rename(columns={
            "call_reason": "Reason", "territory": "Territory", "size": "ACT Calls",
        }), width="stretch", hide_index=True)
        audit_queue = call_queue
        if call_metadata.get("holiday"):
            audit_queue = call_queue[call_queue["scheduled_date"].eq(effective_call_date)]
            st.caption("Slot audit below covers Tuesday only. Unmoved holiday-Monday Calls remain in the combined review queue and proposed Tuesday workload.")
        slot_audit = analyze_scheduled_slots(audit_queue)
        cadence_span = cadence_span_minutes(slot_audit["scheduled_calls"])
        st.subheader("ACT slot audit")
        a1, a2, a3, a4 = st.columns(4)
        a1.metric("Duplicate-slot calls", str(slot_audit["duplicate_slot_calls"]))
        a2.metric("Off-pattern calls", str(slot_audit["off_pattern_calls"]))
        a3.metric("Actual scheduled span", f"{slot_audit['actual_span_minutes'] // 60}h {slot_audit['actual_span_minutes'] % 60:02d}m")
        a4.metric("Collision-free cadence", f"{cadence_span // 60}h {cadence_span % 60:02d}m")
        st.caption(f"Existing ACT span: {slot_audit['earliest_time']}–{slot_audit['latest_time']}. Valid {call_day_label} slots are ten-minute Calls at :00, :10, :30, and :40.")
        if slot_audit["duplicate_slot_calls"]:
            st.warning(f"{slot_audit['duplicate_slot_calls']} Call(s) share a time slot with another Call. The optimizer resolves those collisions in its proposed sequence without changing ACT.")
        try:
            optimized_calls, optimizer_metadata = optimize_call_day(
                call_queue,
                start=practical_start,
                end=practical_end,
            )
        except Exception as exc:
            st.error(f"Call-day optimizer failed: {exc}")
            optimized_calls = pd.DataFrame()
            optimizer_metadata = {}
        if not optimized_calls.empty and call_metadata.get("holiday"):
            optimized_calls["recommended_action"] = optimized_calls["recommended_action"].str.replace("MONDAY", "TUESDAY", regex=False)
            move_mask = optimized_calls["scheduled_date"].eq(call_monday.isoformat()) & optimized_calls["recommended_action"].eq("KEEP TUESDAY")
            optimized_calls.loc[move_mask, "recommended_action"] = "MOVE TO TUESDAY / REVIEW"
        if optimizer_metadata:
            o1, o2, o3, o4 = st.columns(4)
            o1.metric("Window capacity", str(optimizer_metadata["slot_capacity"]))
            o2.metric("Total queue", str(optimizer_metadata["queue_count"]))
            o3.metric(f"Keep / move / add {call_day_label}", str(optimizer_metadata["kept_or_added"]))
            o4.metric("Defer / review", str(optimizer_metadata["deferred"]))
            st.info("Priority order: dual-purpose overlap → next-week planning → three-week follow-up → overflow/backlog by A/B/C and sales. This is a recommendation only; ACT remains unchanged.")
        if not optimized_calls.empty:
            st.dataframe(optimized_calls[[
                "recommended_action", "proposed_date", "proposed_time", "scheduled_date", "queue_status", "call_reason",
                "account", "territory", "status_code", "current_sales", "local_time", "subject",
            ]].rename(columns={
                "recommended_action": "Recommendation", "proposed_date": "Proposed date", "proposed_time": "Proposed time", "scheduled_date": "Current ACT date",
                "queue_status": "Current queue", "call_reason": "Reason", "account": "Account",
                "territory": "Territory", "status_code": "A/B/C/O", "current_sales": "Current sales",
                "local_time": "Current ACT time", "subject": "ACT subject",
            }), width="stretch", hide_index=True)
            st.download_button(
                f"Export optimized {call_day_label} plan",
                safe_csv_bytes(optimized_calls),
                f"optimized_call_plan_{effective_call_date}.csv",
                "text/csv",
            )
        status_options = call_queue["queue_status"].drop_duplicates().tolist()
        reason_options = call_queue["call_reason"].drop_duplicates().tolist()
        q1, q2 = st.columns(2)
        selected_queue_status = q1.multiselect("Queue status", status_options, default=status_options)
        selected_call_reason = q2.multiselect("Call reason", reason_options, default=reason_options)
        visible_calls = call_queue[
            call_queue["queue_status"].isin(selected_queue_status)
            & call_queue["call_reason"].isin(selected_call_reason)
        ].copy()
        st.dataframe(visible_calls[[
            "queue_status", "call_reason", "scheduled_date", "proposed_date", "local_time", "account", "territory",
            "status_code", "current_sales", "subject", "activity_id",
        ]].rename(columns={
            "queue_status": "Queue", "call_reason": "Reason", "scheduled_date": "ACT date", "proposed_date": "Proposed date", "local_time": "ACT time",
            "account": "Account", "territory": "Territory", "status_code": "A/B/C/O",
            "current_sales": "Current sales", "subject": "ACT subject", "activity_id": "ACT activity ID",
        }), width="stretch", hide_index=True)
        st.download_button(
            f"Export {call_day_label} call queue",
            safe_csv_bytes(visible_calls),
            f"call_queue_{effective_call_date}.csv",
            "text/csv",
        )

with schedule_tab:
    st.subheader("ACT schedule and field capacity")
    st.caption("Read-only upcoming schedule for Jimmy. Meetings are field appointments: Arizona home days target four accounts; road days target five. Calls and To-dos remain visible but do not consume field capacity.")
    schedule = all_schedule.copy()
    if schedule_load_error:
        st.error(f"ACT schedule cache could not be loaded: {schedule_load_error}")
    if schedule.empty:
        st.info("No upcoming ACT schedule is cached. Use Refresh ACT data in the sidebar.")
    else:
        if selected_territory == "Arizona — Statewide":
            schedule = schedule[
                schedule["account_key"].astype(str).isin(set(territory_accounts["account_key"].astype(str)))
            ]
        elif selected_territory != "All Territories":
            schedule = schedule[schedule["territory"] == selected_territory]
        schedule_types = st.multiselect(
            "Schedule activity types",
            ["Meeting", "Call", "To-do"],
            default=["Meeting"],
        )
        shown_schedule = schedule[
            schedule["activity_type"].isin(schedule_types)
            & ~schedule["is_cleared"].astype(bool)
        ].copy()
        capacity = build_daily_capacity(schedule)
        s1, s2, s3, s4 = st.columns(4)
        s1.metric("Upcoming field meetings", str(int(schedule["is_field_appointment"].astype(bool).sum())))
        s2.metric("Meeting days", str(len(capacity)))
        s3.metric("Open field slots", str(int(capacity["open_slots"].sum()) if not capacity.empty else 0))
        s4.metric("Unmatched ACT tasks", str(int((schedule["match_status"] == "UNMATCHED").sum())))
        if not capacity.empty:
            overloaded = capacity[capacity["over_capacity"] > 0]
            if not overloaded.empty:
                st.warning(f"{len(overloaded)} field day(s) exceed the five-account operating target.")
            st.subheader("Daily meeting capacity")
            st.dataframe(
                capacity.rename(columns={
                    "local_date": "Local date", "locked_meetings": "Locked meetings",
                    "target_accounts": "Target", "open_slots": "Open slots",
                    "over_capacity": "Over capacity",
                }),
                width="stretch",
                hide_index=True,
            )
        if shown_schedule.empty:
            st.info("No upcoming activities match the selected territory and activity types.")
        else:
            schedule_table = shown_schedule[[
                "local_date", "local_time", "timezone", "activity_type", "status_code",
                "account", "subject", "territory", "match_status",
            ]].rename(columns={
                "local_date": "Local date", "local_time": "Local time", "timezone": "Time zone",
                "activity_type": "Type", "status_code": "A/B/C/O", "account": "Account",
                "subject": "Subject", "territory": "Territory", "match_status": "Match",
            })
            st.subheader("Upcoming ACT activities")
            st.dataframe(schedule_table, width="stretch", hide_index=True)
            st.download_button(
                "Export visible schedule",
                safe_csv_bytes(schedule_table),
                "territory_act_schedule.csv",
                "text/csv",
            )

with trip_tab:
    st.subheader("Trip Builder")
    trip_territories = [x for x in territories if x not in {"All Territories", "Arizona — Statewide", "Las Vegas"}]
    if not trip_territories:
        st.info("No trip territories are available.")
        territory_for_trip = ""
    else:
        trip_sidebar_territory = selected_territory if selected_territory in trip_territories else "All Territories"
        resolved = resolve_trip_territory(trip_sidebar_territory, trip_territories, st.session_state)
        if selected_territory in trip_territories and not st.session_state.get("trip_handoff_active"):
            territory_for_trip = resolved
        else:
            if selected_territory == "Arizona — Statewide" and not st.session_state.get("trip_handoff_active"):
                st.session_state["trip_territory"] = "Phoenix"
            elif st.session_state.get("trip_territory") not in trip_territories:
                st.session_state["trip_territory"] = resolved if resolved in trip_territories else trip_territories[0]
            territory_for_trip = st.selectbox("Trip territory", trip_territories, key="trip_territory")
    excursion_mode = AZ_ONLY
    if territory_for_trip == "Phoenix":
        choice_labels = {key: label for key, label in planner_choices()}
        excursion_mode = st.radio(
            "Arizona home-week plan",
            [AZ_ONLY, AZ_VEGAS, AZ_NM],
            format_func=lambda key: choice_labels[key],
            horizontal=False,
            key="az_home_week_mode",
            help="Vegas and New Mexico are two-day excursions inside an Arizona home week. They do not consume a dedicated outbound week.",
        )
    candidates = accounts[accounts["territory"] == territory_for_trip].copy()
    socal_route_zone = ""
    house_base_mode = False
    if territory_for_trip == "Southern California":
        if st.session_state.get("trip_route_zone") not in {"San Diego", "Los Angeles"}:
            st.session_state["trip_route_zone"] = "San Diego"
        socal_route_zone = st.radio(
            "Southern California field zone",
            ["San Diego", "Los Angeles"],
            horizontal=True,
            key="trip_route_zone",
            help="San Diego uses SAN arrival, the operator-local field-base house as the daily base, and SAN departure. Los Angeles keeps the Burbank deployment model.",
        )
        route_zone_name = "San Diego" if socal_route_zone == "San Diego" else "L.A."
        candidates = candidates[
            candidates["route_zones"].map(
                lambda value: route_zone_name in value if isinstance(value, (tuple, list, set)) else route_zone_name in str(value)
            )
        ].copy()
        house_base_mode = socal_route_zone == "San Diego"
    if house_base_mode and FIELD_BASE_HOUSE is None:
        st.error(f"San Diego house-base configuration is missing. Create the operator-local file at {PRIVATE_ANCHOR_PATH}.")
        st.stop()
    if not coverage_status.empty:
        candidates = candidates.merge(
            coverage_status[["account_key", "coverage_state", "coverage_debt_days", "last_visit_date", "next_due_date"]],
            on="account_key",
            how="left",
        )
    start_default, end_default, anchor_label = ANCHORS.get(territory_for_trip, ANCHORS["All Territories"])
    if house_base_mode:
        start_default, end_default = SAN_ANCHOR, SAN_ANCHOR
        anchor_label = "SAN arrival → field-base house → SAN departure"
    st.caption(f"Default operating anchors: {anchor_label}")
    p1, p2, p3, p4 = st.columns(4)
    days = p1.number_input("Field days", min_value=1, max_value=7, value=4, help="Normal road week is Tuesday through Friday. Shift or extend it for Saturday events/festivals and Sunday or Monday travel exceptions.")
    # Keep explicit capacity choices local to each territory, not the last widget.
    stop_choices = st.session_state.setdefault("trip_stop_choices", {})
    previous_territory = st.session_state.get("trip_stops_territory")
    if previous_territory != territory_for_trip:
        if previous_territory is not None and "trip_stops_per_day" in st.session_state:
            stop_choices[previous_territory] = st.session_state["trip_stops_per_day"]
        st.session_state["trip_stops_per_day"] = stop_choices.get(territory_for_trip, 4 if territory_for_trip in {"Phoenix", "Tucson", "Arizona"} else 5)
        st.session_state["trip_stops_territory"] = territory_for_trip
    stops_per_day = p2.number_input("Maximum stops/day", min_value=1, max_value=10, key="trip_stops_per_day", help="Arizona home defaults to four accounts per field day; road territories default to five. Explicit adjustments are remembered separately for each territory.")
    cycle_index = p3.number_input("C-account rotation cycle", min_value=0, max_value=99, value=0)
    current_route_count = int((candidates["is_current"].astype(bool) & candidates["route_eligible"].astype(bool)).sum())
    route_capacity = int(days * stops_per_day)
    opportunity_key = "trip_opportunity_slots_san_diego" if house_base_mode else "trip_opportunity_slots_default"
    sync_recommended_opportunity_slots(
        st.session_state,
        key=opportunity_key,
        current_route_count=current_route_count if house_base_mode else route_capacity,
        capacity=route_capacity,
    )
    opportunity_slots = p4.number_input(
        "Opportunity slots",
        min_value=0,
        max_value=route_capacity,
        key=opportunity_key,
    )
    if territory_for_trip == "Phoenix" and excursion_mode != AZ_ONLY:
        capacity = split_home_week_capacity(excursion_mode, stops_per_day=int(stops_per_day))
        start_default, end_default = excursion_anchors(excursion_mode)["start"], excursion_anchors(excursion_mode)["end"]
        anchor_label = excursion_anchors(excursion_mode)["caption"]
        st.info(
            f"{anchor_label}. "
            f"{capacity['arizona_days']} Arizona days + "
            f"{capacity['excursion_days']} excursion days. "
            "This does not consume a dedicated outbound week."
        )
    today = date.today()
    next_tuesday = today + timedelta(days=(1 - today.weekday()) % 7)
    if "trip_start_date" not in st.session_state:
        st.session_state["trip_start_date"] = next_tuesday
    trip_start = st.date_input(
        "Trip starts",
        help="Normal trip starts Tuesday morning. Any start day is valid for open-jaw travel, Saturday events/festivals, or Sunday/Monday return exceptions.",
        key="trip_start_date",
    )
    trip_dates = [(trip_start + timedelta(days=index)).isoformat() for index in range(int(days))]
    schedule_for_trip = schedule
    if house_base_mode and not schedule.empty:
        schedule_for_trip = schedule[schedule["account_key"].astype(str).isin(set(candidates["account_key"].astype(str)))].copy()
    appointment_locks, trip_meetings = appointment_locks_for_trip(
        schedule_for_trip,
        territory=territory_for_trip,
        trip_dates=trip_dates,
    )
    if appointment_locks:
        st.success(f"Automatically locked {len(appointment_locks)} ACT field appointment(s) to their exact trip date.")
        st.dataframe(
            trip_meetings[["local_date", "local_time", "account", "subject", "status_code"]].rename(columns={
                "local_date": "Date", "local_time": "Time", "account": "Account",
                "subject": "ACT subject", "status_code": "A/B/C/O",
            }),
            width="stretch",
            hide_index=True,
        )
    else:
        st.caption("No matched open ACT field meetings fall inside this territory and trip window.")
    if house_base_mode:
        if len(trip_dates) == 1:
            daily_anchors = [{
                "date": trip_dates[0], "start": SAN_ANCHOR, "end": SAN_ANCHOR,
                "start_label": SAN_LABEL, "end_label": SAN_LABEL,
            }]
        else:
            daily_anchors = []
            for index, trip_date in enumerate(trip_dates):
                if index == 0:
                    start, end, start_label, end_label = SAN_ANCHOR, FIELD_BASE_HOUSE, SAN_LABEL, FIELD_BASE_HOUSE_LABEL
                elif index == len(trip_dates) - 1:
                    start, end, start_label, end_label = FIELD_BASE_HOUSE, SAN_ANCHOR, FIELD_BASE_HOUSE_LABEL, SAN_LABEL
                else:
                    start, end, start_label, end_label = FIELD_BASE_HOUSE, FIELD_BASE_HOUSE, FIELD_BASE_HOUSE_LABEL, FIELD_BASE_HOUSE_LABEL
                daily_anchors.append({
                    "date": trip_date, "start": start, "end": end,
                    "start_label": start_label, "end_label": end_label,
                })
        st.info("Daily anchor model is locked to the real trip: arrive at SAN and work north to the house; middle days loop from the field-base house; departure day runs from the house back to SAN.")
        st.dataframe(pd.DataFrame([
            {"Date": item["date"], "Start": item["start_label"], "Finish": item["end_label"]}
            for item in daily_anchors
        ]), width="stretch", hide_index=True)
        start_lat, start_lon = SAN_ANCHOR
        end_lat, end_lon = SAN_ANCHOR
    else:
        daily_anchors = []
        a1, a2, a3, a4 = st.columns(4)
        start_lat = a1.number_input("Start latitude", value=float(start_default[0]), format="%.5f")
        start_lon = a2.number_input("Start longitude", value=float(start_default[1]), format="%.5f")
        end_lat = a3.number_input("End latitude", value=float(end_default[0]), format="%.5f")
        end_lon = a4.number_input("End longitude", value=float(end_default[1]), format="%.5f")
    use_road_matrix = st.checkbox(
        "Use cached traffic-free road routing (OSRM)",
        value=False,
        disabled=house_base_mode,
        help="Daily house-base planning currently uses the deterministic geographic baseline. Other modes can use a cached OSRM matrix.",
    )
    manual_options = [key for key in candidates["account_key"].tolist() if key not in appointment_locks]
    manual_required_keys = st.multiselect(
        "Additional manual inclusions",
        manual_options,
        format_func=lambda key: candidates.set_index("account_key").loc[key, "account"],
    )
    required_keys = set(manual_required_keys) | set(appointment_locks)
    if territory_for_trip == "Phoenix":
        planning_accounts = accounts.copy()
        if not coverage_status.empty:
            planning_accounts = planning_accounts.merge(
                coverage_status[["account_key", "coverage_state", "coverage_debt_days", "last_visit_date", "next_due_date"]],
                on="account_key",
                how="left",
            )
        selected = finalize_trip_selection(
            planning_accounts,
            mode=excursion_mode,
            days=int(days),
            stops_per_day=int(stops_per_day),
            cycle_index=int(cycle_index),
            opportunity_slots=int(opportunity_slots),
            required_keys=required_keys,
        )
    else:
        selected = select_trip_accounts(
            candidates,
            max_stops=int(days * stops_per_day),
            cycle_index=int(cycle_index),
            required_keys=required_keys,
            opportunity_slots=int(opportunity_slots),
        )
    missing_coordinates = selected[selected["latitude"].isna() | selected["longitude"].isna()]
    routable = selected.drop(missing_coordinates.index)
    if not missing_coordinates.empty:
        st.warning("Excluded from route for missing coordinates: " + ", ".join(missing_coordinates["account"]))
    if routable.empty:
        st.info("No routable accounts selected.")
    else:
        road_matrix = None
        road_error = ""
        if use_road_matrix:
            try:
                road_points = [(start_lat, start_lon)] + [
                    (float(row.latitude), float(row.longitude)) for row in routable.itertuples(index=False)
                ] + [(end_lat, end_lon)]
                road_matrix = get_road_miles_matrix(road_points, cache_dir=OSRM_CACHE)
            except Exception as exc:
                road_error = str(exc)
                st.error(f"Road routing unavailable: {road_error}. Selected stops were preserved; uncheck road routing to use the geographic baseline.")
        if not road_error:
            if house_base_mode:
                try:
                    plan = optimize_arrival_house_departure_plan(
                        routable,
                        daily_anchors=daily_anchors,
                        max_stops_per_day=int(stops_per_day),
                        appointment_dates=appointment_locks,
                    )
                    route = plan
                except ValueError as exc:
                    st.error(f"House-base day assignment failed: {exc}")
                    plan = pd.DataFrame()
                    route = routable.head(0)
            else:
                route = optimize_open_path(
                    routable,
                    start=(start_lat, start_lon),
                    end=(end_lat, end_lon),
                    distance_matrix=road_matrix,
                )
                try:
                    plan = partition_route_with_appointments(
                        route,
                        trip_dates=trip_dates,
                        max_stops_per_day=int(stops_per_day),
                        appointment_dates=appointment_locks,
                    )
                except ValueError as exc:
                    st.error(f"Appointment-aware day assignment failed: {exc}")
                    plan = pd.DataFrame()
            if not plan.empty:
                total_miles = float(plan.attrs.get("total_miles", route.attrs.get("total_miles", 0.0)))
                basis = "Traffic-free road miles" if route.attrs.get("routing_basis") == "road matrix" else "Geographic baseline miles"
                st.metric(basis, f"{total_miles:,.1f}")
                if house_base_mode:
                    st.caption(f"Daily house-base plan: {len(route)} unique stops. Every day's start and finish drive is included in the mileage baseline.")
                    daily_summary = pd.DataFrame(plan.attrs.get("daily_summary", [])).rename(columns={
                        "date": "Date", "stops": "Stops", "start_label": "Start",
                        "end_label": "Finish", "total_miles": "Baseline miles",
                    })[["Date", "Stops", "Start", "Finish", "Baseline miles"]]
                    st.dataframe(daily_summary, width="stretch", hide_index=True)
                else:
                    st.caption(f"Open path: start {start_lat:.4f}, {start_lon:.4f} → {len(route)} unique stops → finish {end_lat:.4f}, {end_lon:.4f}. No automatic return leg is added.")
                if len(route) < int(days * stops_per_day):
                    st.warning(f"This roster has {len(route)} routable stops against {int(days * stops_per_day)} available slots. Add qualified opportunities or manual inclusions to reach a full working schedule.")
                plan["appointment_locked"] = plan["appointment_locked"].map(lambda value: "ACT LOCK" if bool(value) else "")
                route_table = plan[["planned_date", "day", "daily_stop", "appointment_locked", "status_code", "account", "selection_reason", "city", "state", "leg_miles"]].rename(columns={
                    "planned_date": "Date", "day": "Day", "daily_stop": "Stop", "appointment_locked": "Appointment",
                    "status_code": "A/B/C/O", "account": "Account", "selection_reason": "Why selected",
                    "city": "City", "state": "State", "leg_miles": "Leg miles",
                })
                st.dataframe(route_table, width="stretch", hide_index=True)
                export_name = "san_diego_house_base_trip.csv" if house_base_mode else "territory_appointment_trip.csv"
                st.download_button("Export appointment-aware trip", safe_csv_bytes(route_table), export_name, "text/csv")

with deployment_tab:
    st.subheader("Southern California deployment comparison")
    st.caption("Ranks all four SAN/BUR operating modes against the exact same selected account roster. Lower baseline miles wins; airfare, appointments, traffic, hotels, and flight times remain separate booking decisions.")
    socal = accounts[accounts["territory"] == "Southern California"].copy()
    if socal.empty:
        st.info("No Southern California accounts are available in the current data set.")
    else:
        c1, c2, c3, c4 = st.columns(4)
        compare_days = c1.number_input("Compare field days", min_value=1, max_value=7, value=4, key="compare_days", help="Normal comparison is Tuesday through Friday; use the actual 1–7 day field window for exceptions.")
        compare_stops = c2.number_input("Compare stops/day", min_value=1, max_value=10, value=5, key="compare_stops", help="Target five accounts per day unless geography or fixed appointments force a lower count.")
        compare_cycle = c3.number_input("Compare C rotation", min_value=0, max_value=99, value=0, key="compare_cycle")
        compare_opportunities = c4.number_input("Compare O slots", min_value=0, max_value=10, value=0, key="compare_opportunities")
        compare_required = st.multiselect(
            "Locked stops used in every mode",
            socal["account_key"].tolist(),
            format_func=lambda key: socal.set_index("account_key").loc[key, "account"],
            key="compare_required",
        )
        compare_roster = select_trip_accounts(
            socal,
            max_stops=int(compare_days * compare_stops),
            cycle_index=int(compare_cycle),
            required_keys=set(compare_required),
            opportunity_slots=int(compare_opportunities),
        )
        compare_missing = compare_roster[
            compare_roster["latitude"].isna() | compare_roster["longitude"].isna()
        ]
        compare_routable = compare_roster.drop(compare_missing.index)
        if not compare_missing.empty:
            st.warning("Excluded from all four comparisons for missing coordinates: " + ", ".join(compare_missing["account"]))
        if compare_routable.empty:
            st.info("No routable Southern California accounts are selected.")
        else:
            comparison, deployment_routes = compare_deployment_modes(
                compare_routable,
                SOUTHERN_CALIFORNIA_MODES,
            )
            winner = comparison.iloc[0]
            k1, k2, k3, k4 = st.columns(4)
            k1.metric("Recommended baseline", str(winner["mode"]))
            k2.metric("Baseline miles", f"{float(winner['total_miles']):,.1f}")
            k3.metric("Same roster", f"{int(winner['unique_stop_count'])} stops")
            spread = float(comparison["total_miles"].max() - comparison["total_miles"].min())
            k4.metric("Best-to-worst spread", f"{spread:,.1f} mi")
            comparison_display = comparison[[
                "rank", "mode", "total_miles", "stop_count", "first_stop", "last_stop", "routing_basis"
            ]].rename(columns={
                "rank": "Rank", "mode": "Mode", "total_miles": "Baseline miles",
                "stop_count": "Stops", "first_stop": "First stop", "last_stop": "Last stop",
                "routing_basis": "Basis",
            })
            st.dataframe(comparison_display, width="stretch", hide_index=True)
            inspect_mode = st.selectbox(
                "Inspect one deployment sequence",
                comparison["mode"].tolist(),
                key="inspect_deployment_mode",
            )
            inspected = partition_route(
                deployment_routes[inspect_mode],
                days=int(compare_days),
                max_stops_per_day=int(compare_stops),
            )
            inspected_table = inspected[[
                "day", "stop_number", "status_code", "account", "selection_reason", "city", "state", "leg_miles"
            ]].rename(columns={
                "day": "Day", "stop_number": "Stop", "status_code": "A/B/C/O",
                "account": "Account", "selection_reason": "Why selected", "city": "City",
                "state": "State", "leg_miles": "Leg miles",
            })
            st.dataframe(inspected_table, width="stretch", hide_index=True)
            st.download_button(
                f"Export {inspect_mode} sequence",
                safe_csv_bytes(inspected_table),
                f"socal_{inspect_mode.replace(' → ', '_to_')}.csv",
                "text/csv",
            )

with quality_tab:
    st.subheader("Data quality and governance")
    st.caption("The dashboard remains read-only. High-severity issues can distort routing or territory analysis and must stay visible.")
    if selected_territory == "All Territories":
        scoped_quality = quality
    elif selected_territory == "Arizona — Statewide":
        scoped_quality = quality[
            quality["account_key"].astype(str).isin(set(territory_accounts["account_key"].astype(str)))
            | quality["issue_code"].eq(LEDGER_QUARANTINE_CODE)
        ]
    else:
        scoped_quality = quality[quality["territory"].eq(selected_territory) | quality["issue_code"].eq(LEDGER_QUARANTINE_CODE)]
    quarantined_rows = quality[quality["issue_code"].eq(LEDGER_QUARANTINE_CODE)]
    if not quarantined_rows.empty:
        st.error(f"LEDGER QUARANTINE: {len(quarantined_rows)} transaction row(s) excluded from every total until repaired. Shown in every territory scope.")
    q1, q2, q3 = st.columns(3)
    q1.metric("High", str(int((scoped_quality["severity"] == "High").sum())))
    q2.metric("Medium", str(int((scoped_quality["severity"] == "Medium").sum())))
    q3.metric("Total Issues", str(len(scoped_quality)))
    scoped_accounts = territory_accounts
    flex_accounts = scoped_accounts[scoped_accounts["is_flex"]]
    if not flex_accounts.empty:
        st.info(f"Intentional flex memberships: {len(flex_accounts)}. These overlap route zones but are deduplicated in management totals and are not data errors.")
        st.dataframe(display_accounts(flex_accounts), width="stretch", hide_index=True)
    if scoped_quality.empty:
        st.success("No data-quality issues in the current territory scope.")
    else:
        st.dataframe(scoped_quality.rename(columns={
            "severity": "Severity", "issue_code": "Issue", "account": "Account",
            "territory": "Territory", "detail": "Detail",
        })[["Severity", "Issue", "Account", "Territory", "Detail"]], width="stretch", hide_index=True)

with rep_tab:
    st.subheader("Rep Mode — plan a rep's field week (ACT read-only)")
    st.caption("Picks the rep's accounts in a metro from the territory book + ACT metro group, prioritizes by tier/touch/appointments, routes Tue–Fri with the TCC optimizer. Nothing is written to ACT.")
    try:
        rep_cfg = load_rep_config(REP_CONFIG_PATH)
    except Exception as exc:  # config problems must be visible, not fatal to the dashboard
        rep_cfg = None
        st.error(f"Rep config unavailable: {exc}")
    if rep_cfg:
        rc1, rc2, rc3, rc4 = st.columns([2, 2, 2, 1])
        rep_names = [r["name"] for r in rep_cfg["reps"]]
        rep_choice = rc1.selectbox("Rep", rep_names, key="rep_mode_rep")
        rep_territory = next(r["territory"] for r in rep_cfg["reps"] if r["name"] == rep_choice)
        area_options = [k for k, m in rep_cfg["metros"].items() if m["territory"] == rep_territory] + list(rep_cfg["territories"][rep_territory]["states"])
        area_choice = rc2.selectbox("Metro or state", area_options, key="rep_mode_area",
                                    format_func=lambda k: rep_cfg["metros"][k]["label"] if k in rep_cfg["metros"] else f"{k} statewide")
        week_choice = rc3.date_input("Any day in the field week", value=date.today() + timedelta(days=7), key="rep_mode_week")
        stops_choice = rc4.number_input("Stops/day", 1, 8, int(rep_cfg["defaults"]["stops_per_day"]), key="rep_mode_stops")
        anchor_text = st.text_input("Optional hotel/home anchor (lat, lon) — blank uses the metro center", key="rep_mode_anchor")
        use_osrm_rep = st.checkbox("Use cached traffic-free road routing (OSRM)", value=True, key="rep_mode_osrm")
        if st.button("Build rep plan (ACT GET only)", key="rep_mode_build"):
            anchor_value = None
            try:
                if anchor_text.strip():
                    anchor_value = tuple(float(v) for v in anchor_text.split(","))
                    if len(anchor_value) != 2:
                        raise ValueError("anchor needs two numbers")
                with st.spinner("Pulling ACT (read-only) and routing..."):
                    rep_plan, rep_paths = run_rep_mode(
                        rep_text=rep_choice, area_text=area_choice, week_text=week_choice, out_dir=ROOT / "data" / "rep_plans",
                        anchor=anchor_value, anchor_label="hotel/home anchor" if anchor_value else "", use_osrm=use_osrm_rep,
                        osrm_cache=OSRM_CACHE, stops_per_day=int(stops_choice),
                    )
                st.session_state["rep_mode_safe_result_v2"] = {"markdown": render_rep_plan_markdown(rep_plan), "html": render_rep_plan_html(rep_plan),
                                                       "json": rep_paths["json"].read_bytes(), "csv": rep_paths["csv"].read_bytes(), "stem": rep_paths["md"].stem, "paths": {k: str(v) for k, v in rep_paths.items()}}
            except (RepModeError, ValueError, SourceDataError) as exc:
                st.error(f"Rep plan not built: {exc}")
            except Exception as exc:  # ACT/network failures are reported, never hidden
                st.error(f"Rep plan failed: {type(exc).__name__}: {exc}")
        result = st.session_state.get("rep_mode_safe_result_v2")
        if result:
            st.markdown(result["markdown"])
            d1, d2, d3 = st.columns(3)
            d1.download_button("Download plan (Markdown)", result["markdown"].encode("utf-8"), f"{result['stem']}.md", "text/markdown", key="rep_mode_dl_md")
            d2.download_button("Download plan (HTML, printable)", result["html"].encode("utf-8"), f"{result['stem']}.html", "text/html", key="rep_mode_dl_html")
            d3.download_button("Download stops (CSV)", result["csv"], f"{result['stem']}_stops.csv", "text/csv", key="rep_mode_dl_csv")
            st.download_button("Download plan data (rep-safe JSON)", result["json"], f"{result['stem']}.json", "application/json", key="rep_mode_dl_json")
            st.caption("Rep-safe: tier labels only; no account dollars or financial thresholds. Manager detail is available only through the separate CLI --manager export.")
            st.caption("Saved: " + " · ".join(result["paths"].values()))

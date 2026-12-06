"""TCC rep mode: "help me with Alex in Dallas next week" -> prioritized stops + day-by-day route + one-page plan.

Sources (all read-only):
  * config/reps.json           rep -> territory, metro definitions (center/radius/ACT group ids)
  * management territory book  Shipping-backed accounts with tier A/B/C (HISTORICAL/NO SALES -> O), geocodes, sales
  * ACT Cloud Web API (GET)    metro group contacts (O prospects + address/last-reach fields),
                               rep-owned uncleared Calls/Meetings in the week, rep-authored notes (last touch)
Routing reuses territory_command_center.routing (optimize_daily_anchor_plan / optimize_open_path) and the
cached OSRM matrix client. Nothing here writes to ACT.
"""
from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

import pandas as pd

from .routing import haversine_miles, optimize_daily_anchor_plan, optimize_open_path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "reps.json"
TIER_LABELS = ("A", "B", "C", "O")
# Company ACT colour scheme (text label always shown; colours are secondary).
TIER_COLORS = {"A": "#d62728", "B": "#ff7f0e", "C": "#e377c2", "O": "#1f77b4"}
TIER_RANK = {"A": 0, "B": 1, "C": 2, "O": 3}
TIER_BASE_SCORE = {"A": 300, "B": 200, "C": 100, "O": 20}
# Company rule: field reps never see account dollars or revenue-derived numbers; the manager may.
MANAGER_ONLY_COLUMNS = ("sales_2025", "sales_2026_ytd", "priority_score", "why_manager", "book_tier", "tier_path", "tier_rank")
Fetch = Callable[[str], Any]  # path -> parsed JSON (list or dict); must be a GET


class RepModeError(ValueError):
    pass


# --------------------------------------------------------------------------- config / resolution
def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    for key in ("reps", "territories", "metros", "defaults"):
        if key not in cfg:
            raise RepModeError(f"reps.json missing '{key}'")
    return cfg


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", str(text or "").lower()).strip()


def resolve_rep(text: str, cfg: dict[str, Any]) -> dict[str, Any]:
    needle = _norm(text)
    hits = [r for r in cfg["reps"] if needle == _norm(r["name"]) or needle in {_norm(a) for a in r.get("aliases", [])}]
    if not hits:
        words = set(needle.split())
        hits = [r for r in cfg["reps"] if words & ({_norm(a) for a in r.get("aliases", [])} | set(_norm(r["name"]).split()))]
    if len(hits) != 1:
        raise RepModeError(f"Cannot resolve rep {text!r}; known: {[r['name'] for r in cfg['reps']]}")
    return hits[0]


def resolve_area(text: str, cfg: dict[str, Any]) -> dict[str, Any]:
    """Return a metro dict (kind='metro') or a state dict (kind='state')."""
    needle = _norm(text)
    for key, metro in cfg["metros"].items():
        if needle == key or needle in {_norm(a) for a in metro.get("aliases", [])} or needle == _norm(metro["label"]):
            return {"kind": "metro", "key": key, **metro}
    state = needle.upper().strip()
    if re.fullmatch(r"[A-Z]{2}", state):
        for tkey, terr in cfg["territories"].items():
            if state in terr["states"]:
                return {"kind": "state", "key": state.lower(), "label": f"{state} (statewide)", "territory": tkey, "state": state,
                        "center": None, "radius_miles": None, "act_group_ids": []}
    raise RepModeError(f"Cannot resolve area {text!r}; metros: {sorted(cfg['metros'])} or a territory state code")


def resolve_week(text: str | date | None, today: date) -> tuple[date, date]:
    """Return (monday, sunday) for 'next week', 'this week', an ISO date, or 'week of Nov 2'."""
    if isinstance(text, date):
        monday = text - timedelta(days=text.weekday())
        return monday, monday + timedelta(days=6)
    needle = _norm(text or "")
    this_monday = today - timedelta(days=today.weekday())
    if not needle or "this week" in needle:
        monday = this_monday
    elif "next week" in needle:
        monday = this_monday + timedelta(days=7)
    else:
        match = re.search(r"(\d{4})-(\d{2})-(\d{2})", str(text))
        if match:
            parsed = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        else:
            month_match = re.search(r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(\d{1,2})", needle)
            if not month_match:
                raise RepModeError(f"Cannot resolve week from {text!r}")
            month = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"].index(month_match.group(1)) + 1
            year = today.year if (month, int(month_match.group(2))) >= (today.month, today.day) else today.year + 1
            parsed = date(year, month, int(month_match.group(2)))
        monday = parsed - timedelta(days=parsed.weekday())
    return monday, monday + timedelta(days=6)


def parse_request(text: str, cfg: dict[str, Any], today: date) -> dict[str, Any]:
    """'help me with Alex in Dallas next week' -> rep/area/week."""
    low = _norm(text)
    rep = None
    for r in cfg["reps"]:
        for alias in sorted(r.get("aliases", []), key=len, reverse=True):
            if re.search(rf"\b{re.escape(_norm(alias))}\b", low):
                rep = r
                break
        if rep:
            break
    area = None
    for key, metro in cfg["metros"].items():
        for alias in sorted(metro.get("aliases", []) + [key], key=len, reverse=True):
            if re.search(rf"\b{re.escape(_norm(alias))}\b", low):
                area = resolve_area(key, cfg)
                break
        if area:
            break
    if area is None:
        state_match = re.search(r"\bin ([a-z]{2})\b", low)
        if state_match:
            try:
                area = resolve_area(state_match.group(1), cfg)
            except RepModeError:
                area = None
    if rep is None or area is None:
        raise RepModeError(f"Could not parse rep and area from {text!r}")
    week = resolve_week(text, today)
    return {"rep": rep, "area": area, "week": week}


# --------------------------------------------------------------------------- ACT reader (GET only)
def act_fetch_from_env(env_path: Path | None = None) -> Fetch:
    """Build a GET-only fetch closure using TCC's act_client authorize (bearer token held in memory)."""
    import os

    import requests

    from .act_client import authorize, load_env_file

    env = Path(env_path or os.getenv("TCC_HERMES_ENV", str(ROOT / ".env")))
    values = load_env_file(env)
    base_url = values.get("ACT_API_BASE") or "https://apius.act.com/act.web.api"
    token, database = authorize(values, base_url=base_url)
    headers = {"Authorization": f"Bearer {token}", "Act-Database-Name": database}
    session = requests.Session()

    def fetch(path: str) -> Any:
        response = session.get(f"{base_url.rstrip('/')}{path}", headers=headers, timeout=90)  # GET only
        response.raise_for_status()
        return response.json()

    fetch.receipts = []  # type: ignore[attr-defined]
    return fetch


def _paged(fetch: Fetch, path: str, top: int = 500) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    skip = 0
    while True:
        sep = "&" if "?" in path else "?"
        page = fetch(f"{path}{sep}$top={top}&$skip={skip}")
        if isinstance(page, dict) and isinstance(page.get("value"), list):
            page = page["value"]
        if not isinstance(page, list):
            raise RepModeError(f"unexpected ACT payload for {path}")
        new = 0
        for row in page:
            rid = str(row.get("id") or "")
            if rid and rid not in seen:
                seen.add(rid)
                rows.append(row)
                new += 1
        if len(page) < top or new == 0 or skip > 50_000:
            return rows
        skip += top


def _utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def pull_act(fetch: Fetch, *, rep: dict[str, Any], area: dict[str, Any], week: tuple[date, date],
             touch_lookback_days: int, tz: ZoneInfo) -> dict[str, Any]:
    """All ACT reads for one plan. Returns raw rows; nothing is written."""
    monday, sunday = week
    start = datetime.combine(monday, datetime.min.time(), tzinfo=tz)
    end = datetime.combine(sunday + timedelta(days=1), datetime.min.time(), tzinfo=tz)
    uid = rep["act_user_id"]
    group_contacts: list[dict[str, Any]] = []
    for gid in area.get("act_group_ids") or []:
        group_contacts += _paged(fetch, f"/api/groups/{gid}/contacts")
    state_contacts = _paged(fetch, f"/api/contacts?$filter=businessAddress/state eq '{area['state']}'")
    tasks = _paged(fetch, f"/api/tasks?$filter=scheduledForId eq {uid} and startTime ge {_utc(start)} and startTime lt {_utc(end)}")
    lookback_start = datetime.now(tz) - timedelta(days=touch_lookback_days)
    notes = [n for n in _paged(fetch, f"/api/notes?format=text&$filter=displayDate ge {_utc(lookback_start)} and displayDate lt {_utc(end)}")
             if str(n.get("createUserID")) == uid]
    return {"group_contacts": group_contacts, "state_contacts": state_contacts, "tasks": tasks, "notes": notes,
            "window": {"start_utc": _utc(start), "end_utc": _utc(end), "touch_lookback_start_utc": _utc(lookback_start)}}


# --------------------------------------------------------------------------- matching + candidates
_STOP = {"the", "llc", "inc", "co", "company", "corp", "and", "of", "cigar", "cigars", "lounge", "shop", "tobacco", "smoke"}


def norm_name(name: str) -> str:
    text = re.sub(r"\(.*?\)", " ", str(name or "").upper())
    text = re.sub(r"[^A-Z0-9 ]+", " ", text)
    return " ".join(text.split())


def name_tokens(name: str) -> set[str]:
    return {t for t in norm_name(name).lower().split() if t not in _STOP and len(t) > 1}


def _addr(contact: dict[str, Any]) -> dict[str, Any]:
    return contact.get("businessAddress") or {}


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def book_tier_label(tier: str) -> str:
    tier = str(tier or "").upper()
    return tier if tier in ("A", "B", "C") else "O"


# Do-not-route identities (people who are never accounts, companies that must not be routed)
# are operator-private. They live in config/reps.json under "exclusions", never in source:
#   {"people": ["FULL NAME", ...], "companies": [{"pattern": "<regex>", "states": ["TX"]}]}
# TCC_REP_EXCLUSIONS may point at a different JSON file with the same "exclusions" object.
_EXCLUSIONS_CACHE: dict[str, Any] | None = None


def compile_exclusions(spec: Any) -> dict[str, Any]:
    """Validate and compile an ``exclusions`` config object; malformed entries fail closed."""
    spec = spec or {}
    if not isinstance(spec, dict):
        raise RepModeError("reps.json 'exclusions' must be an object")
    people = spec.get("people") or []
    companies = spec.get("companies") or []
    if not isinstance(people, list) or not isinstance(companies, list):
        raise RepModeError("reps.json exclusions 'people' and 'companies' must be lists")
    names = [str(p).strip() for p in people if str(p).strip()]
    people_re = re.compile("|".join(re.escape(n) for n in names), re.I) if names else None
    rules = []
    for item in companies:
        if not isinstance(item, dict) or not str(item.get("pattern") or "").strip():
            raise RepModeError("reps.json exclusions company entries need a 'pattern'")
        try:
            pattern = re.compile(str(item["pattern"]), re.I)
        except re.error as exc:
            raise RepModeError(f"Invalid exclusion pattern {item['pattern']!r}: {exc}") from exc
        rules.append((pattern, {str(s).strip().upper() for s in item.get("states") or []}))
    return {"people": people_re, "companies": rules}


def load_exclusions(path: str | Path | None = None) -> dict[str, Any]:
    """Load do-not-route rules from config; a missing file means no exclusions."""
    import os

    source = Path(path or os.getenv("TCC_REP_EXCLUSIONS") or CONFIG_PATH)
    if not source.exists():
        return compile_exclusions(None)
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RepModeError(f"Cannot read rep exclusions from {source}: {exc}") from exc
    return compile_exclusions(payload.get("exclusions") if isinstance(payload, dict) else None)


def set_exclusions(rules: dict[str, Any] | None) -> None:
    """Install compiled rules (or None to reload lazily from config on next use)."""
    global _EXCLUSIONS_CACHE
    _EXCLUSIONS_CACHE = rules


def is_excluded(name: Any, state: Any = "", people: Any = "") -> bool:
    global _EXCLUSIONS_CACHE
    if _EXCLUSIONS_CACHE is None:
        _EXCLUSIONS_CACHE = load_exclusions()
    rules = _EXCLUSIONS_CACHE
    people_re = rules["people"]
    if people_re is not None and (people_re.search(str(name or "")) or people_re.search(str(people or ""))):
        return True
    state_code = str(state or "").strip().upper()
    return any(pattern.search(str(name or "")) and (not states or state_code in states) for pattern, states in rules["companies"])


def load_book(path: str | Path) -> list[dict[str, Any]]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return [a for a in payload["accounts"] if not is_excluded(a.get("name"), a.get("state"))]


def accounts_in_area(book: list[dict[str, Any]], area: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    deferred = []
    for acc in book:
        if str(acc.get("state") or "").upper() != area["state"]:
            continue
        if area["kind"] == "metro":
            lat, lon = acc.get("latitude"), acc.get("longitude")
            if lat is None or lon is None:
                deferred.append(acc)
                continue
            if haversine_miles((float(lat), float(lon)), tuple(area["center"])) > float(area["radius_miles"]):
                continue
        out.append(acc)
    # Ungeocoded accounts join only when their city is a known metro city, so they surface in the skipped list, not vanish.
    metro_cities = {_norm(a.get("city")) for a in out} | {_norm(a) for a in area.get("aliases", [])}
    out += [acc for acc in deferred if _norm(acc.get("city")) in metro_cities]
    return out


def _same_place(acc: dict[str, Any], contact: dict[str, Any]) -> bool:
    a = _addr(contact)
    if _norm(acc.get("city")) and _norm(acc.get("city")) == _norm(a.get("city")):
        return True
    if str(acc.get("zip") or "")[:5] and str(acc.get("zip") or "")[:5] == str(a.get("postalCode") or "")[:5]:
        return True
    lat, lon = acc.get("latitude"), acc.get("longitude")
    if lat is not None and lon is not None and a.get("latitude") is not None and a.get("longitude") is not None:
        return haversine_miles((float(lat), float(lon)), (float(a["latitude"]), float(a["longitude"]))) <= 1.0
    return False


def similar_names(left: str, right: str) -> bool:
    """Token overlap (stop words removed) or fuzzy ratio >= 0.8 catches Miguel's/Miguels, LLC suffixes, '(city)' tags."""
    lt, rt = name_tokens(left), name_tokens(right)
    if lt and rt and len(lt & rt) >= max(1, min(len(lt), len(rt)) - 1):
        return True
    ls, rs = " ".join(sorted(lt)), " ".join(sorted(rt))
    return bool(ls and rs) and SequenceMatcher(None, ls, rs).ratio() >= 0.8


def match_contacts(accounts: list[dict[str, Any]], contacts: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Book account id -> ACT contact (same state; exact normalized company, else similar name + same city/zip/1-mile)."""
    by_name: dict[str, list[dict[str, Any]]] = {}
    for c in contacts:
        by_name.setdefault(norm_name(c.get("company") or ""), []).append(c)
    matched: dict[str, dict[str, Any]] = {}
    for acc in accounts:
        key = norm_name(acc["name"])
        state = str(acc.get("state") or "").upper()
        cands = [c for c in by_name.get(key, []) if str(_addr(c).get("state") or "").upper() == state]
        if not cands:
            cands = [c for c in contacts if str(_addr(c).get("state") or "").upper() == state
                     and similar_names(acc["name"], c.get("company") or "") and _same_place(acc, c)]
        if cands:
            # prefer the contact with coordinates and the most recent edit, then stable id
            matched[acc["id"]] = sorted(cands, key=lambda c: (_addr(c).get("latitude") is None, str(c.get("edited") or ""), str(c.get("id"))),
                                        reverse=False)[0]
    return matched


def _cents(value: Any) -> float | None:
    return None if value is None else float(value) / 100.0


def build_candidates(*, book_accounts: list[dict[str, Any]], act: dict[str, Any], rep: dict[str, Any],
                     area: dict[str, Any], week: tuple[date, date], tz: ZoneInfo, today: date) -> pd.DataFrame:
    """One row per candidate stop with tier label, address, last touch, scheduled activity, score, why."""
    monday, sunday = week
    contacts_pool = {str(c["id"]): c for c in act.get("state_contacts", []) + act.get("group_contacts", [])
                     if not is_excluded(c.get("company"), (c.get("businessAddress") or {}).get("state") or area.get("state"), c.get("fullName"))}
    book_accounts = [a for a in book_accounts if not is_excluded(a.get("name"), a.get("state"))]
    matches = match_contacts(book_accounts, list(contacts_pool.values()))
    uid = rep["act_user_id"]

    # rep-authored last touch per contact id
    last_note: dict[str, datetime] = {}
    for n in act.get("notes", []):
        if str(n.get("createUserID")) != uid:
            continue
        when = _parse_dt(n.get("displayDate"))
        for c in n.get("contacts") or []:
            cid = str(c.get("id"))
            if when and (cid not in last_note or when > last_note[cid]):
                last_note[cid] = when
    sched: dict[str, list[dict[str, Any]]] = {}
    for t in act.get("tasks", []):
        if str(t.get("scheduledForId")) != uid or t.get("isCleared"):
            continue
        when = _parse_dt(t.get("startTime"))
        entry = {"type": str(t.get("activityTypeName") or ""), "date": when.astimezone(tz).date().isoformat() if when else "",
                 "time": when.astimezone(tz).strftime("%H:%M") if when else "", "subject": str(t.get("subject") or "")}
        for c in t.get("contacts") or []:
            sched.setdefault(str(c.get("id")), []).append(entry)

    def last_touch_for(contact: dict[str, Any] | None, cid: str | None) -> tuple[date | None, str]:
        stamps: list[tuple[datetime, str]] = []
        if cid and cid in last_note:
            stamps.append((last_note[cid], f"{rep['name'].split()[0]} note"))
        if contact:
            for fld, label in (("lastReach", "ACT last reach"), ("lastMeeting", "ACT last meeting"), ("lastAttempt", "ACT last attempt")):
                when = _parse_dt(contact.get(fld))
                if when:
                    stamps.append((when, label))
        if not stamps:
            return None, ""
        when, label = max(stamps, key=lambda s: s[0])
        return when.astimezone(tz).date(), label

    rows: list[dict[str, Any]] = []
    used_contacts: set[str] = set()
    duplicates: list[str] = []

    def add_row(*, key: str, name: str, tier: str, tier_source: str, address: str, city: str, state: str, zipc: str,
                lat: Any, lon: Any, sales_2025: float | None, sales_2026: float | None, contact: dict[str, Any] | None,
                cid: str | None, book_tier: str, tier_path: str, geo_flag: str = "") -> None:
        touch_date, touch_label = last_touch_for(contact, cid)
        acts = sched.get(cid or "", [])
        meetings = [a for a in acts if a["type"] == "Meeting"]
        calls = [a for a in acts if a["type"] == "Call"]
        days_since = (today - touch_date).days if touch_date else None
        score = TIER_BASE_SCORE[tier]
        why: list[str] = []
        if meetings:
            score += 1000
            why.append(f"ACT Meeting {meetings[0]['date']} {meetings[0]['time']} ({meetings[0]['subject'] or 'no subject'})")
        if calls:
            score += 120
            why.append(f"ACT Call reminder {calls[0]['date']} ({calls[0]['subject'][:40] or 'no subject'})")
        act_only = tier_source == "ACT group"
        manager_why: list[str] = []  # dollar detail, manager outputs only
        if tier in ("A", "B", "C"):
            why.append(f"Tier {tier} account")
            manager_why.append(f"Tier {tier} (book pace): 2026 YTD ${sales_2026:,.0f}" + (f", 2025 ${sales_2025:,.0f}" if sales_2025 is not None else ""))
        elif book_tier in ("HISTORICAL", "NO SALES", "NEGATIVE"):
            if sales_2025:
                score += min(sales_2025 / 100.0, 80)
            why.append("Tier O — lapsed account, no 2026 orders in book")
            manager_why.append(f"O lapsed: 2025 ${sales_2025 or 0:,.0f}, no 2026 orders in book")
        else:
            why.append("Tier O — ACT metro-group contact, no sales in territory book")
        if days_since is None:
            score += 0 if act_only else 60 if tier != "O" else 20
            why.append("no rep touch on record")
        else:
            # staleness matters for revenue accounts; an ancient ACT lastReach on a prospect must not outrank a C account
            score += 0 if act_only else min(days_since, 180) / (2.0 if tier != "O" else 4.0)
            if act_only and days_since <= 30:
                score += 15  # rep is actively working this prospect
            why.append(f"last touch {touch_date} ({touch_label}, {days_since}d ago)")
        if geo_flag:
            why.append(geo_flag)
        why_manager = " | ".join(manager_why + why)
        rows.append({
            "account_key": key, "account": name, "tier": tier, "tier_source": tier_source, "book_tier": book_tier, "tier_path": tier_path,
            "address": address, "city": city, "state": state, "zip": zipc, "latitude": lat, "longitude": lon,
            "sales_2025": sales_2025, "sales_2026_ytd": sales_2026, "last_touch": touch_date.isoformat() if touch_date else "",
            "last_touch_source": touch_label, "days_since_touch": days_since, "act_contact_id": cid or "",
            "scheduled": "; ".join(f"{a['type']} {a['date']} {a['time']}".strip() for a in acts),
            "meeting_date": meetings[0]["date"] if meetings else "", "priority_score": round(score, 1), "why": " | ".join(why), "why_manager": why_manager,
            "phone": str((contact or {}).get("businessPhone") or ""), "buyer": str((contact or {}).get("fullName") or ""),
        })

    # Book coordinates that are shared by two accounts are a geocode fallback, not two stores at one pin.
    coord_counts: dict[tuple[float, float], int] = {}
    for acc in book_accounts:
        if acc.get("latitude") is not None and acc.get("longitude") is not None:
            pin = (round(float(acc["latitude"]), 5), round(float(acc["longitude"]), 5))
            coord_counts[pin] = coord_counts.get(pin, 0) + 1

    for acc in book_accounts:
        contact = matches.get(acc["id"])
        cid = str(contact["id"]) if contact else None
        if cid:
            used_contacts.add(cid)
        address = str(acc.get("address") or "").split("|")[0].strip()
        lat, lon, geo_flag = acc.get("latitude"), acc.get("longitude"), ""
        if lat is not None and lon is not None and coord_counts.get((round(float(lat), 5), round(float(lon), 5)), 0) > 1:
            a = _addr(contact) if contact else {}
            if a.get("latitude") is not None and a.get("longitude") is not None:
                lat, lon = a["latitude"], a["longitude"]
                geo_flag = "book pin shared with another account; ACT contact coordinates used"
            else:
                geo_flag = "WARNING: book pin shared with another account; verify address before driving"
        add_row(key=acc["id"], name=acc["name"], tier=book_tier_label(acc.get("tier")), tier_source="territory book",
                address=address, city=str(acc.get("city") or ""), state=str(acc.get("state") or ""), zipc=str(acc.get("zip") or ""),
                lat=lat, lon=lon, sales_2025=_cents(acc.get("sales_2025_cents")),
                sales_2026=_cents(acc.get("sales_2026_ytd_cents")), contact=contact, cid=cid,
                book_tier=str(acc.get("tier") or ""), tier_path=str(acc.get("tier_path") or ""), geo_flag=geo_flag)

    # ACT metro-group contacts not in the book -> O prospects (inside the metro radius when geocoded, not a duplicate of a book account)
    for c in [g for g in act.get("group_contacts", []) if str(g.get("id")) in contacts_pool]:
        cid = str(c["id"])
        if cid in used_contacts:
            continue
        a = _addr(c)
        lat, lon = a.get("latitude"), a.get("longitude")
        if area["kind"] == "metro" and lat is not None and lon is not None:
            if haversine_miles((float(lat), float(lon)), tuple(area["center"])) > float(area["radius_miles"]):
                continue
        if str(a.get("state") or "").upper() != area["state"]:
            continue
        twin = next((acc for acc in book_accounts if similar_names(acc["name"], c.get("company") or "") and _same_place(acc, c)), None)
        if twin is not None:
            duplicates.append(f"ACT duplicate skipped: '{c.get('company')}' ({a.get('city')}) ~ book account {twin['name']}")
            continue
        used_contacts.add(cid)
        add_row(key=f"act_{cid}", name=str(c.get("company") or c.get("fullName") or "(no company)"), tier="O", tier_source="ACT group",
                address=str(a.get("line1") or ""), city=str(a.get("city") or ""), state=str(a.get("state") or ""),
                zipc=str(a.get("postalCode") or ""), lat=lat, lon=lon, sales_2025=None, sales_2026=None, contact=c, cid=cid,
                book_tier="", tier_path="")

    frame = pd.DataFrame(rows)
    frame.attrs["duplicates"] = duplicates
    if frame.empty:
        return frame
    frame["tier_rank"] = frame["tier"].map(TIER_RANK)
    ordered = frame.sort_values(["priority_score", "tier_rank", "account"], ascending=[False, True, True], kind="stable").reset_index(drop=True)
    ordered.attrs["duplicates"] = duplicates
    return ordered


# --------------------------------------------------------------------------- selection + routing
@dataclass
class Plan:
    rep: dict[str, Any]
    area: dict[str, Any]
    week: tuple[date, date]
    field_days: list[date]
    anchor: tuple[float, float]
    anchor_label: str
    candidates: pd.DataFrame
    selected: pd.DataFrame
    skipped: pd.DataFrame
    route: pd.DataFrame
    daily_summary: list[dict[str, Any]]
    routing_basis: str
    notes: list[str] = field(default_factory=list)
    act_window: dict[str, Any] = field(default_factory=dict)
    generated_at: str = ""


def field_days_for(week: tuple[date, date], weekdays: list[int]) -> list[date]:
    monday = week[0]
    return [monday + timedelta(days=i) for i in range(7) if (monday + timedelta(days=i)).weekday() in weekdays]


def select_stops(candidates: pd.DataFrame, *, capacity: int, field_days: list[date]) -> tuple[pd.DataFrame, pd.DataFrame]:
    if candidates.empty:
        return candidates, candidates
    work = candidates.copy()
    routable = work["latitude"].notna() & work["longitude"].notna()
    day_set = {d.isoformat() for d in field_days}
    locked = work["meeting_date"].isin(day_set) & routable
    reasons: dict[str, str] = {}
    chosen: list[str] = list(work.loc[locked, "account_key"])
    for row in work.itertuples(index=False):
        key = row.account_key
        if key in chosen:
            continue
        if not (pd.notna(row.latitude) and pd.notna(row.longitude)):
            reasons[key] = "no coordinates (fix address/geocode)"
            continue
        if len(chosen) < capacity:
            chosen.append(key)
        else:
            reasons.setdefault(key, f"over capacity ({capacity} stops); tier {row.tier}")
    selected = work[work["account_key"].isin(chosen)].copy()
    skipped = work[~work["account_key"].isin(chosen)].copy()
    skipped["skip_reason"] = skipped["account_key"].map(reasons).fillna("lower priority")
    return selected.reset_index(drop=True), skipped.reset_index(drop=True)


def route_plan(selected: pd.DataFrame, *, field_days: list[date], anchor: tuple[float, float], anchor_label: str,
               stops_per_day: int, road_matrix_fn: Callable[[list[tuple[float, float]]], list[list[float]]] | None,
               metro_mph: float, air_factor: float) -> tuple[pd.DataFrame, list[dict[str, Any]], str, list[str]]:
    notes: list[str] = []
    if selected.empty:
        return selected, [], "none", ["no routable stops"]
    anchors = [{"date": d.isoformat(), "start": anchor, "end": anchor, "start_label": anchor_label, "end_label": anchor_label} for d in field_days]
    day_set = {d.isoformat() for d in field_days}
    locks = {str(r.account_key): r.meeting_date for r in selected.itertuples(index=False) if r.meeting_date in day_set}
    plan = optimize_daily_anchor_plan(selected, daily_anchors=anchors, max_stops_per_day=stops_per_day, appointment_dates=locks)
    basis = "air distance x %.2f" % air_factor
    parts: list[pd.DataFrame] = []
    summary: list[dict[str, Any]] = []
    for day_number, d in enumerate(field_days, start=1):
        day_rows = plan[plan["planned_date"] == d.isoformat()].copy()
        if day_rows.empty:
            summary.append({"date": d.isoformat(), "day": day_number, "stops": 0, "total_miles": 0.0, "drive_minutes": 0})
            continue
        matrix = None
        if road_matrix_fn is not None:
            try:
                pts = [anchor] + [(float(r.latitude), float(r.longitude)) for r in day_rows.itertuples(index=False)] + [anchor]
                matrix = road_matrix_fn(pts)
                basis = "OSRM traffic-free road miles"
            except Exception as exc:  # fall back to air distance; say so
                notes.append(f"{d.isoformat()}: road matrix unavailable ({str(exc)[:80]}); air-distance estimate used")
        ordered = optimize_open_path(day_rows.drop(columns=[c for c in ("stop_number", "leg_miles") if c in day_rows.columns]),
                                     start=anchor, end=anchor, distance_matrix=matrix)
        factor = 1.0 if matrix is not None else air_factor
        ordered["leg_miles_est"] = (ordered["leg_miles"] * factor).round(1)
        ordered["drive_minutes_est"] = (ordered["leg_miles_est"] / metro_mph * 60).round(0).astype(int)
        # return leg to anchor
        last = ordered.iloc[-1]
        if matrix is not None:
            back = float(matrix[len(ordered)][len(ordered) + 1])
        else:
            back = haversine_miles((float(last.latitude), float(last.longitude)), anchor) * air_factor
        ordered["planned_date"] = d.isoformat()
        ordered["day"] = day_number
        ordered["daily_stop"] = range(1, len(ordered) + 1)
        day_miles = round(float(ordered["leg_miles_est"].sum() + back), 1)
        summary.append({"date": d.isoformat(), "day": day_number, "stops": len(ordered), "total_miles": day_miles,
                        "drive_minutes": int(round(day_miles / metro_mph * 60)), "return_leg_miles": round(back, 1)})
        parts.append(ordered)
    route = pd.concat(parts, ignore_index=True) if parts else selected.head(0)
    return route, summary, basis, notes


def build_plan(*, rep: dict[str, Any], area: dict[str, Any], week: tuple[date, date], cfg: dict[str, Any],
               act: dict[str, Any], book: list[dict[str, Any]], today: date, anchor: tuple[float, float] | None = None,
               anchor_label: str = "", road_matrix_fn: Callable[..., Any] | None = None, stops_per_day: int | None = None,
               field_days: list[date] | None = None) -> Plan:
    defaults = cfg["defaults"]
    tz = ZoneInfo(defaults.get("timezone", "America/Phoenix"))
    field_days = field_days or field_days_for(week, defaults["field_weekdays"])
    stops_per_day = int(stops_per_day or defaults["stops_per_day"])
    in_area = accounts_in_area(book, area)
    candidates = build_candidates(book_accounts=in_area, act=act, rep=rep, area=area, week=week, tz=tz, today=today)
    notes: list[str] = []
    if anchor is None:
        if area.get("center"):
            anchor = (float(area["center"][0]), float(area["center"][1]))
            anchor_label = anchor_label or f"{area['label']} center (pass --anchor lat,lon for hotel/home)"
        elif not candidates.empty and candidates["latitude"].notna().any():
            anchor = (float(candidates["latitude"].astype(float).mean()), float(candidates["longitude"].astype(float).mean()))
            anchor_label = anchor_label or "account centroid (pass --anchor lat,lon for hotel/home)"
        else:
            anchor, anchor_label = (0.0, 0.0), "no anchor (no coordinates)"
    selected, skipped = select_stops(candidates, capacity=stops_per_day * len(field_days), field_days=field_days)
    route, summary, basis, route_notes = route_plan(selected, field_days=field_days, anchor=anchor, anchor_label=anchor_label,
                                                     stops_per_day=stops_per_day, road_matrix_fn=road_matrix_fn,
                                                     metro_mph=float(defaults["metro_mph"]), air_factor=float(defaults["air_to_road_factor"]))
    notes += route_notes
    notes += list(candidates.attrs.get("duplicates", []))
    owner_note = f"ACT contacts owned by {rep['name']}: not used (ACT does not support owner filtering on contacts; legacy owners are not membership)."
    notes.append(owner_note)
    notes.append(f"Territory book accounts in area: {len(in_area)}; ACT metro-group contacts: {len(act.get('group_contacts', []))}; "
                 f"state contacts scanned for matching: {len(act.get('state_contacts', []))}; rep tasks in week: {len(act.get('tasks', []))}; "
                 f"rep notes in lookback: {len(act.get('notes', []))}.")
    return Plan(rep=rep, area=area, week=week, field_days=field_days, anchor=anchor, anchor_label=anchor_label, candidates=candidates,
                selected=selected, skipped=skipped, route=route, daily_summary=summary, routing_basis=basis, notes=notes,
                act_window=act.get("window", {}), generated_at=datetime.now(tz).strftime("%Y-%m-%d %H:%M %Z"))


# --------------------------------------------------------------------------- rendering
def _money(value: Any) -> str:
    return "" if value is None or (isinstance(value, float) and pd.isna(value)) else f"${float(value):,.0f}"


TIER_LEGEND_REP = "Tier labels: A · B · C · O (no current sales / ACT-only)."
TIER_LEGEND_MANAGER = "Tier labels: A (>$8k) · B ($3k–$8k) · C (<$3k) · O (no current sales / ACT-only). MANAGER COPY — contains account dollars; do not forward to reps."


def _why(row: Any, manager: bool) -> str:
    return str(getattr(row, "why_manager", "") or row.why) if manager else str(row.why)


def render_markdown(plan: Plan, manager: bool = False) -> str:
    if not manager:
        plan = rep_safe_plan(plan)
    monday, sunday = plan.week
    L = [f"# {plan.rep['name']} — {plan.area['label']} — week of {monday:%b %d}–{sunday:%b %d, %Y}",
         f"Field days: {', '.join(d.strftime('%a %m/%d') for d in plan.field_days)} · start/end each day: {plan.anchor_label} · "
         f"routing: {plan.routing_basis} · drive times are estimates at metro speed.",
         f"{TIER_LEGEND_MANAGER if manager else TIER_LEGEND_REP} ACT read-only; generated {plan.generated_at}.",
         ""]
    if plan.route.empty:
        L.append("**No routable stops.** " + " ".join(plan.notes))
    for day in plan.daily_summary:
        d = date.fromisoformat(day["date"])
        L.append(f"## Day {day['day']} — {d:%A %b %d} · {day['stops']} stops · ~{day['total_miles']} mi · ~{day['drive_minutes']} min driving")
        rows = plan.route[plan.route["planned_date"] == day["date"]]
        if rows.empty:
            L.append("_No stops assigned._")
        else:
            L.append("| # | Tier | Account | Address | Drive from prior | Why this stop |")
            L.append("|---|---|---|---|---|---|")
            for r in rows.itertuples(index=False):
                addr = ", ".join(x for x in (r.address, r.city, r.state, r.zip) if x)
                L.append(f"| {r.daily_stop} | **{r.tier}** | {r.account} | {addr} | {r.leg_miles_est} mi / {r.drive_minutes_est} min | {_why(r, manager)} |")
            L.append(f"Return to {plan.anchor_label.split(' (')[0]}: ~{day.get('return_leg_miles', 0)} mi")
        L.append("")
    L.append("## Skipped / low priority")
    if plan.skipped.empty:
        L.append("_None — every candidate fits the week._")
    else:
        for r in plan.skipped.itertuples(index=False):
            L.append(f"- **{r.tier}** {r.account} ({r.city}, {r.state}) — {r.skip_reason}; {_why(r, manager)}")
    L.append("")
    L.append("## Data notes")
    for n in plan.notes:
        L.append(f"- {n}")
    return "\n".join(L) + "\n"


def render_html(plan: Plan, manager: bool = False) -> str:
    if not manager:
        plan = rep_safe_plan(plan)
    monday, sunday = plan.week
    e = html.escape

    def tier_badge(t: str) -> str:
        return f'<span class="tier" style="background:{TIER_COLORS.get(t, "#777")}">{e(t)}</span>'

    parts = [f"<!doctype html><html><head><meta charset='utf-8'><title>{e(plan.rep['name'])} {e(plan.area['label'])} plan</title>",
             "<style>body{font-family:Segoe UI,Arial,sans-serif;margin:24px;font-size:13px}table{border-collapse:collapse;width:100%;margin-bottom:8px}"
             "th,td{border:1px solid #bbb;padding:4px 6px;vertical-align:top;text-align:left}th{background:#eee}"
             ".tier{display:inline-block;color:#fff;font-weight:bold;padding:1px 7px;border-radius:3px;min-width:14px;text-align:center}"
             "h1{font-size:18px;margin:0 0 4px}h2{font-size:15px;margin:14px 0 4px}.meta{color:#444}@media print{body{margin:8mm}}</style></head><body>",
             f"<h1>{e(plan.rep['name'])} — {e(plan.area['label'])} — week of {monday:%b %d}–{sunday:%b %d, %Y}</h1>",
             f"<div class='meta'>Field days: {e(', '.join(d.strftime('%a %m/%d') for d in plan.field_days))} · start/end: {e(plan.anchor_label)} · "
             f"routing: {e(plan.routing_basis)} · drive times estimated at metro speed. {e(TIER_LEGEND_MANAGER if manager else TIER_LEGEND_REP)} "
             f"ACT read-only · generated {e(plan.generated_at)}</div>"]
    for day in plan.daily_summary:
        d = date.fromisoformat(day["date"])
        parts.append(f"<h2>Day {day['day']} — {d:%A %b %d} · {day['stops']} stops · ~{day['total_miles']} mi · ~{day['drive_minutes']} min driving</h2>")
        rows = plan.route[plan.route["planned_date"] == day["date"]]
        if rows.empty:
            parts.append("<p><i>No stops assigned.</i></p>")
            continue
        parts.append("<table><tr><th>#</th><th>Tier</th><th>Account</th><th>Address</th><th>Drive from prior</th><th>Why this stop</th></tr>")
        for r in rows.itertuples(index=False):
            addr = ", ".join(x for x in (r.address, r.city, r.state, r.zip) if x)
            parts.append(f"<tr><td>{r.daily_stop}</td><td>{tier_badge(r.tier)}</td><td>{e(r.account)}</td><td>{e(addr)}</td>"
                         f"<td>{r.leg_miles_est} mi / {r.drive_minutes_est} min</td><td>{e(_why(r, manager))}</td></tr>")
        parts.append(f"</table><div class='meta'>Return to {e(plan.anchor_label.split(' (')[0])}: ~{day.get('return_leg_miles', 0)} mi</div>")
    parts.append("<h2>Skipped / low priority</h2>")
    if plan.skipped.empty:
        parts.append("<p><i>None — every candidate fits the week.</i></p>")
    else:
        parts.append("<ul>" + "".join(f"<li>{tier_badge(r.tier)} {e(r.account)} ({e(r.city)}, {e(r.state)}) — {e(r.skip_reason)}; {e(_why(r, manager))}</li>"
                                      for r in plan.skipped.itertuples(index=False)) + "</ul>")
    parts.append("<h2>Data notes</h2><ul>" + "".join(f"<li>{e(n)}</li>" for n in plan.notes) + "</ul></body></html>")
    return "".join(parts)


REP_COLUMNS = (
    "account_key", "account", "tier", "tier_source", "address", "city", "state", "zip",
    "latitude", "longitude", "last_touch", "last_touch_source", "days_since_touch",
    "act_contact_id", "scheduled", "meeting_date", "phone", "buyer", "skip_reason",
    "planned_date", "day", "daily_stop", "stop_number", "leg_miles", "leg_miles_est", "drive_minutes_est", "why",
)


def _safe_text(value: Any) -> Any:
    # Free text (including ACT subjects) is not a financial source for rep delivery.
    if isinstance(value, str) and (re.search(r"[$€£]|\b(?:USD|YTD|revenue|balance|subtotal|financial|sales[_ ]?\d|\d[\d,.]*\s*(?:dollars|sales))", value, re.I)):
        return "[manager detail omitted]"
    return value


def _rep_why(row: Any) -> str:
    # Rebuild from operational fields, never trust legacy why/why_manager or task subjects.
    tier = str(getattr(row, "tier", "O"))
    parts = [f"Tier {tier} account" if tier != "O" else "Tier O — lapsed account" if getattr(row, "tier_source", "") == "territory book" else "Tier O — ACT metro-group contact"]
    scheduled = getattr(row, "scheduled", "")
    for kind, day, clock in re.findall(r"(Meeting|Call) (\d{4}-\d{2}-\d{2})(?: (\d{2}:\d{2}))?", str(scheduled)):
        parts.append(f"ACT {kind}{' reminder' if kind == 'Call' else ''} {day} {clock}".strip())
    touch = str(getattr(row, "last_touch", "") or "")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", touch):
        parts.append(f"last touch {touch} ({_safe_text(getattr(row, 'last_touch_source', ''))})")
    else:
        parts.append("no rep touch on record")
    for warning in ("book pin shared with another account; ACT contact coordinates used", "WARNING: book pin shared with another account; verify address before driving"):
        if warning in str(getattr(row, "why", "")):
            parts.append(warning)
    return " | ".join(parts)


def rep_safe_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """Allowlist operational fields; unknown future financial columns fail closed."""
    safe = frame[[c for c in REP_COLUMNS if c in frame.columns]].copy()
    if not frame.empty:
        safe["why"] = [_rep_why(r) for r in frame.itertuples(index=False)]
    for col in safe.columns:
        safe[col] = safe[col].map(_safe_text)
    return safe


def rep_safe_plan(plan: Plan) -> Plan:
    return replace(plan,
        rep={k: _safe_text(v) for k, v in plan.rep.items() if k in ("name", "territory")},
        area={k: _safe_text(v) for k, v in plan.area.items() if k in ("key", "label", "kind", "state", "territory", "center", "radius_miles")},
        candidates=rep_safe_frame(plan.candidates), selected=rep_safe_frame(plan.selected),
        skipped=rep_safe_frame(plan.skipped), route=rep_safe_frame(plan.route),
        notes=[_safe_text(n) for n in plan.notes], anchor_label=_safe_text(plan.anchor_label))


def _records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    return json.loads(frame.to_json(orient="records")) if not frame.empty else []


def write_outputs(plan: Plan, out_dir: Path, manager: bool = False) -> dict[str, Path]:
    """Always writes REP-SAFE files (tier labels only, no dollars). manager=True also writes *_manager files with full detail."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"rep_plan_{_norm(plan.rep['name']).replace(' ', '_')}_{plan.area['key']}_{plan.week[0].isoformat()}"
    cols = ["day", "planned_date", "daily_stop", "tier", "account", "address", "city", "state", "zip", "buyer", "phone",
            "leg_miles_est", "drive_minutes_est", "last_touch", "scheduled", "sales_2025", "sales_2026_ytd", "why", "why_manager", "act_contact_id"]
    route = plan.route if not plan.route.empty else pd.DataFrame(columns=cols)
    route = route[[c for c in cols if c in route.columns]]
    paths: dict[str, Path] = {}
    original_plan = plan
    for is_manager in ((False, True) if manager else (False,)):
        plan = original_plan if is_manager else rep_safe_plan(original_plan)
        route = plan.route[[c for c in cols if c in plan.route.columns]] if not plan.route.empty else pd.DataFrame(columns=cols)
        suffix = "_manager" if is_manager else ""
        k = "_manager" if is_manager else ""
        paths[f"md{k}"] = out_dir / f"{stem}{suffix}.md"
        paths[f"html{k}"] = out_dir / f"{stem}{suffix}.html"
        paths[f"csv{k}"] = out_dir / f"{stem}{suffix}_stops.csv"
        paths[f"json{k}"] = out_dir / f"{stem}{suffix}.json"
        paths[f"md{k}"].write_text(render_markdown(plan, manager=is_manager), encoding="utf-8")
        paths[f"html{k}"].write_text(render_html(plan, manager=is_manager), encoding="utf-8")
        scrub = (lambda f: f) if is_manager else rep_safe_frame
        scrub(route).to_csv(paths[f"csv{k}"], index=False, encoding="utf-8")
        paths[f"json{k}"].write_text(json.dumps({
            "audience": "manager (contains account dollars; do not forward to reps)" if is_manager else "rep-safe (tier labels only, no dollars)",
            "rep": plan.rep, "area": {kk: v for kk, v in plan.area.items()}, "week": [d.isoformat() for d in plan.week],
            "field_days": [d.isoformat() for d in plan.field_days], "anchor": plan.anchor, "anchor_label": plan.anchor_label,
            "routing_basis": plan.routing_basis, "daily_summary": plan.daily_summary, "notes": plan.notes, "act_window": plan.act_window,
            "generated_at": plan.generated_at, "candidates": _records(scrub(plan.candidates)),
            "route": _records(scrub(route)), "skipped": _records(scrub(plan.skipped)),
        }, indent=1, default=str), encoding="utf-8")
    return paths


# --------------------------------------------------------------------------- orchestration
def run_rep_mode(*, rep_text: str, area_text: str, week_text: str | date | None, out_dir: Path, today: date | None = None,
                 fetch: Fetch | None = None, cfg_path: Path = CONFIG_PATH, anchor: tuple[float, float] | None = None,
                 anchor_label: str = "", use_osrm: bool = True, osrm_cache: Path | None = None, stops_per_day: int | None = None,
                 book_override: list[dict[str, Any]] | None = None, manager: bool = False,
                 act_override: dict[str, Any] | None = None) -> tuple[Plan, dict[str, Path]]:
    """act_override: a saved *_act_raw.json pull (offline replay; no ACT calls at all)."""
    cfg = load_config(cfg_path)
    import os

    if not os.getenv("TCC_REP_EXCLUSIONS"):
        # Do-not-route rules travel with the rep config in use (not a hardcoded list).
        set_exclusions(compile_exclusions(cfg.get("exclusions")))
    today = today or date.today()
    rep = resolve_rep(rep_text, cfg)
    area = resolve_area(area_text, cfg)
    if area["territory"] != rep["territory"]:
        raise RepModeError(f"{area['label']} is in {cfg['territories'][area['territory']]['label']}, but {rep['name']} covers "
                           f"{cfg['territories'][rep['territory']]['label']}")
    week = resolve_week(week_text, today)
    tz = ZoneInfo(cfg["defaults"].get("timezone", "America/Phoenix"))
    if act_override is not None:
        act = act_override
    else:
        fetch = fetch or act_fetch_from_env()
        act = pull_act(fetch, rep=rep, area=area, week=week, touch_lookback_days=int(cfg["defaults"]["touch_lookback_days"]), tz=tz)
    book = book_override if book_override is not None else load_book(cfg["territories"][rep["territory"]]["book"])
    road_fn = None
    if use_osrm:
        from .osrm_client import get_road_miles_matrix

        cache = osrm_cache or ROOT / "data" / "osrm"
        road_fn = lambda pts: get_road_miles_matrix(pts, cache_dir=cache)  # noqa: E731
    plan = build_plan(rep=rep, area=area, week=week, cfg=cfg, act=act, book=book, today=today, anchor=anchor,
                      anchor_label=anchor_label, road_matrix_fn=road_fn, stops_per_day=stops_per_day)
    paths = write_outputs(plan, out_dir, manager=manager)
    if manager:
        private = Path(out_dir) / "manager-only"
        private.mkdir(parents=True, exist_ok=True)
        (private / f"{paths['json'].stem}_manager_act_raw.json").write_text(json.dumps(act, indent=1, default=str), encoding="utf-8")
    return plan, paths

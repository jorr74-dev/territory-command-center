from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from territory_command_center import rep_mode as rm

TODAY = date(2026, 10, 26)
REP_ALEX = "00000000-0000-4000-8000-000000000017"
REP_MORGAN = "00000000-0000-4000-8000-000000000018"


@pytest.fixture
def cfg(tmp_path: Path) -> Path:
    payload = {
        "reps": [
            {"name": "Alex Rivera", "aliases": ["alex", "rivera"], "email": "alex@x", "act_user_id": REP_ALEX, "territory": "south-central"},
            {"name": "Morgan Lee", "aliases": ["morgan", "mo", "lee"], "email": "morgan@x", "act_user_id": REP_MORGAN, "territory": "southeast"},
        ],
        "territories": {
            "south-central": {"label": "South Central", "book": str(tmp_path / "sc.json"), "states": ["TX", "LA"]},
            "southeast": {"label": "Southeast", "book": str(tmp_path / "se.json"), "states": ["GA", "AL"]},
        },
        "metros": {
            "dallas": {"label": "Dallas-Fort Worth, TX", "territory": "south-central", "state": "TX", "aliases": ["dallas", "dfw"],
                       "center": [32.7767, -96.797], "radius_miles": 50, "act_group_ids": ["g-dallas"]},
            "atlanta": {"label": "Atlanta, GA", "territory": "southeast", "state": "GA", "aliases": ["atlanta", "atl"],
                        "center": [33.749, -84.388], "radius_miles": 45, "act_group_ids": ["g-atl"]},
        },
        "defaults": {"field_weekdays": [1, 2, 3, 4], "stops_per_day": 2, "touch_lookback_days": 120, "metro_mph": 30,
                     "air_to_road_factor": 1.3, "timezone": "America/Phoenix"},
    }
    path = tmp_path / "reps.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    book = {"rep": {"id": "south-central"}, "accounts": [
        {"id": "sc_a", "name": "TRINITY OAK CIGARS", "address": "1 Main St | ", "city": "DALLAS", "state": "TX", "zip": "75201", "tier": "A",
         "sales_2024_cents": 900000, "sales_2025_cents": 950000, "sales_2026_ytd_cents": 700000, "tier_path": "A -> A -> PACE A",
         "latitude": 32.78, "longitude": -96.80},
        {"id": "sc_b", "name": "PLANO LEAF SHOP", "address": "2 Elm St | ", "city": "PLANO", "state": "TX", "zip": "75023", "tier": "B",
         "sales_2024_cents": 400000, "sales_2025_cents": 350000, "sales_2026_ytd_cents": 300000, "tier_path": "B -> B -> PACE B",
         "latitude": 33.02, "longitude": -96.70},
        {"id": "sc_c", "name": "ARLINGTON HUMIDOR", "address": "3 Oak St | ", "city": "ARLINGTON", "state": "TX", "zip": "76010", "tier": "C",
         "sales_2024_cents": 100000, "sales_2025_cents": 120000, "sales_2026_ytd_cents": 90000, "tier_path": "C -> C -> PACE C",
         "latitude": 32.73, "longitude": -97.11},
        {"id": "sc_h", "name": "OLD LAPSED LOUNGE", "address": "4 Pine St | ", "city": "IRVING", "state": "TX", "zip": "75039", "tier": "HISTORICAL",
         "sales_2024_cents": 500000, "sales_2025_cents": 450000, "sales_2026_ytd_cents": None, "tier_path": "B -> B -> PACE HISTORICAL",
         "latitude": 32.85, "longitude": -96.95},
        {"id": "sc_far", "name": "HOUSTON FAR AWAY", "address": "5 Gulf St | ", "city": "HOUSTON", "state": "TX", "zip": "77002", "tier": "A",
         "sales_2024_cents": 900000, "sales_2025_cents": 950000, "sales_2026_ytd_cents": 900000, "tier_path": "A -> A -> PACE A",
         "latitude": 29.76, "longitude": -95.37},
        {"id": "sc_nogeo", "name": "NO COORDS CIGAR", "address": "6 Lost St | ", "city": "DALLAS", "state": "TX", "zip": "75201", "tier": "B",
         "sales_2024_cents": 400000, "sales_2025_cents": 350000, "sales_2026_ytd_cents": 300000, "tier_path": "B -> B -> PACE B",
         "latitude": None, "longitude": None},
    ]}
    (tmp_path / "sc.json").write_text(json.dumps(book), encoding="utf-8")
    (tmp_path / "se.json").write_text(json.dumps({"rep": {"id": "southeast"}, "accounts": []}), encoding="utf-8")
    return path


def contact(cid, company, city, lat=None, lon=None, state="TX", **extra):
    return {"id": cid, "company": company, "fullName": "Buyer", "businessPhone": "555",
            "businessAddress": {"line1": "x", "city": city, "state": state, "postalCode": "", "latitude": lat, "longitude": lon}, **extra}


def make_fetch(calls: list[str]):
    group_contacts = [
        contact("c1", "Trinity Oak Cigars", "Dallas", 32.78, -96.80, lastReach="2026-09-01T17:00:00+00:00"),
        contact("c9", "Brand New Prospect", "Dallas", 32.80, -96.75),
        contact("c10", "Far Prospect", "Amarillo", 35.22, -101.83),
        contact("c11", "Trinity Oak Cigar Co", "Dallas", 32.781, -96.801),  # second ACT record of the same store -> duplicate, not an O stop
    ]
    state_contacts = group_contacts + [contact("c2", "Plano Leaf Shop LLC", "Plano", 33.02, -96.70)]
    tasks = [
        {"id": "t1", "isCleared": False, "activityTypeName": "Meeting", "startTime": "2026-11-04T17:00:00+00:00", "subject": "Tasting",
         "scheduledForId": REP_ALEX, "contacts": [{"id": "c2"}]},
        {"id": "t2", "isCleared": False, "activityTypeName": "Call", "startTime": "2026-11-03T16:00:00+00:00", "subject": "follow up",
         "scheduledForId": REP_ALEX, "contacts": [{"id": "c1"}]},
        {"id": "t3", "isCleared": True, "activityTypeName": "Call", "startTime": "2026-11-03T16:00:00+00:00", "subject": "cleared",
         "scheduledForId": REP_ALEX, "contacts": [{"id": "c9"}]},
    ]
    notes = [
        {"id": "n1", "createUserID": REP_ALEX, "displayDate": "2026-10-20T15:00:00+00:00", "contacts": [{"id": "c1"}]},
        {"id": "n2", "createUserID": "someone-else", "displayDate": "2026-10-21T15:00:00+00:00", "contacts": [{"id": "c2"}]},
    ]

    def fetch(path: str):
        calls.append(path)
        assert "$top=" in path
        if path.startswith("/api/groups/g-dallas/contacts"):
            return group_contacts
        if path.startswith("/api/contacts?$filter=businessAddress/state eq 'TX'"):
            return state_contacts
        if path.startswith("/api/tasks?"):
            assert f"scheduledForId eq {REP_ALEX}" in path and "startTime ge 2026-11-02T07:00:00Z" in path and "startTime lt 2026-11-09T07:00:00Z" in path
            return tasks
        if path.startswith("/api/notes?"):
            return notes
        raise AssertionError(f"unexpected GET {path}")

    return fetch


def test_parse_request_phrase(cfg):
    config = rm.load_config(cfg)
    parsed = rm.parse_request("help me with Alex in Dallas next week", config, TODAY)
    assert parsed["rep"]["name"] == "Alex Rivera"
    assert parsed["area"]["key"] == "dallas"
    assert parsed["week"] == (date(2026, 11, 2), date(2026, 11, 8))
    parsed = rm.parse_request("Morgan in Atlanta week of Nov 2", config, TODAY)
    assert parsed["rep"]["name"] == "Morgan Lee" and parsed["area"]["key"] == "atlanta"
    assert parsed["week"][0] == date(2026, 11, 2)
    with pytest.raises(rm.RepModeError):
        rm.parse_request("help me with Bob in Narnia", config, TODAY)


def test_resolve_week_variants():
    assert rm.resolve_week("2026-11-05", TODAY) == (date(2026, 11, 2), date(2026, 11, 8))
    assert rm.resolve_week("this week", TODAY) == (date(2026, 10, 26), date(2026, 11, 1))
    assert rm.resolve_week(date(2026, 11, 8), TODAY) == (date(2026, 11, 2), date(2026, 11, 8))


def test_rep_mode_end_to_end_with_mocked_act(cfg, tmp_path):
    calls: list[str] = []
    plan, paths = rm.run_rep_mode(rep_text="alex", area_text="dallas", week_text="2026-11-02", out_dir=tmp_path / "out", today=TODAY,
                                  fetch=make_fetch(calls), cfg_path=cfg, use_osrm=False)
    assert all(c.startswith("/api/") for c in calls)  # GET paths only
    cands = plan.candidates
    # metro scope: Houston account excluded; Amarillo group contact excluded; lapsed + ACT-only labeled O
    assert "HOUSTON FAR AWAY" not in set(cands["account"])
    assert "Far Prospect" not in set(cands["account"])
    assert "Trinity Oak Cigar Co" not in set(cands["account"]) and any("ACT duplicate skipped" in n for n in plan.notes)
    tiers = dict(zip(cands["account"], cands["tier"]))
    assert tiers["TRINITY OAK CIGARS"] == "A" and tiers["OLD LAPSED LOUNGE"] == "O" and tiers["Brand New Prospect"] == "O"
    assert set(cands["tier"]) <= set(rm.TIER_LABELS)
    # matching: book account <-> ACT contact (exact and fuzzy 'LLC' suffix), last touch from rep note, meeting lock
    big_d = cands[cands["account"] == "TRINITY OAK CIGARS"].iloc[0]
    assert big_d["act_contact_id"] == "c1" and big_d["last_touch"] == "2026-10-20" and "Call reminder" in big_d["why"]
    plano = cands[cands["account"] == "PLANO LEAF SHOP"].iloc[0]
    assert plano["act_contact_id"] == "c2" and plano["meeting_date"] == "2026-11-04" and plano["last_touch"] == ""  # other author's note ignored
    # capacity 2/day x 4 days = 8 > candidates, so everything routable is selected; no-coords row skipped with reason
    assert "NO COORDS CIGAR" in set(plan.skipped["account"])
    assert plan.skipped.set_index("account").loc["NO COORDS CIGAR", "skip_reason"].startswith("no coordinates")
    route = plan.route
    assert route[route["account"] == "PLANO LEAF SHOP"]["planned_date"].iloc[0] == "2026-11-04"
    assert route["account_key"].is_unique and len(route) == len(plan.selected)
    assert (route.groupby("planned_date").size() <= 2).all()
    assert set(route["planned_date"]) <= {"2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06"}
    assert (route["drive_minutes_est"] >= 0).all()
    # outputs
    md = paths["md"].read_text(encoding="utf-8")
    assert "Alex Rivera — Dallas-Fort Worth, TX — week of Nov 02–Nov 08, 2026" in md
    assert "| **A** | TRINITY OAK CIGARS" in md and "Skipped / low priority" in md and "NO COORDS CIGAR" in md
    html = paths["html"].read_text(encoding="utf-8")
    for label in rm.TIER_LABELS:
        assert f'class="tier"' in html
    assert ">A<" in html and ">O<" in html  # literal tier letters, not color-only
    assert paths["csv"].exists() and paths["json"].exists()
    assert not (tmp_path / "out" / f"{paths['json'].stem}_act_raw.json").exists()


# dollar sign, comma-grouped thousands, or a 4+ digit number with decimals (9500.0) -> a dollar-like figure
DOLLAR_LIKE = re.compile(r"\$|\d{1,3}(?:,\d{3})+|\b\d{4,}\.\d+")


def test_rep_safe_outputs_have_no_dollars_and_manager_outputs_do(cfg, tmp_path):
    plan, paths = rm.run_rep_mode(rep_text="alex", area_text="dallas", week_text="2026-11-02", out_dir=tmp_path / "out", today=TODAY,
                                  fetch=make_fetch([]), cfg_path=cfg, use_osrm=False, manager=True)
    assert set(paths) == {"md", "html", "csv", "json", "md_manager", "html_manager", "csv_manager", "json_manager"}
    # rep-safe (default) files: tier labels only, never dollars or revenue-derived numbers
    for kind in ("md", "html", "csv", "json"):
        text = paths[kind].read_text(encoding="utf-8")
        assert "$" not in text, f"{kind} contains '$'"
        if kind == "csv":  # scan cell-by-cell so CSV delimiters between adjacent cells (zip,phone) are not read as thousands
            cells = pd.read_csv(paths[kind], dtype=str).fillna("").to_numpy().ravel().tolist() + list(pd.read_csv(paths[kind], dtype=str).columns)
            hits = [c for c in cells if DOLLAR_LIKE.search(c)]
            assert not hits, f"csv leaks a dollar-like figure: {hits[:3]!r}"
        else:
            assert not DOLLAR_LIKE.search(text), f"{kind} leaks a dollar-like figure: {DOLLAR_LIKE.search(text).group()!r}"
        for col in rm.MANAGER_ONLY_COLUMNS:
            assert col not in text, f"{kind} contains manager-only column {col}"
        assert "YTD" not in text and "score" not in text.lower()
    md = paths["md"].read_text(encoding="utf-8")
    assert "**A** | TRINITY OAK CIGARS" in md and "Tier A account" in md and "last touch 2026-10-20 (Alex note" in md
    assert "Tier O — lapsed account" in md and "Tier labels: A · B · C · O" in md
    rep_json = json.loads(paths["json"].read_text(encoding="utf-8"))
    assert rep_json["audience"].startswith("rep-safe")
    assert all(not (set(row) & set(rm.MANAGER_ONLY_COLUMNS)) for row in rep_json["candidates"] + rep_json["route"] + rep_json["skipped"])
    assert {row["tier"] for row in rep_json["route"]} <= set(rm.TIER_LABELS)
    # manager files keep today's full detail for Jimmy
    md_m = paths["md_manager"].read_text(encoding="utf-8")
    assert "2026 YTD $7,000, 2025 $9,500" in md_m and "MANAGER COPY" in md_m and "O lapsed: 2025 $4,500" in md_m
    assert "$7,000" in paths["html_manager"].read_text(encoding="utf-8")
    csv_m = paths["csv_manager"].read_text(encoding="utf-8")
    assert "sales_2025" in csv_m and "9500.0" in csv_m
    man_json = json.loads(paths["json_manager"].read_text(encoding="utf-8"))
    assert man_json["audience"].startswith("manager")
    big_d = next(r for r in man_json["candidates"] if r["account"] == "TRINITY OAK CIGARS")
    assert big_d["sales_2025"] == 9500.0 and "priority_score" in big_d and "$" in big_d["why_manager"]
    # in-memory frames still carry the manager detail; default renders are rep-safe
    assert "$" in plan.candidates["why_manager"].iloc[0] or "$" in " ".join(plan.candidates["why_manager"])
    assert not DOLLAR_LIKE.search(rm.render_markdown(plan)) and DOLLAR_LIKE.search(rm.render_markdown(plan, manager=True))


def test_default_run_writes_only_rep_safe_files(cfg, tmp_path):
    _, paths = rm.run_rep_mode(rep_text="alex", area_text="dallas", week_text="2026-11-02", out_dir=tmp_path / "out", today=TODAY,
                               fetch=make_fetch([]), cfg_path=cfg, use_osrm=False)
    assert set(paths) == {"md", "html", "csv", "json"}
    assert not list((tmp_path / "out").glob("*_manager*"))


def test_capacity_prioritizes_meetings_then_tier(cfg, tmp_path):
    plan, _ = rm.run_rep_mode(rep_text="alex", area_text="dallas", week_text="2026-11-02", out_dir=tmp_path / "out", today=TODAY,
                              fetch=make_fetch([]), cfg_path=cfg, use_osrm=False, stops_per_day=1)
    # capacity 4: meeting (Plano) + A (Trinity Oak) + ... ; Brand New Prospect (O, no history) should be skipped first
    assert "PLANO LEAF SHOP" in set(plan.selected["account"]) and "TRINITY OAK CIGARS" in set(plan.selected["account"])
    assert "Brand New Prospect" in set(plan.skipped["account"])
    assert plan.skipped.set_index("account").loc["Brand New Prospect", "skip_reason"].startswith("over capacity")


def test_rep_area_territory_mismatch(cfg, tmp_path):
    with pytest.raises(rm.RepModeError):
        rm.run_rep_mode(rep_text="morgan", area_text="dallas", week_text="2026-11-02", out_dir=tmp_path, today=TODAY,
                        fetch=make_fetch([]), cfg_path=cfg, use_osrm=False)


def test_thin_data_reports_no_stops(cfg, tmp_path):
    def empty_fetch(path: str):
        return []

    plan, paths = rm.run_rep_mode(rep_text="morgan", area_text="atlanta", week_text="2026-11-02", out_dir=tmp_path / "o", today=TODAY,
                                  fetch=empty_fetch, cfg_path=cfg, use_osrm=False)
    assert plan.route.empty and plan.candidates.empty
    assert "No routable stops" in paths["md"].read_text(encoding="utf-8")


def test_road_matrix_used_when_available(cfg, tmp_path):
    seen = []

    def road_fn(points):
        seen.append(len(points))
        n = len(points)
        return [[0.0 if i == j else 10.0 for j in range(n)] for i in range(n)]

    config = rm.load_config(cfg)
    rep = rm.resolve_rep("alex", config)
    area = rm.resolve_area("dallas", config)
    act = rm.pull_act(make_fetch([]), rep=rep, area=area, week=(date(2026, 11, 2), date(2026, 11, 8)), touch_lookback_days=120,
                      tz=rm.ZoneInfo("America/Phoenix"))
    plan = rm.build_plan(rep=rep, area=area, week=(date(2026, 11, 2), date(2026, 11, 8)), cfg=config, act=act,
                         book=rm.load_book(config["territories"]["south-central"]["book"]), today=TODAY, road_matrix_fn=road_fn)
    assert seen and plan.routing_basis.startswith("OSRM")
    assert (plan.route["leg_miles_est"] == 10.0).all()
    assert (plan.route["drive_minutes_est"] == 20).all()

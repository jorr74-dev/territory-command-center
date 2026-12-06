#!/usr/bin/env python3
"""TCC rep mode CLI (ACT read-only).

  python rep_mode.py "help me with Alex in Dallas next week"
  python rep_mode.py --rep "Morgan Lee" --area atlanta --week 2026-11-02
  python rep_mode.py --rep alex --area dallas --week 2026-11-02 --out reports/rep-routing-20261026
Options: --anchor LAT,LON (hotel/home start+end)  --stops-per-day N  --no-osrm (air-distance only)
         --from-raw PATH  offline replay from a saved *_act_raw.json (no ACT calls)
         --manager  also write *_manager.md/.html/_stops.csv/.json with account dollars (manager only; never forward to reps)
Default outputs are REP-SAFE: tier labels A/B/C/O only, no dollar or sales figures anywhere.
Run with the interpreter that has the dashboard requirements installed.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from territory_command_center.rep_mode import RepModeError, load_config, parse_request, render_markdown, run_rep_mode  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("phrase", nargs="?", help="natural phrase, e.g. 'help me with Alex in Dallas next week'")
    ap.add_argument("--rep")
    ap.add_argument("--area", help="metro key/alias (dallas, atlanta, houston) or territory state code (TX, GA)")
    ap.add_argument("--week", help="ISO date inside the week, 'next week', or 'week of Nov 2'")
    ap.add_argument("--out", default=str(ROOT / "data" / "rep_plans"))
    ap.add_argument("--anchor", help="LAT,LON start/end for each day (hotel or home)")
    ap.add_argument("--stops-per-day", type=int)
    ap.add_argument("--no-osrm", action="store_true")
    ap.add_argument("--today", help="override today's date (tests/replays)")
    ap.add_argument("--from-raw", help="offline replay from a saved *_act_raw.json (no ACT calls)")
    ap.add_argument("--manager", action="store_true", help="also write *_manager files with account dollars (manager eyes only)")
    args = ap.parse_args(argv)
    today = date.fromisoformat(args.today) if args.today else date.today()
    rep_text, area_text, week_text = args.rep, args.area, args.week
    if args.phrase:
        try:
            parsed = parse_request(args.phrase, load_config(), today)
        except RepModeError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        rep_text = rep_text or parsed["rep"]["name"]
        area_text = area_text or parsed["area"]["key"]
        week_text = week_text or parsed["week"][0]
    if not rep_text or not area_text:
        ap.error("need a phrase or --rep and --area")
    anchor = tuple(float(v) for v in args.anchor.split(",")) if args.anchor else None
    try:
        plan, paths = run_rep_mode(rep_text=rep_text, area_text=area_text, week_text=week_text, out_dir=Path(args.out), today=today,
                                   anchor=anchor, anchor_label="hotel/home anchor" if anchor else "", use_osrm=not args.no_osrm,
                                   stops_per_day=args.stops_per_day, manager=args.manager,
                                   act_override=json.loads(Path(args.from_raw).read_text(encoding="utf-8")) if args.from_raw else None)
    except RepModeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(render_markdown(plan, manager=args.manager))
    for kind, path in paths.items():
        print(f"[saved {kind}] {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

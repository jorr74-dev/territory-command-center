from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from territory_command_center.act_client import authorize, load_env_file, refresh_note_cache, refresh_task_cache, refresh_zone_cache
from territory_command_center.coverage import load_weekly_territory_calendar, note_refresh_contact_ids
from territory_command_center.data_model import _text
from territory_command_center.new_ledger_overlay import apply_new_ledger_current, load_new_ledger_overlay
from territory_command_center.schedule import load_cached_tasks
from territory_command_center.sources import load_cached_group_contacts, load_territory_master
from territory_command_center.territory_sync import build_synced_territory_calendar, load_territory_overrides, save_territory_calendar_cache

# Same TCC_* overrides and defaults as app.py so the CLI and app share caches/sources.
ROOT = Path(__file__).resolve().parent
ENV = Path(os.getenv("TCC_HERMES_ENV", str(ROOT / ".env")))
GROUPS = Path(os.getenv("TCC_ACT_GROUPS_PATH", str(ROOT / "data" / "private" / "act_groups.json")))
CACHE = Path(os.getenv("TCC_GROUP_CACHE", str(ROOT / "data" / "act_groups")))
TASK_CACHE = Path(os.getenv("TCC_TASK_CACHE", str(ROOT / "data" / "act_schedule.json")))
NOTE_CACHE = Path(os.getenv("TCC_NOTE_CACHE", str(ROOT / "data" / "act_notes.json")))
TERRITORY_CACHE = Path(os.getenv("TCC_TERRITORY_CACHE", str(ROOT / "data" / "act_territory_calendar.json")))
TERRITORY_OVERRIDES = Path(os.getenv("TCC_TERRITORY_OVERRIDES", str(ROOT / "config" / "territory_overrides.json")))
TERRITORY_WORKBOOK = Path(os.getenv("TCC_WEEKLY_TERRITORY_PATH", str(ROOT / "data" / "private" / "weekly_territory.xlsx")))
MASTER = Path(os.getenv("TCC_MASTER_PATH", str(ROOT / "data" / "private" / "territory_master.xlsx")))
NEW_ACCOUNTS_PATH = Path(os.getenv("TCC_NEW_ACCOUNTS_PATH", str(ROOT / "data" / "private" / "new_accounts.csv")))
TRANSACTIONS_PATH = Path(os.getenv("TCC_TRANSACTIONS_PATH", str(ROOT / "data" / "private" / "transactions.csv")))
REPORT_STATE_PATH = Path(os.getenv("TCC_REPORT_STATE_PATH", str(ROOT / "data" / "private" / "current_report_state.json")))
BASE_URL = "https://apius.act.com/act.web.api"
# Operator-private ACT user GUID: set TCC_ACT_OWNER_ID. The default is a non-functional placeholder.
OWNER_ID = os.getenv("TCC_ACT_OWNER_ID", "00000000-0000-4000-8000-000000000001")


def current_contact_ids_from_master(master: pd.DataFrame) -> list[str]:
    """Return the exact deduplicated ACT IDs from Shipping-current rows."""
    if "ACT Contact ID" not in master.columns:
        return []
    return sorted({
        str(value).strip()
        for value in master["ACT Contact ID"]
        if not pd.isna(value) and str(value).strip()
    })


def supplemental_contact_ids(master: pd.DataFrame, overlay: dict, groups: dict[str, list[dict]]) -> list[str]:
    """ACT aliases of promoted new-ledger accounts, using the app's overlay matching.

    Master rows form a minimal current identity frame (Office Account + ACT
    company) so whitelist accounts already on the Shipping master collide and
    are not re-added, exactly as in app.py.
    """
    companies = {
        _text(contact.get("id")): _text(contact.get("company"))
        for rows in groups.values() for contact in rows
    }
    identity = pd.DataFrame([
        {
            "account_key": f"shipping:{index}",
            "account": _text(row.get("Office Account")),
            "company": _text(row.get("ACT Company")) or companies.get(_text(row.get("ACT Contact ID")), "") or _text(row.get("Office Account")),
            "is_current": True,
        }
        for index, row in enumerate(master.to_dict("records"))
    ], columns=["account_key", "account", "company", "is_current"])
    return note_refresh_contact_ids(apply_new_ledger_current(identity, overlay, groups))


def utc_z(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def validate_ledger_overlay() -> tuple[pd.DataFrame, dict]:
    """Load the Shipping master and the new-ledger overlay BEFORE any cache write.

    Structural ledger problems raise here, so a broken ledger fails the refresh
    before groups/schedule/calendar caches are touched (no mixed-date caches).
    Row-level problems are quarantined into ``overlay["rejected"]`` and printed
    loudly; the refresh still completes so the dashboard is never a day behind
    because Jimmy booked a manual order.
    """
    master = load_territory_master(MASTER)
    overlay = load_new_ledger_overlay(NEW_ACCOUNTS_PATH, TRANSACTIONS_PATH, REPORT_STATE_PATH)
    return master, overlay


def report_quarantine(overlay: dict) -> int:
    rejected = list(overlay.get("rejected") or [])
    for item in rejected:
        print(
            "LEDGER ROW QUARANTINED (excluded from dashboard totals; see Data Quality tab): "
            f"{item.get('order_date')} · {item.get('account')} · {item.get('source_file')} · {item.get('reason')}",
            file=sys.stderr,
        )
    return len(rejected)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    validate_only = "--validate-only" in args
    if validate_only:
        # Dry run: no ACT calls, no cache writes. Exit 0 when the ledger would let a refresh proceed.
        master, overlay = validate_ledger_overlay()
        quarantined = report_quarantine(overlay)
        print("New-ledger overlay validation (dry run, no ACT calls, no cache writes)")
        print(f"  Shipping master rows: {len(master)} · current ACT IDs: {len(current_contact_ids_from_master(master))}")
        print(f"  Overlay as_of: {overlay.get('as_of')} · promoted accounts: {len(overlay.get('accounts') or [])} · overlay sales: ${float(overlay.get('sales') or 0):,.2f}")
        print(f"  Quarantined ledger rows: {quarantined}")
        print("  RESULT: refresh would proceed" + (" WITH QUARANTINED ROWS" if quarantined else " cleanly"))
        return 0

    # 1. Validate every local input first. Nothing below writes a cache until this passes.
    try:
        master, overlay = validate_ledger_overlay()
    except Exception as exc:
        print(f"REFRESH FAILED BEFORE ANY CACHE WRITE — new-ledger overlay is structurally invalid: {exc}", file=sys.stderr)
        raise
    quarantined = report_quarantine(overlay)

    # 2. ACT GET-only refresh, in dependency order.
    values = load_env_file(ENV)
    token, database = authorize(values, base_url=BASE_URL)
    groups = json.loads(GROUPS.read_text(encoding="utf-8"))
    counts = refresh_zone_cache(
        groups=groups,
        cache_dir=CACHE,
        token=token,
        database=database,
        base_url=BASE_URL,
        refreshed_at=datetime.now().astimezone().isoformat(timespec="seconds"),
    )
    now_utc = datetime.now(timezone.utc)
    refreshed_at = datetime.now().astimezone().isoformat(timespec="seconds")
    task_count = refresh_task_cache(
        cache_path=TASK_CACHE,
        token=token,
        database=database,
        base_url=BASE_URL,
        owner_id=OWNER_ID,
        start_utc=utc_z(datetime(now_utc.year, 1, 1, tzinfo=timezone.utc)),
        end_utc=utc_z(now_utc + timedelta(days=550)),
        refreshed_at=refreshed_at,
    )
    raw_tasks, _task_metadata = load_cached_tasks(TASK_CACHE)
    fallback_calendar, _fallback_metadata = load_weekly_territory_calendar(TERRITORY_WORKBOOK)
    synced_calendar, territory_issues = build_synced_territory_calendar(
        raw_tasks,
        overrides=load_territory_overrides(TERRITORY_OVERRIDES),
        fallback=fallback_calendar,
    )
    save_territory_calendar_cache(
        TERRITORY_CACHE,
        synced_calendar,
        territory_issues,
        refreshed_at=refreshed_at,
        metadata={"baseline_as_of": _fallback_metadata.get("as_of", "")},
    )
    groups_fresh = load_cached_group_contacts(CACHE)
    current_contact_ids = list(dict.fromkeys([
        *current_contact_ids_from_master(master),
        *supplemental_contact_ids(master, overlay, groups_fresh),
    ]))
    note_counts = refresh_note_cache(
        cache_path=NOTE_CACHE,
        contact_ids=current_contact_ids,
        token=token,
        database=database,
        base_url=BASE_URL,
        refreshed_at=datetime.now().astimezone().isoformat(timespec="seconds"),
    )
    print("ACT territory cache refreshed (read-only)")
    for zone, count in counts.items():
        print(f"  {zone}: {count}")
    print(f"  ACT activities in full-year window: {task_count}")
    print(f"  Synced territory weeks: {len(synced_calendar)} · review issues: {len(territory_issues)}")
    print(f"  Current-account notes: {sum(note_counts.values())} across {len(note_counts)} ACT contacts")
    if quarantined:
        print(f"  WARNING: {quarantined} ledger row(s) quarantined and excluded from totals — repair the ledger/report state.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

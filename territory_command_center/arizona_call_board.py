from __future__ import annotations

import re
from datetime import date
from typing import Any

import pandas as pd

from .monday_calls import _account_scope, _arizona_home_mask, _to_date
from .az_excursions import VEGAS_OPEN_NAME
from .new_ledger_overlay import CALL_ONLY_ACCOUNT_NORMS
from .private_identities import IDENTITIES
from .sales_history import normalize_account


BOARD_COLUMNS = [
    "board_number",
    "board_block",
    "status_code",
    "account",
    "city",
    "person",
    "account_key",
    "line",
]
PHOENIX_METRO_BLOCK = "PHOENIX METRO CURRENT"
HOLD_BLOCK = "HOLD — NOT ON 4-DAY PHX LOOP"
_TIER_SUBJECT_RE = re.compile(r"^\[([ABCO])\]\s*(.*)$", re.IGNORECASE)
_CALL_ONLY_NAME_TOKENS = tuple(str(token).upper() for token in IDENTITIES["call_only_name_tokens"])


def _text(value: Any) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    text = str(value).strip()
    if not text or text.lower() == "nan":
        return ""
    return text


def _empty_board() -> pd.DataFrame:
    return pd.DataFrame(columns=BOARD_COLUMNS)


def _is_call_only_name(account: str) -> bool:
    needle = normalize_account(account)
    if not needle:
        return False
    if needle in CALL_ONLY_ACCOUNT_NORMS:
        return True
    return any(token in needle for token in _CALL_ONLY_NAME_TOKENS)


def _is_prescott(account: str, city: str) -> bool:
    return "prescott" in f"{account} {city}".casefold()


def _is_lv_hold(territory: str, account: str, state: str, shipping_state: str) -> bool:
    if VEGAS_OPEN_NAME in account.casefold():
        return True
    if territory == "Las Vegas":
        return True
    if territory == "Ungrouped / Other" and ({state, shipping_state} & {"NV"}):
        return True
    return False


def _board_status(match_status: str, status_code: str) -> str:
    if match_status == "USER_CONFIRMED_SATELLITE":
        return "A"
    return status_code


def _person_from_subject(subject: str) -> str:
    text = _text(subject)
    if not text:
        return ""
    match = _TIER_SUBJECT_RE.match(text)
    if match:
        return _text(match.group(2))
    return text


def _arizona_local_schedule(schedule: pd.DataFrame) -> pd.DataFrame:
    if schedule is None or schedule.empty:
        return pd.DataFrame()
    work = schedule.copy()
    if "start_utc" in work.columns:
        operator_starts = pd.to_datetime(work["start_utc"], errors="coerce", utc=True).dt.tz_convert("America/Phoenix")
        valid_starts = operator_starts.notna()
        work.loc[valid_starts, "local_date"] = operator_starts[valid_starts].dt.strftime("%Y-%m-%d")
        work.loc[valid_starts, "local_time"] = operator_starts[valid_starts].dt.strftime("%I:%M %p")
    return work


def _monday_call_person_by_key(schedule: pd.DataFrame | None, monday: date | None) -> dict[str, str]:
    if schedule is None or schedule.empty or monday is None:
        return {}
    work = _arizona_local_schedule(schedule)
    if work.empty or "activity_type" not in work.columns:
        return {}
    call_dates = work["local_date"].map(_to_date) if "local_date" in work.columns else pd.Series(None, index=work.index)
    cleared = work["is_cleared"].astype(bool) if "is_cleared" in work.columns else False
    calls = work[
        work["activity_type"].astype(str).str.casefold().eq("call")
        & call_dates.eq(monday)
        & ~cleared
    ].copy()
    if calls.empty or "account_key" not in calls.columns:
        return {}
    if "local_time" in calls.columns:
        calls = calls.sort_values(["local_time", "account_key"], kind="stable")
    people: dict[str, str] = {}
    for row in calls.itertuples(index=False):
        key = _text(getattr(row, "account_key", ""))
        if not key or key in people:
            continue
        person = _text(getattr(row, "display_name", "")) or _text(getattr(row, "displayName", ""))
        if not person:
            person = _person_from_subject(getattr(row, "subject", ""))
        people[key] = person
    return people


def _format_line(number: int, status_code: str, account: str, city: str, person: str) -> str:
    line = f"{number}. [{status_code}] {account} — {city}"
    if person:
        return f"{line} — {person}"
    return line


def _telegram_blob(title: str, lines: list[str]) -> str:
    if lines:
        return "\n".join([title, *lines])
    return title


def _metadata(*, phoenix_count: int, hold_count: int, held_o_count: int, telegram_phoenix: str, telegram_hold: str) -> dict[str, Any]:
    telegram_full = "\n\n".join(part for part in (telegram_phoenix, telegram_hold) if part)
    return {
        "phoenix_metro_current_count": phoenix_count,
        "hold_count": hold_count,
        "held_o_count": held_o_count,
        "field_days": 4,
        "stops_per_day": 4,
        "week_slots": 16,
        "telegram_phoenix": telegram_phoenix,
        "telegram_hold": telegram_hold,
        "telegram_full": telegram_full,
    }


def build_arizona_call_board(
    accounts: pd.DataFrame,
    schedule: pd.DataFrame | None = None,
    monday: date | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Build the read-only Arizona home-week numbered dump board.

    Phoenix metro current (A/B/C + parent-order satellites as A) first, then the
    hold block (Tucson / Prescott / Las Vegas open account / other). O is counted but
    never listed. No ACT writes.
    """
    empty_telegram_phoenix = _telegram_blob(PHOENIX_METRO_BLOCK, [])
    empty_telegram_hold = _telegram_blob(HOLD_BLOCK, [])
    if accounts is None or accounts.empty:
        return _empty_board(), _metadata(
            phoenix_count=0,
            hold_count=0,
            held_o_count=0,
            telegram_phoenix=empty_telegram_phoenix,
            telegram_hold=empty_telegram_hold,
        )

    work = accounts.copy()
    if "status_code" not in work.columns:
        work["status_code"] = ""
    status = work["status_code"].fillna("").astype(str).str.strip().str.upper()
    o_mask = status.eq("O")
    if o_mask.any():
        held_o_count = int(_arizona_home_mask(work.loc[o_mask]).sum())
    else:
        held_o_count = 0

    scoped = _account_scope(work, "Arizona")
    if scoped.empty:
        return _empty_board(), _metadata(
            phoenix_count=0,
            hold_count=0,
            held_o_count=held_o_count,
            telegram_phoenix=empty_telegram_phoenix,
            telegram_hold=empty_telegram_hold,
        )

    rows: list[dict[str, Any]] = []
    call_people = _monday_call_person_by_key(schedule, monday)
    for row in scoped.itertuples(index=False):
        account = _text(getattr(row, "account", ""))
        if _is_call_only_name(account):
            continue
        match_status = _text(getattr(row, "match_status", ""))
        status_code = _board_status(match_status, _text(getattr(row, "status_code", "")).upper())
        if status_code == "O" or status_code not in {"A", "B", "C"}:
            continue
        city = _text(getattr(row, "city", "")) or _text(getattr(row, "act_city", "")) or _text(getattr(row, "shipping_city", ""))
        territory = _text(getattr(row, "territory", ""))
        state = _text(getattr(row, "state", "")).upper()
        shipping_state = _text(getattr(row, "shipping_state", "")).upper()
        account_key = _text(getattr(row, "account_key", ""))
        prescott = _is_prescott(account, city)
        lv_hold = _is_lv_hold(territory, account, state, shipping_state)
        if prescott:
            board_block = HOLD_BLOCK
            hold_rank = 1
        elif territory == "Phoenix":
            board_block = PHOENIX_METRO_BLOCK
            hold_rank = -1
        elif territory == "Tucson":
            board_block = HOLD_BLOCK
            hold_rank = 0
        elif lv_hold:
            board_block = HOLD_BLOCK
            hold_rank = 2
        else:
            board_block = HOLD_BLOCK
            hold_rank = 3
        person = (
            _text(getattr(row, "display_name", ""))
            or _text(getattr(row, "displayName", ""))
            or call_people.get(account_key, "")
        )
        rows.append(
            {
                "board_block": board_block,
                "status_code": status_code,
                "account": account,
                "city": city,
                "person": person,
                "account_key": account_key,
                "_tier_rank": {"A": 0, "B": 1, "C": 2}[status_code],
                "_hold_rank": hold_rank,
            }
        )

    if not rows:
        return _empty_board(), _metadata(
            phoenix_count=0,
            hold_count=0,
            held_o_count=held_o_count,
            telegram_phoenix=empty_telegram_phoenix,
            telegram_hold=empty_telegram_hold,
        )

    classified = pd.DataFrame(rows)
    metro = classified[classified["board_block"].eq(PHOENIX_METRO_BLOCK)].sort_values(
        ["_tier_rank", "account"], kind="stable"
    )
    hold = classified[classified["board_block"].eq(HOLD_BLOCK)].sort_values(
        ["_hold_rank", "account"], kind="stable"
    )
    ordered = pd.concat([metro, hold], ignore_index=True)
    board_rows: list[dict[str, Any]] = []
    phoenix_lines: list[str] = []
    hold_lines: list[str] = []
    for index, row in enumerate(ordered.itertuples(index=False), start=1):
        line = _format_line(index, row.status_code, row.account, row.city, row.person)
        board_rows.append(
            {
                "board_number": int(index),
                "board_block": row.board_block,
                "status_code": row.status_code,
                "account": row.account,
                "city": row.city,
                "person": row.person,
                "account_key": row.account_key,
                "line": line,
            }
        )
        if row.board_block == PHOENIX_METRO_BLOCK:
            phoenix_lines.append(line)
        else:
            hold_lines.append(line)

    board = pd.DataFrame(board_rows, columns=BOARD_COLUMNS)
    telegram_phoenix = _telegram_blob(PHOENIX_METRO_BLOCK, phoenix_lines)
    telegram_hold = _telegram_blob(HOLD_BLOCK, hold_lines)
    return board, _metadata(
        phoenix_count=int(board["board_block"].eq(PHOENIX_METRO_BLOCK).sum()),
        hold_count=int(board["board_block"].eq(HOLD_BLOCK).sum()),
        held_o_count=held_o_count,
        telegram_phoenix=telegram_phoenix,
        telegram_hold=telegram_hold,
    )

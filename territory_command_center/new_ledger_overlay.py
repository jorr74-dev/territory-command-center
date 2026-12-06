from __future__ import annotations

import csv
import hashlib
import json
import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import pandas as pd

from territory_command_center.data_model import _address_fields, _management_territory, _text
from territory_command_center.private_identities import IDENTITIES
from territory_command_center.sales_history import annual_tier, normalize_account


NEW_LEDGER_MATCH = "NEW_LEDGER_CONFIRMED"
NEW_LEDGER_SCOPE = "CONFIRMED JIMMY — OUT OF CURRENT REPORT/MASTER"
# Operator-private identities (fictional samples by default; see private_identities.py).
CALL_ONLY_ACCOUNT_NORMS = set(IDENTITIES["call_only_accounts"])


TRANSACTION_FIELDS = ("account", "subtotal", "discount", "order_date", "source_file", "core", "soga", "flav", "disc", "bulk")
CATEGORY_FIELDS = ("core", "soga", "flav", "disc", "bulk")
# The ledger carries tins in their own column (MCC reconciles core+tins+soga+flav+disc+bulk).
# Net-vs-category reconciliation must include it or every order with tins is quarantined.
RECONCILE_FIELDS = CATEGORY_FIELDS + ("tins",)
# Output fields are fixed to 2024/2025 history plus 2026 YTD/projection.
SUPPORTED_REPORTING_YEAR = 2026
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _iso_date(value: Any) -> date | None:
    if not isinstance(value, str) or not _ISO_DATE.fullmatch(value.strip()):
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def _cents(row: dict[str, Any], field: str, source: str, *, blank_is_zero: bool = False) -> int:
    """Quantize one money field to integer cents with ROUND_HALF_UP, like MCC cents()."""
    text = str(row.get(field) or "").strip()
    if not text and blank_is_zero:
        return 0
    try:
        amount = Decimal(text)
    except InvalidOperation:
        amount = None
    if amount is None or not amount.is_finite():
        raise ValueError(f"New-ledger transaction {source} has invalid {field} amount: {text!r}")
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _report_as_of(report_state_path: Path | None) -> date:
    if report_state_path is None or not report_state_path.exists():
        raise ValueError("New-ledger overlay requires a report state with as_of_date")
    try:
        state = json.loads(report_state_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"New-ledger overlay report state is not valid JSON; as_of_date unavailable: {report_state_path}") from exc
    value = state.get("as_of_date") if isinstance(state, dict) else None
    as_of = _iso_date(value)
    if as_of is None:
        raise ValueError(f"New-ledger overlay report state has invalid as_of_date: {value!r}")
    return as_of


# Exact accepted manual-net contracts: individually reviewed operator sources bound to a frozen
# report-state record. This is not general manual-source admission. The reviewed records are
# operator-private (private_identities.py); the shipped defaults are fictional samples.
# Explicit reviewed contracts only. State/filename alone cannot admit a new manual sale.
_MANUAL_CONTRACTS = {
    str(contract["source_filename"]): (str(contract["account"]), dict(contract["record"]))
    for contract in IDENTITIES["manual_net_contracts"]
}


# Committed manual-fallback records (sales-order-reporting manual-order-fallback
# writer) carry this identity. The overlay admits a net-only ledger row only when
# the report state holds exactly one such record for the same source file, the
# archived operator source still hashes to the committed sha256, and the row's
# category cents equal the committed net. Nothing here is a filename-only rule.
_MANUAL_IDENTITY_TYPE = "manual_operator_source"
_SAFE_SOURCE_NAME = re.compile(r"[^\\/:*?\"<>|\x00-\x1f]{1,180}")


def _state_records(report_state_path: Path | None, source: str) -> list[dict[str, Any]]:
    if report_state_path is None:
        raise ValueError(f"Manual-net source/state unavailable: {source}")
    state = json.loads(report_state_path.read_text(encoding="utf-8"))
    records = state.get("processed_orders") if isinstance(state, dict) else None
    if not isinstance(records, list):
        raise ValueError(f"Manual-net source/state unavailable: {source}")
    return [r for r in records if isinstance(r, dict) and r.get("source_filename") == source]


def _archive_sha256(transactions_path: Path, order_date: str, source: str) -> str:
    # The source name is a literal CSV value; refuse path separators / traversal before building the archive path.
    if not _SAFE_SOURCE_NAME.fullmatch(source) or source in {".", ".."}:
        raise ValueError(f"Manual-net source filename is not a safe archive name: {source}")
    archive = transactions_path.parent / "orders" / order_date / source
    return hashlib.sha256(archive.read_bytes()).hexdigest()


def _accepted_manual_net(row: dict[str, Any], transactions_path: Path, report_state_path: Path | None) -> int:
    """Admit a committed, source-byte-bound operator net for a net-only ledger row.

    Subtotal, discount and tax remain unknown, never zero. Two evidence paths:

    1. The frozen literal contracts above (individually reviewed sources) — exact
       record equality, unchanged behaviour.
    2. The general committed manual-fallback contract: a singleton
       ``processed_orders`` record with ``identity_type == manual_operator_source``
       for this exact ``source_filename``, same report/order date, same account
       when the record names one, archived source bytes matching the committed
       ``source_sha256``, and the row's category cents summing to the committed
       ``net`` (and matching the record's per-category split when it has one).

    A manual filename, blank components or categories alone never admit money.
    """
    source = str(row.get("source_file") or "")
    def refuse(why: str = "") -> None:
        suffix = f" ({why})" if why else ""
        raise ValueError(f"Unsupported or inconsistent manual-net evidence: {source}{suffix}")

    if any(str(row.get(k) or "").strip() for k in ("subtotal", "discount", "tax_shipping")):
        refuse("net-only rows must leave subtotal/discount/tax_shipping blank")
    order_date = row.get("order_date")
    as_of = _report_as_of(report_state_path)
    try:
        matches = _state_records(report_state_path, source)
        archive_sha = _archive_sha256(transactions_path, str(order_date), source)
    except (OSError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Manual-net source/state unavailable: {source}") from exc

    contract = _MANUAL_CONTRACTS.get(source)
    if contract is not None:
        account, record = contract
        if (row.get("account") != account
                or order_date != record["report_date"]
                or row.get("core") != record["net"]
                or any(row.get(k) != "0.00" for k in CATEGORY_FIELDS if k != "core")):
            refuse("row differs from the frozen reviewed contract")
        if matches != [record]:
            refuse("report state record differs from the frozen reviewed contract")
    else:
        if len(matches) != 1:
            refuse(f"expected exactly one committed processed_orders record, found {len(matches)}")
        record = matches[0]
        if record.get("identity_type") != _MANUAL_IDENTITY_TYPE:
            refuse(f"processed_orders identity_type is {record.get('identity_type')!r}, not {_MANUAL_IDENTITY_TYPE!r}")
        if record.get("booking_scope") != "daily":
            refuse("committed record is not a daily booking")
        if record.get("report_date") != order_date:
            refuse(f"committed report_date {record.get('report_date')!r} differs from row order_date {order_date!r}")
        named = str(record.get("canonical_account") or record.get("account") or "").strip()
        if named and normalize_account(named) != normalize_account(row.get("account")):
            refuse(f"committed account {named!r} differs from row account {row.get('account')!r}")
        if not isinstance(record.get("source_sha256"), str) or not isinstance(record.get("net"), str):
            refuse("committed record lacks source_sha256/net strings")
        split = record.get("categories")
        if isinstance(split, dict):
            for field in CATEGORY_FIELDS:
                if _cents(row, field, source, blank_is_zero=True) != _cents(split, field, source, blank_is_zero=True):
                    refuse(f"row {field} differs from the committed category split")
        row_categories = sum(_cents(row, field, source, blank_is_zero=True) for field in RECONCILE_FIELDS)
        if row_categories != _cents(record, "net", source):
            refuse("row category cents do not equal the committed net")

    if as_of < date.fromisoformat(record["report_date"]) or as_of.year != SUPPORTED_REPORTING_YEAR:
        refuse("report as_of precedes the committed report_date or is outside the supported year")
    if archive_sha != record["source_sha256"]:
        refuse("archived operator source bytes do not match the committed source_sha256")
    return _cents(record, "net", source)


def _elapsed_days(as_of: date) -> int:
    return (as_of - date(as_of.year, 1, 1)).days + 1


def _mapped(latitude: Any, longitude: Any) -> bool:
    return pd.notna(latitude) and pd.notna(longitude)


def _history_by_norm(sales_history: pd.DataFrame | None) -> dict[str, dict[str, Any]]:
    if sales_history is None or sales_history.empty:
        return {}
    found: dict[str, dict[str, Any]] = {}
    for row in sales_history.to_dict("records"):
        key = normalize_account(row.get("account_norm") or row.get("account"))
        if key:
            found[key] = row
    return found


def _numeric_or_none(value: Any) -> float | None:
    try:
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _usable_prior_years(history_row: dict[str, Any] | None) -> tuple[float | None, float | None]:
    """Return 2024/2025 sales only when prior-year history is usable.

    Unknown-but-positive 2025 is not treated as a real 2025 total.
    """
    if not history_row:
        return None, None
    note = str(history_row.get("history_2024_2025") or "").strip().upper()
    if note.startswith("UNKNOWN"):
        return None, None
    sales_2024 = _numeric_or_none(history_row.get("sales_2024"))
    sales_2025 = _numeric_or_none(history_row.get("sales_2025"))
    if sales_2024 is None and sales_2025 is None:
        return None, None
    return (
        0.0 if sales_2024 is None else sales_2024,
        0.0 if sales_2025 is None else sales_2025,
    )


def _trend_from_history(ytd: float, pace: float, history_row: dict[str, Any] | None) -> str:
    sales_2024, sales_2025 = _usable_prior_years(history_row)
    if sales_2024 is None and sales_2025 is None:
        return "2026 ACTIVE — PRIOR YEARS UNKNOWN"
    if sales_2025 == 0:
        return "REACTIVATED VS 2025"
    if ytd > sales_2025:
        return "ALREADY ABOVE FULL-YEAR 2025"
    projected_change = (pace / sales_2025 - 1) * 100
    if projected_change >= 20:
        return "PROJECTED STRONG GROWTH"
    if projected_change >= -10:
        return "PROJECTED ON PACE"
    if projected_change >= -30:
        return "PROJECTED BEHIND"
    return "PROJECTED SEVERE DECLINE"


def load_new_ledger_overlay(
    new_accounts_path: Path,
    transactions_path: Path,
    report_state_path: Path | None = None,
    sales_history: pd.DataFrame | None = None,
    *,
    strict: bool = False,
) -> dict[str, Any]:
    """Load operator-whitelisted new accounts and their verified ledger YTD.

    These rows are absent from the Shipping master / canonical analysis cutoff.
    Do not write them into CURRENT_ANALYSIS — MCC already overlays the same
    files, and mutating the analysis would double-count later orders.

    Returns ``{"as_of", "accounts", "sales", "rejected"}``. ``rejected`` lists
    quarantined transaction rows (source_file, account, order_date, in_whitelist,
    reason) that failed validation and were excluded from every total; callers
    must surface them (Data Quality / refresh log). Structural problems (missing
    columns, bad whitelist, unreadable report state) still raise.
    """
    if not new_accounts_path.exists() or not transactions_path.exists():
        return {"as_of": None, "accounts": [], "sales": 0.0, "rejected": []}

    whitelist: dict[str, dict[str, str]] = {}
    with new_accounts_path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            name = str(row.get("account") or "").strip()
            key = normalize_account(name)
            if not key:
                raise ValueError("New-ledger overlay account name is empty")
            if key in whitelist:
                raise ValueError(f"Duplicate new-ledger overlay account: {name}")
            opening = float(row.get("opening_balance") or 0)
            # Nov 5 2026 (Jimmy): nonzero opening = national 2026 YTD through Sep 22 net of
            # ledger orders; it seeds YTD. Negative remains structurally invalid.
            if opening < 0:
                raise ValueError(f"New-ledger overlay opening balance must not be negative: {name}")
            whitelist[key] = row

    # Integer cents; every ledger row is validated like MCC (identity, date, category reconciliation).
    # Rows that fail validation are quarantined (returned under "rejected" and excluded from
    # sales) instead of aborting the whole overlay, so one bad manual row cannot take the
    # dashboard or the daily refresh down. ``strict=True`` restores raise-on-first-error.
    sales_cents: dict[str, int] = {
        key: int(round(float(row.get("opening_balance") or 0) * 100)) for key, row in whitelist.items()
    }
    matched_dates: list[tuple[str, date]] = []
    seen_sources: set[str] = set()
    rejected: list[dict[str, Any]] = []
    as_of: date | None = _report_as_of(report_state_path) if (report_state_path and report_state_path.exists()) else None

    def quarantine(row: dict[str, Any], reason: str) -> None:
        if strict:
            raise ValueError(reason)
        rejected.append({
            "source_file": str(row.get("source_file") or "").strip(),
            "account": str(row.get("account") or "").strip(),
            "order_date": str(row.get("order_date") or "").strip(),
            "in_whitelist": normalize_account(row.get("account")) in whitelist,
            "reason": reason,
        })

    with transactions_path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = [field for field in TRANSACTION_FIELDS if field not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"New-ledger transactions missing required column(s): {', '.join(missing)}")
        for row in reader:
            account = str(row.get("account") or "").strip()
            source = str(row.get("source_file") or "").strip()
            try:
                if not source:
                    raise ValueError(f"New-ledger transaction for {account} is missing source_file provenance")
                if source in seen_sources:
                    raise ValueError(f"Duplicate new-ledger transaction source_file: {source}")
                seen_sources.add(source)
                order_date = _iso_date(row.get("order_date"))
                if order_date is None:
                    raise ValueError(f"New-ledger transaction {source} has invalid order_date: {row.get('order_date')!r}")
                # Legacy complete-amount manual rows use the ordinary cents/reconciliation
                # contract. Only reviewed net-only sources (or missing components) need
                # exact source/state evidence; a Manual filename is not a data shape.
                if source in _MANUAL_CONTRACTS or any(not str(row.get(k) or "").strip() for k in ("subtotal", "discount")):
                    net = _accepted_manual_net(row, transactions_path, report_state_path)
                else:
                    net = _cents(row, "subtotal", source) - _cents(row, "discount", source)
                categories = sum(_cents(row, field, source, blank_is_zero=True) for field in RECONCILE_FIELDS)
                if net != categories:
                    raise ValueError(
                        f"New-ledger transaction {source} categories do not reconcile: "
                        f"net {net} cents vs categories {categories} cents"
                    )
                if as_of is not None:
                    if order_date > as_of:
                        raise ValueError(f"New-ledger transaction {source} order_date {order_date} is after as_of {as_of}")
                    if order_date.year != as_of.year:
                        raise ValueError(f"New-ledger transaction {source} order_date {order_date} is outside as_of year {as_of.year}")
            except ValueError as exc:
                quarantine(row, str(exc))
                continue
            key = normalize_account(account)
            if key in sales_cents:
                sales_cents[key] += net
                matched_dates.append((source, order_date))

    if matched_dates:
        if as_of is None:
            as_of = _report_as_of(report_state_path)
        if as_of.year != SUPPORTED_REPORTING_YEAR:
            raise ValueError(
                f"New-ledger overlay supports only reporting year {SUPPORTED_REPORTING_YEAR} "
                f"(fixed 2024/2025/2026 schema); report as_of {as_of} is year {as_of.year}"
            )
    elif as_of is None:
        as_of = date.today()

    elapsed = _elapsed_days(as_of)
    history_rows = _history_by_norm(sales_history)
    accounts: list[dict[str, Any]] = []
    for key, source in whitelist.items():
        if sales_cents[key] <= 0:
            continue
        ytd = sales_cents[key] / 100
        pace = ytd * 365 / elapsed
        ytd_tier = annual_tier(ytd)
        pace_tier = annual_tier(pace)
        name = str(source["account"]).strip()
        history_row = history_rows.get(key)
        sales_2024, sales_2025 = _usable_prior_years(history_row)
        if sales_2024 is None and sales_2025 is None:
            prior_2024 = 0.0
            prior_2025 = 0.0
            tier_2024 = "UNKNOWN"
            tier_2025 = "UNKNOWN"
            history_note = "UNKNOWN — NEW LEDGER ACCOUNT"
        else:
            prior_2024 = 0.0 if sales_2024 is None else sales_2024
            prior_2025 = 0.0 if sales_2025 is None else sales_2025
            tier_2024 = annual_tier(prior_2024)
            tier_2025 = annual_tier(prior_2025)
            history_note = str((history_row or {}).get("history_2024_2025") or "REPORTED")
        accounts.append({
            "account": name,
            "account_norm": key,
            "address": str(source.get("address") or "").strip(),
            "city": str(source.get("city") or "").strip(),
            "state": str(source.get("state") or "").strip().upper(),
            "zip": str(source.get("zip") or "").strip(),
            "sales_2024": prior_2024,
            "tier_2024": tier_2024,
            "sales_2025": prior_2025,
            "tier_2025": tier_2025,
            "sales_2026_ytd": ytd,
            "projected_sales_2026": round(pace, 2),
            "tier_2026_ytd": ytd_tier,
            "projected_tier_2026": pace_tier,
            "trend": _trend_from_history(ytd, pace, history_row),
            "history_2024_2025": history_note,
        })
    return {
        "as_of": as_of.isoformat(),
        "accounts": accounts,
        "sales": sum(sales_cents[row["account_norm"]] for row in accounts) / 100,
        "rejected": rejected,
    }


def _contacts_by_norm(group_contacts: dict[str, list[dict[str, Any]]] | None) -> dict[str, tuple[dict[str, Any], tuple[str, ...]]]:
    found: dict[str, tuple[dict[str, Any], set[str]]] = {}
    for zone, rows in (group_contacts or {}).items():
        for contact in rows:
            if not isinstance(contact, dict):
                continue
            name = normalize_account(contact.get("company") or contact.get("fullName"))
            if not name:
                continue
            if name not in found:
                found[name] = (contact, set())
            found[name][1].add(zone)
    return {name: (contact, tuple(sorted(zones))) for name, (contact, zones) in found.items()}


def apply_new_ledger_current(
    accounts: pd.DataFrame,
    overlay: dict[str, Any],
    group_contacts: dict[str, list[dict[str, Any]]] | None = None,
) -> pd.DataFrame:
    """Promote whitelist accounts with YTD sales to current C/B/A and drop matching O rows."""
    rows = list(overlay.get("accounts") or [])
    if not rows:
        return accounts

    overlay_names = {row["account_norm"] for row in rows}
    current_names = set()
    if not accounts.empty:
        current = accounts[accounts["is_current"].astype(bool)]
        current_names = {normalize_account(value) for value in current["account"]}
        if "company" in current.columns:
            current_names.update(normalize_account(value) for value in current["company"])

    if not accounts.empty:
        def _is_overlay_opportunity(row: pd.Series) -> bool:
            if bool(row.get("is_current")):
                return False
            names = {normalize_account(row.get("account")), normalize_account(row.get("company"))}
            return bool(names & overlay_names)

        keep = ~accounts.apply(_is_overlay_opportunity, axis=1)
        accounts = accounts.loc[keep].copy()

    contacts = _contacts_by_norm(group_contacts)
    additions: list[dict[str, Any]] = []
    for item in rows:
        if item["account_norm"] in current_names:
            continue
        contact, route_zones = contacts.get(item["account_norm"], ({}, tuple()))
        fields = _address_fields(contact) if contact else {
            "address": "", "city": "", "state": "", "zip": "", "latitude": None, "longitude": None,
        }
        address = fields["address"] or item["address"]
        city = fields["city"] or item["city"]
        state = (fields["state"] or item["state"]).upper()
        zip_code = fields["zip"] or item["zip"]
        call_only = item["account_norm"] in CALL_ONLY_ACCOUNT_NORMS
        history_note = str(item.get("history_2024_2025") or "UNKNOWN — NEW LEDGER ACCOUNT")
        unknown_prior = history_note.upper().startswith("UNKNOWN")
        tier_2024 = "UNKNOWN" if unknown_prior else (item.get("tier_2024") or "UNKNOWN")
        tier_2025 = "UNKNOWN" if unknown_prior else (item.get("tier_2025") or "UNKNOWN")
        route_eligible = (not call_only) and _mapped(fields["latitude"], fields["longitude"])
        if call_only:
            account_role = "Call-only — phone coverage, not a field stop"
            recommended_action = "CALL ONLY — PHONE COVERAGE"
            status_reason = "Call-only NC/SC account; YTD sales current, not a field stop."
        elif route_eligible:
            account_role = "Confirmed field account — outside current Shipping master"
            recommended_action = "C ROTATION — FIELD STOP, NOT EVERY TRIP"
            status_reason = "Operator-confirmed field stop; C rotation unless historically A/B protected."
        else:
            account_role = "Confirmed Jimmy account — outside current Shipping master"
            recommended_action = "VALIDATE NEW / REACTIVATED ACCOUNT"
            status_reason = "New ledger account with verified 2026 orders; not on current Shipping master."
        additions.append({
            "account_key": f"supplemental:{item['account_norm']}",
            "account": item["account"],
            "company": _text(contact.get("company")) or item["account"],
            "territory": _management_territory(route_zones),
            "route_zones": route_zones,
            "is_flex": len(route_zones) > 1,
            "status_code": item["projected_tier_2026"],
            "lifecycle": "Current — confirmed supplemental",
            "act_status": _text(contact.get("idStatus")),
            "is_current": True,
            "current_sales": item["sales_2026_ytd"],
            "route_eligible": route_eligible,
            "account_role": account_role,
            "match_status": NEW_LEDGER_MATCH,
            "shipping_address": item["address"],
            "shipping_city": item["city"],
            "shipping_state": item["state"],
            "shipping_zip": item["zip"],
            "act_address": fields["address"],
            "act_city": fields["city"],
            "act_state": fields["state"],
            "act_zip": fields["zip"],
            "address": address,
            "city": city,
            "state": state,
            "zip": zip_code,
            "latitude": fields["latitude"],
            "longitude": fields["longitude"],
            "is_supplemental": True,
            "sales_2024": float(item.get("sales_2024") or 0.0),
            "tier_2024": tier_2024,
            "sales_2025": float(item.get("sales_2025") or 0.0),
            "tier_2025": tier_2025,
            "sales_2026_ytd": item["sales_2026_ytd"],
            "tier_2026_ytd": item["tier_2026_ytd"],
            "projected_sales_2026": item["projected_sales_2026"],
            "projected_tier_2026": item["projected_tier_2026"],
            "pct_of_2025_attained": None,
            "projected_vs_2025_pct": None,
            "trend": item["trend"],
            "recommended_action": recommended_action,
            "historical_protection": (not unknown_prior) and (tier_2024 in {"A", "B"} or tier_2025 in {"A", "B"}),
            "tier_path": f"{tier_2024} → {tier_2025} → {item['tier_2026_ytd']} → {item['projected_tier_2026']}",
            "scope_class": NEW_LEDGER_SCOPE,
            "account_status": "",
            "status_reason": status_reason,
            "history_2024_2025": history_note,
            "source_type": "NEW ACCOUNTS LEDGER",
            "evidence_source": "sales_tracker/master_data/new_accounts.csv + transactions.csv",
            "analysis_in_scope": False,
            "act_contact_id": _text(contact.get("id")),
        })
        current_names.add(item["account_norm"])

    if not additions:
        return accounts
    extra = pd.DataFrame(additions)
    if accounts.empty:
        return extra
    for column in extra.columns:
        if column not in accounts.columns:
            accounts[column] = "" if extra[column].dtype == object else None
    for column in accounts.columns:
        if column not in extra.columns:
            extra[column] = "" if accounts[column].dtype == object else None
    return pd.concat([accounts, extra], ignore_index=True)

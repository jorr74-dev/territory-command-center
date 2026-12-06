from __future__ import annotations

import csv
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from territory_command_center.freshness import assess_cache_freshness
from territory_command_center.new_ledger_overlay import load_new_ledger_overlay
from territory_command_center.quality import LEDGER_QUARANTINE_CODE, build_data_quality_issues

FIELDS = ["order_date", "account", "subtotal", "discount", "tax_shipping", "core", "soga", "flav", "disc", "bulk", "source_file", "notes"]


def _row(**values: str) -> dict[str, str]:
    base = {field: "" for field in FIELDS}
    base.update({"soga": "0.00", "flav": "0.00", "disc": "0.00", "bulk": "0.00", "tax_shipping": "0.00"})
    base.update(values)
    return base


def _write_sources(root: Path, rows: list[dict[str, str]], processed: list[dict]) -> tuple[Path, Path, Path]:
    new_accounts = root / "new_accounts.csv"
    transactions = root / "transactions.csv"
    report_state = root / "current_report_state.json"
    new_accounts.write_text(
        "account,opening_balance,address,city,state,zip,notes\n"
        "SANDSTONE CIGAR LOUNGE,0.00,1 Main St,Phoenix,AZ,85001,new\n"
        "VISTA VERDE SMOKE SHOP,0.00,1200 sample valley rd,escondido,CA,92025,new\n",
        encoding="utf-8",
    )
    with transactions.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    report_state.write_text(json.dumps({"as_of_date": "2026-10-23", "processed_orders": processed}), encoding="utf-8")
    return new_accounts, transactions, report_state


def _manual_source(root: Path, order_date: str, name: str, text: str) -> str:
    archive = root / "orders" / order_date / name
    archive.parent.mkdir(parents=True, exist_ok=True)
    archive.write_text(text, encoding="utf-8")
    return hashlib.sha256(archive.read_bytes()).hexdigest()


GOOD = _row(order_date="2026-10-21", account="VISTA VERDE SMOKE SHOP", subtotal="697.80", discount="105.00", core="592.80", source_file="a.pdf")


def _manual_record(sha: str, **overrides) -> dict:
    record = {
        "identity_type": "manual_operator_source",
        "issuer": "operator: explicit confirmation (manual source, no business order id)",
        "canonical_account": "SANDSTONE CIGAR LOUNGE",
        "source_filename": "Manual 2026-10-20 SANDSTONE CIGAR LOUNGE.txt",
        "source_sha256": sha,
        "report_date": "2026-10-20",
        "operation_id": "oct20-two-manual-final-test",
        "net": "1300.00",
        "categories": {"bulk": "0.00", "core": "850.00", "disc": "0.00", "flav": "450.00", "soga": "0.00"},
        "booking_scope": "daily",
    }
    record.update(overrides)
    return record


MANUAL_ROW = _row(
    order_date="2026-10-20", account="SANDSTONE CIGAR LOUNGE", subtotal="", discount="", tax_shipping="",
    core="850.00", flav="450.00", source_file="Manual 2026-10-20 SANDSTONE CIGAR LOUNGE.txt",
)


def test_committed_manual_fallback_row_is_admitted_by_evidence_not_filename(tmp_path):
    sha = _manual_source(tmp_path, "2026-10-20", "Manual 2026-10-20 SANDSTONE CIGAR LOUNGE.txt", "Operator manual order Sandstone $1300\n")
    new_accounts, transactions, report_state = _write_sources(tmp_path, [GOOD, MANUAL_ROW], [_manual_record(sha)])
    overlay = load_new_ledger_overlay(new_accounts, transactions, report_state)
    assert overlay["rejected"] == []
    assert overlay["sales"] == 592.80 + 1300.00
    assert {row["account"] for row in overlay["accounts"]} == {"VISTA VERDE SMOKE SHOP", "SANDSTONE CIGAR LOUNGE"}


@pytest.mark.parametrize(
    "mutate, needle",
    [
        (lambda rec, root: None, "expected exactly one committed processed_orders record"),  # record absent
        (lambda rec, root: rec.update(identity_type="source_ingestion"), "identity_type"),
        (lambda rec, root: rec.update(net="1299.60"), "do not equal the committed net"),
        (lambda rec, root: rec.update(report_date="2026-10-19"), "differs from row order_date"),
        (lambda rec, root: rec.update(canonical_account="OTHER STORE"), "differs from row account"),
        (lambda rec, root: (root / "orders" / "2026-10-20" / "Manual 2026-10-20 SANDSTONE CIGAR LOUNGE.txt").write_text("tampered", encoding="utf-8"), "source_sha256"),
    ],
)
def test_manual_fallback_row_without_matching_evidence_is_quarantined_not_fatal(tmp_path, mutate, needle):
    sha = _manual_source(tmp_path, "2026-10-20", "Manual 2026-10-20 SANDSTONE CIGAR LOUNGE.txt", "Operator manual order Sandstone $1300\n")
    record = _manual_record(sha)
    result = mutate(record, tmp_path)
    processed = [] if needle.startswith("expected exactly one") else [record]
    new_accounts, transactions, report_state = _write_sources(tmp_path, [GOOD, MANUAL_ROW], processed)
    overlay = load_new_ledger_overlay(new_accounts, transactions, report_state)
    # The good row still counts; the bad manual row is excluded and explained.
    assert overlay["sales"] == 592.80
    assert [row["account"] for row in overlay["accounts"]] == ["VISTA VERDE SMOKE SHOP"]
    assert len(overlay["rejected"]) == 1
    rejected = overlay["rejected"][0]
    assert rejected["source_file"] == "Manual 2026-10-20 SANDSTONE CIGAR LOUNGE.txt"
    assert rejected["account"] == "SANDSTONE CIGAR LOUNGE"
    assert rejected["in_whitelist"] is True
    assert needle in rejected["reason"]
    with pytest.raises(ValueError):
        load_new_ledger_overlay(new_accounts, transactions, report_state, strict=True)


def test_blank_subtotal_row_without_any_evidence_is_quarantined(tmp_path):
    # The exact Oct 16 failure: a manual row with blank subtotal and no archived source / record.
    row = _row(order_date="2026-10-15", account="VISTA VERDE SMOKE SHOP", core="2450.00", source_file="Manual 2026-10-15 HIGH-MESA CELLARS.txt")
    new_accounts, transactions, report_state = _write_sources(tmp_path, [GOOD, row], [])
    overlay = load_new_ledger_overlay(new_accounts, transactions, report_state)
    assert overlay["sales"] == 592.80
    assert len(overlay["rejected"]) == 1
    assert "Manual-net source/state unavailable" in overlay["rejected"][0]["reason"] or "Unsupported" in overlay["rejected"][0]["reason"]


def test_category_mismatch_and_bad_date_rows_are_quarantined_with_reasons(tmp_path):
    bad_categories = _row(order_date="2026-10-21", account="VISTA VERDE SMOKE SHOP", subtotal="100.00", discount="0.00", core="90.00", source_file="c.pdf")
    future = _row(order_date="2026-12-01", account="VISTA VERDE SMOKE SHOP", subtotal="50.00", discount="0.00", core="50.00", source_file="d.pdf")
    new_accounts, transactions, report_state = _write_sources(tmp_path, [GOOD, bad_categories, future], [])
    overlay = load_new_ledger_overlay(new_accounts, transactions, report_state)
    assert overlay["sales"] == 592.80
    reasons = {item["source_file"]: item["reason"] for item in overlay["rejected"]}
    assert "do not reconcile" in reasons["c.pdf"]
    assert "after as_of" in reasons["d.pdf"]


def test_structural_problems_still_fail_closed(tmp_path):
    new_accounts, transactions, report_state = _write_sources(tmp_path, [GOOD], [])
    transactions.write_text("order_date,account\n2026-10-21,X\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing required column"):
        load_new_ledger_overlay(new_accounts, transactions, report_state)


def test_quarantined_rows_become_high_severity_data_quality_issues():
    import pandas as pd

    rejected = [{"source_file": "Manual X.txt", "account": "SANDSTONE CIGAR LOUNGE", "order_date": "2026-10-20", "in_whitelist": True, "reason": "why"}]
    issues = build_data_quality_issues(pd.DataFrame(columns=["account_key", "account", "territory", "is_current", "latitude", "longitude"]), rejected)
    assert len(issues) == 1
    issue = issues.iloc[0]
    assert issue["issue_code"] == LEDGER_QUARANTINE_CODE
    assert issue["severity"] == "High"
    assert "EXCLUDED FROM TOTALS" in issue["detail"] and "why" in issue["detail"]


def test_cache_freshness_flags_skew_and_age():
    now = datetime(2026, 10, 25, 12, 0, tzinfo=timezone(timedelta(hours=-7)))
    fresh = (now - timedelta(hours=6)).isoformat(timespec="seconds")
    consistent = assess_cache_freshness({"groups": fresh, "schedule": fresh, "notes": fresh, "territory": fresh}, now=now)
    assert consistent["ok"] and consistent["problems"] == []

    yesterday = (now - timedelta(hours=30, minutes=5)).isoformat(timespec="seconds")
    partial = assess_cache_freshness({"groups": fresh, "schedule": fresh, "notes": yesterday, "territory": fresh}, now=now)
    assert not partial["ok"]
    assert any("disagree" in problem for problem in partial["problems"])
    assert any("notes is 30 h old" in problem for problem in partial["problems"])

    unknown = assess_cache_freshness({"groups": fresh, "notes": "Unknown"}, now=now)
    assert not unknown["ok"] and any("no usable refreshed_at" in problem for problem in unknown["problems"])

    stale_all = (now - timedelta(hours=40)).isoformat(timespec="seconds")
    old = assess_cache_freshness({"groups": stale_all, "notes": stale_all}, now=now)
    assert not old["ok"] and all("40 h old" in problem for problem in old["problems"])

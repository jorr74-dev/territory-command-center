from __future__ import annotations

import json

from openpyxl import Workbook

from territory_command_center.sources import (
    load_cached_group_contacts,
    load_master_and_ledger,
    load_territory_master,
    resolve_zone_group_ids,
)


def test_resolve_zone_group_ids_includes_descendants_without_crossing_roots():
    groups = [
        {"id": "phx", "name": "Phoenix", "parentID": ""},
        {"id": "phx-child", "name": "AZ Humidors", "parentID": "phx"},
        {"id": "ca", "name": "California", "parentID": ""},
        {"id": "la", "name": "L.A.", "parentID": "ca"},
        {"id": "sd", "name": "San Diego", "parentID": "ca"},
    ]

    actual = resolve_zone_group_ids(groups)

    assert actual["Phoenix"] == ("phx", "phx-child")
    assert actual["L.A."] == ("la",)
    assert actual["San Diego"] == ("sd",)
    assert "ca" not in actual["L.A."]


def test_resolve_zone_group_ids_uses_las_vegas_root_not_west_coast_child():
    groups = [
        {"id": "phx", "name": "Phoenix", "parentID": ""},
        {"id": "west-coast", "name": "West Coast Customers", "parentID": ""},
        {"id": "lv-root", "name": "LAS VEGAS", "parentID": ""},
        {"id": "lv-child", "name": "las vegas", "parentID": "west-coast"},
    ]

    actual = resolve_zone_group_ids(groups)

    assert actual["Las Vegas"] == ("lv-root",)
    assert "lv-child" not in actual["Las Vegas"]
    assert "west-coast" not in actual["Las Vegas"]


def test_source_loaders_read_declared_sheets_and_merge_cached_subgroups(tmp_path):
    master_path = tmp_path / "master.xlsx"
    ledger_path = tmp_path / "ledger.xlsx"
    cache = tmp_path / "groups"
    cache.mkdir()

    wb = Workbook()
    ws = wb.active
    ws.title = "Master Accounts"
    ws.append(["Office Account", "ACT Contact ID", "YTD Sales"])
    ws.append(["Current", "current", 100.0])
    wb.save(master_path)

    wb = Workbook()
    ws = wb.active
    ws.title = "Accounts"
    ws.append(["Account", "Running Total", "Current Tier"])
    ws.append(["Current", 125.0, "B"])
    wb.save(ledger_path)

    (cache / "Phoenix.json").write_text(
        json.dumps(
            {
                "zone": "Phoenix",
                "source_group_ids": ["phx", "phx-child"],
                "contacts": [
                    {"id": "current", "company": "Current"},
                    {"id": "opportunity", "company": "Opportunity"},
                    {"id": "current", "company": "Current duplicate"},
                ],
            }
        ),
        encoding="utf-8",
    )

    master, ledger = load_master_and_ledger(master_path, ledger_path)
    master_only = load_territory_master(master_path)
    contacts = load_cached_group_contacts(cache)

    assert master.to_dict("records") == [{"Office Account": "Current", "ACT Contact ID": "current", "YTD Sales": 100}]
    assert master_only.to_dict("records") == master.to_dict("records")
    assert ledger.to_dict("records") == [{"Account": "Current", "Running Total": 125, "Current Tier": "B"}]
    assert [row["id"] for row in contacts["Phoenix"]] == ["current", "opportunity"]

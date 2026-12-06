from __future__ import annotations

import json

from territory_command_center.operator_config import load_private_anchor


def test_private_anchor_loads_operator_local_label_and_coordinates(tmp_path):
    path = tmp_path / "anchor.json"
    path.write_text(json.dumps({"label": "Private field base", "latitude": 33.0, "longitude": -117.0}), encoding="utf-8")

    anchor = load_private_anchor(path)

    assert anchor == ((33.0, -117.0), "Private field base")


def test_private_anchor_rejects_missing_or_non_finite_values(tmp_path):
    missing = tmp_path / "missing.json"
    assert load_private_anchor(missing) is None

    invalid = tmp_path / "invalid.json"
    invalid.write_text(json.dumps({"label": "Base", "latitude": "Infinity", "longitude": -117.6}), encoding="utf-8")
    try:
        load_private_anchor(invalid)
    except ValueError as exc:
        assert "finite" in str(exc).lower()
    else:
        raise AssertionError("Expected invalid private anchor coordinates to fail")

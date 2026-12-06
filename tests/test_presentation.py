from __future__ import annotations

import pandas as pd

from territory_command_center.presentation import escape_map_text, safe_csv_bytes


def test_map_text_escapes_external_html():
    assert escape_map_text('<img src=x onerror="alert(1)"> & Cigars') == "&lt;img src=x onerror=&quot;alert(1)&quot;&gt; &amp; Cigars"


def test_csv_export_neutralizes_spreadsheet_formulas():
    frame = pd.DataFrame(
        {
            "name": ["=HYPERLINK(\"https://evil.test\")", "+cmd", "-1+2", "@SUM(A1:A2)", "Normal"],
            "count": [1, 2, 3, 4, 5],
        }
    )

    payload = safe_csv_bytes(frame).decode("utf-8-sig")

    assert "'=HYPERLINK" in payload
    assert "'+cmd" in payload
    assert "'-1+2" in payload
    assert "'@SUM" in payload
    assert "Normal" in payload

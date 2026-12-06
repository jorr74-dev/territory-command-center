from __future__ import annotations

from datetime import datetime
from pathlib import Path

from territory_command_center.competitor_refresh import refresh_competitor_evidence


ROOT = Path(__file__).resolve().parent
CACHE = ROOT / "data" / "competitor_evidence.json"


def main() -> int:
    evidence, metadata = refresh_competitor_evidence(
        CACHE,
        observed_at=datetime.now().astimezone().isoformat(timespec="seconds"),
    )
    counts = " · ".join(f"{brand} {count}" for brand, count in metadata["source_counts"].items())
    print(f"{metadata.get('scope', 'AZ + CA + CO')} competitor evidence refreshed: {len(evidence)} rows · {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

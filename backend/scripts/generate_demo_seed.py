"""Regenerate the demo seed snapshot from REAL Open-Meteo data.

Run from a non-throttled IP (e.g. the laptop, not Render):

    cd backend && .venv/bin/python scripts/generate_demo_seed.py

Scores the Gokak pilot region and a 20 km grid around the demo venue
point below with the production pipeline and writes the stored rows
(with their true generated_at stamps) to app/ingestion/demo_seed.json.
Re-run on the morning of the demo so the seeded cells are inside their
3-hour live window; stale cells still serve as honest CACHED fallback.
"""

import asyncio
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import settings
from app.db import Database, init_db, list_grid_cells
from app.ingestion.grid_run import region_from_settings, run_grid, spec_from_settings
from app.ingestion.region import region_around

# Demo venue (from the Render log's Detect Location tap). Update here if
# the venue changes, then re-run.
VENUE_LAT = 12.910426854403958
VENUE_LON = 77.56492838315184


async def main() -> None:
    database = Database(":memory:")
    init_db(database=database)
    regions = [
        region_from_settings(),
        region_around(VENUE_LAT, VENUE_LON, 20.0, name="demo-bangalore"),
    ]
    for region in regions:
        report = await run_grid(
            spec_from_settings(),
            region,
            window_hours=settings.grid_window_hours,
            database=database,
        )
        print(region.name, "->", report)

    rows = list_grid_cells(limit=5000, database=database)
    out = BACKEND_DIR / "app" / "ingestion" / "demo_seed.json"
    out.write_text(json.dumps(rows), encoding="utf-8")
    stamps = sorted({r["generated_at"] for r in rows})
    print(f"wrote {len(rows)} rows to {out}; generated_at stamps: {stamps}")


if __name__ == "__main__":
    asyncio.run(main())

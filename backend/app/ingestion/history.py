"""
Historical weather ingestion for SafeGrid.

Person 1 implements this module.

Responsibility:
- Fetch PAST hourly weather from Open-Meteo, for a whole grid region at once
  (fetch_precipitation_history)
- Emit the same DataRecord shape as the forecast fetcher, so the backtest
  harness can score history with the exact code path production uses

Why this exists
---------------
The live product can only be checked against the next real flood, and in
Karnataka that is months away. But the *model* can be checked against history
today. Open-Meteo serves two historical endpoints, both free and keyless:

    archive              ERA5 reanalysis - the best free reconstruction of what
                         actually happened, ~80 years back
    historical-forecast  the forecast that was issued at the time

Honest caveat, checked rather than assumed: for the dates tested (2022-08,
2026-08) the two endpoints return IDENTICAL hourly precipitation. So the
archive cannot currently be used to separate "what was predicted" from "what
happened" at 11 km resolution. We therefore treat the archive as the
reference series and say so, instead of claiming a forecast-skill measurement
we have not made. Both endpoints are wired in so the question can be re-checked
when Open-Meteo changes behaviour.

The records produced here are a transport format only. Like forecast grid
records, they are NOT hazards: never pass them to `pipeline.evaluate_and_store()`.
"""

from __future__ import annotations

from typing import Any

from app.ingestion.open_meteo import OpenMeteoClient
from app.models.data import DataRecord


class OpenMeteoHistoryClient(OpenMeteoClient):
    """
    Fetches past hourly weather from Open-Meteo's historical endpoints.

    A subclass of the forecast client rather than a copy of it: the record
    builder, the coordinate chunking and the error handling are identical, and
    only the URL and the date parameters differ. A history record must be
    indistinguishable from a forecast record downstream, otherwise the backtest
    would be testing a different pipeline than the one that runs in production.
    """

    ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
    HISTORICAL_FORECAST_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"

    SOURCES = {
        "archive": ARCHIVE_URL,
        "historical_forecast": HISTORICAL_FORECAST_URL,
    }

    def __init__(self, source: str = "archive") -> None:
        if source not in self.SOURCES:
            raise ValueError(
                f"Unknown history source {source!r}; "
                f"expected one of {sorted(self.SOURCES)}"
            )
        # Instance attribute shadows the forecast client's class-level BASE_URL.
        self.source = source
        self.BASE_URL = self.SOURCES[source]

    async def fetch_precipitation_history(
        self,
        coords: list[tuple[str, float, float]],
        *,
        start_date: str,
        end_date: str,
    ) -> list[DataRecord]:
        """
        Batch fetch of PAST hourly weather for a whole region.

        `coords` is what `app.risk.rain_grid.cell_requests()` produces -
        (cell_id, latitude, longitude) tuples. Returns one DataRecord per cell
        per past hour, in the same order and with the same id scheme as
        `fetch_precipitation_many()`: `id = "<cell_id>:<iso_time>"`.

        `start_date` / `end_date` are inclusive ISO dates (YYYY-MM-DD), passed
        straight through to Open-Meteo. The archive is ERA5, so it trails
        reality by a few days; recent dates simply have no data yet.

        `precipitation_probability` is returned by the archive as an
        all-null series - there is no probability of rain in a reanalysis. The
        records carry probability=None, and `group_into_cell_forecasts()`
        already treats that as 100%. A missing probability is therefore a real
        absence of information, not a claim of certainty.
        """
        if not coords:
            return []

        extra_params: dict[str, Any] = {
            "start_date": start_date,
            "end_date": end_date,
        }

        records: list[DataRecord] = []
        for start in range(0, len(coords), self.MAX_LOCATIONS_PER_REQUEST):
            chunk = coords[start : start + self.MAX_LOCATIONS_PER_REQUEST]
            records.extend(
                await self._fetch_chunk(chunk, extra_params=extra_params)
            )

        return records

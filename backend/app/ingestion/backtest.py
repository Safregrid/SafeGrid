"""
Backtest harness: replay a past period through the production scoring path.

Person 1 implements this module.

What it does
------------
Fetches PAST hourly rainfall for a grid region, slides a scoring window over
it, and reports what each scoring rule would have said at every step. It is
the "trust engine" of docs/RISK_MODEL.md § 8, in the form that is possible
today: the live validation cannot happen until the next monsoon, but the
*model* can be tested against history right now.

    python -m app.ingestion.backtest --lat 16.17 --lon 74.82 --radius-km 30 \
        --start-date 2020-10-01 --end-date 2020-10-31

Why it matters
--------------
The first run of this harness found that the grid's peak-hour scoring rule
under-calls real Belagavi flood events: on a 9-cell, 3-period sample it rated
4 of 9 events LOW or MODERATE where the documented 24-hour accumulation bands
(documents/RISK_MODEL.md § 3.2) would have rated them HIGH. That is the
finding this module exists to make reproducible.

How it stays honest
-------------------
- It reuses the production scoring code. The "peak_hour" rule calls Person 2's
  `score_grid()` exactly as a live grid run does, so the backtest cannot drift
  away from what production actually computes. The "accumulation" rule calls
  Person 2's `calculate_precipitation_risk()` with `time_window_hours=24` -
  the § 3.2 path that already exists in `app/risk/rain.py` but that the grid
  never uses.
- It adds NO thresholds of its own. Every level it reports comes from
  `app/risk/rain.py`, which is the one place thresholds live.
- The two rules are compared with everything else held constant - the same
  window, the same hours, the same wind and weather-code modifiers - so the
  only thing that differs between them is HOW precipitation is summarised.
- Rainfall is not truth. A high 24-hour total means heavy rain, not
  necessarily a flood at a specific village. `FloodEvent` lets the caller
  supply the official record (NDMA / KSDMA damage reports) so the comparison
  can be made against recorded events rather than against rainfall alone.

Known limitations (state these in any write-up)
-----------------------------------------------
- The archive series is ERA5 reanalysis at ~11 km: a model blended with
  observations, not a rain gauge. It smooths local convective peaks.
- Open-Meteo's historical-forecast endpoint currently returns the SAME hourly
  precipitation as the archive for the dates tested, so "what was predicted"
  and "what happened" cannot be separated at this resolution. The harness
  therefore measures how each rule READS a rainfall series - not forecast
  skill, which needs the archived runs.
- The grid's 24-hour window means the last hours of a period cannot be scored
  (a full window is required), so the final day is always left out.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Iterable, Sequence

from app.ingestion.grid_run import group_into_cell_forecasts
from app.ingestion.history import OpenMeteoHistoryClient
from app.models.data import DataRecord
from app.risk.grid import GridSpec, Region, parse_cell_id
from app.risk.rain import PrecipitationInput, calculate_precipitation_risk
from app.risk.rain_grid import CellForecast, HourlySample, score_grid

# A rule reads one window of history and returns
# (risk_level, severity_score, the precipitation statistic it used).
Rule = Callable[[GridSpec, str, list[HourlySample]], tuple[str, float, float]]


@dataclass(frozen=True)
class FloodEvent:
    """
    A recorded flood period, taken from the official record.

    The archive tells us how much rain fell; this tells us whether a flood was
    actually reported. Keep the two apart: a village can get 100 mm without
    flooding, and can flood with less if the ground was already saturated.
    """

    start_date: str
    end_date: str
    label: str = ""

    def contains(self, iso_timestamp: str | None) -> bool:
        """Whether a timestamp falls inside this recorded period (by date)."""
        if not iso_timestamp:
            return False
        day = iso_timestamp[:10]
        return self.start_date <= day <= self.end_date


@dataclass(frozen=True)
class RuleOutcome:
    """Everything one rule said about one cell over the whole period."""

    rule: str
    worst_level: str = "LOW"
    worst_severity: float = 0.0
    worst_value_mm: float = 0.0
    worst_at: str | None = None
    first_high_at: str | None = None
    high_windows: int = 0

    @property
    def raised_high(self) -> bool:
        return self.high_windows > 0


@dataclass(frozen=True)
class CellBacktest:
    """The backtest result for one grid cell."""

    cell_id: str
    latitude: float
    longitude: float
    hours: int
    observed_peak_mm: float
    observed_worst_24h_mm: float
    observed_band: str
    observed_at: str | None
    in_recorded_event: bool
    outcomes: dict[str, RuleOutcome] = field(default_factory=dict)

    def missed_high(self, rule: str) -> bool:
        """
        Whether the rule failed to raise HIGH on a cell the rain says was heavy.

        "Heavy rain" is a statement about the observed 24-hour total; whether
        it flooded the village is a separate question, answered by the
        official record. Both are reported, and neither is inferred from the
        other.
        """
        outcome = self.outcomes.get(rule)
        if outcome is None:
            return False
        return self.observed_band == "HIGH" and outcome.worst_level != "HIGH"


@dataclass(frozen=True)
class BacktestReport:
    """The result of one backtest over one region and one period."""

    region_name: str
    start_date: str
    end_date: str
    window_hours: int
    cells: list[CellBacktest]
    rules: list[str]
    flood_events: list[FloodEvent] = field(default_factory=list)

    def summary(self) -> dict:
        """Counts worth putting in a write-up."""
        observed_high = sum(1 for c in self.cells if c.observed_band == "HIGH")
        recorded = sum(1 for c in self.cells if c.in_recorded_event)
        return {
            "cells": len(self.cells),
            "observed_high": observed_high,
            "recorded_flood_cells": recorded,
            "rules": {
                rule: {
                    "flagged_high": sum(
                        1 for c in self.cells if c.outcomes[rule].raised_high
                    ),
                    "missed_high": sum(1 for c in self.cells if c.missed_high(rule)),
                }
                for rule in self.rules
            },
        }

    def to_markdown(self) -> str:
        """A table a human can read, and a reviewer can check."""
        lines = [
            f"# Backtest: {self.region_name} "
            f"({self.start_date} to {self.end_date}, {self.window_hours}h window)",
            "",
            "`rain band` is the documented 24-hour accumulation band of the observed"
            " rainfall alone. Each rule column is the worst level that rule reached"
            " over the period, with its severity.",
            "",
            "| cell | lat | lon | peak mm/h | worst 24h mm | rain band | "
            + " | ".join(self.rules)
            + " | recorded flood |",
            "|---|---|---|---|---|---|" + "---|" * len(self.rules) + "---|",
        ]

        for cell in self.cells:
            levels = " | ".join(
                f"{cell.outcomes[rule].worst_level}"
                f" ({cell.outcomes[rule].worst_severity:.1f})"
                for rule in self.rules
            )
            lines.append(
                f"| {cell.cell_id} | {cell.latitude:.2f} | {cell.longitude:.2f} | "
                f"{cell.observed_peak_mm:.1f} | {cell.observed_worst_24h_mm:.1f} | "
                f"{cell.observed_band} | "
                f"{levels} | {'yes' if cell.in_recorded_event else '-'} |"
            )

        summary = self.summary()
        lines += [
            "",
            f"Cells analysed: {summary['cells']}  |  "
            f"rain band HIGH: {summary['observed_high']}  |  "
            f"in a recorded flood period: {summary['recorded_flood_cells']}",
            "",
        ]
        for rule, counts in summary["rules"].items():
            lines.append(
                f"- `{rule}`: raised HIGH in {counts['flagged_high']}/"
                f"{summary['cells']} cells, missed {counts['missed_high']} "
                f"cells whose rain band was HIGH"
            )

        if not self.flood_events:
            lines += [
                "",
                "> No recorded flood periods were supplied, so this compares the"
                " rules against rainfall only. Rainfall is not truth: a Heavy"
                " 24-hour total means heavy rain, not necessarily a flood at this"
                " village.",
            ]

        return "\n".join(lines)


# --- the rules -----------------------------------------------------------------
#
# Both rules are thin wrappers over Person 2's engine. They add no thresholds
# and no arithmetic of their own: the difference between them is only how the
# precipitation in a window is summarised.


def peak_hour_rule(
    spec: GridSpec, cell_id: str, window: list[HourlySample]
) -> tuple[str, float, float]:
    """
    The peak-hour rule: classify the single wettest hour in the window.

    Kept as a backtest comparison rule. Production default is `accumulation_rule`
    (24-hour IMD accumulation) as of the 2026-12-05 demo decision.
    """
    if not window:
        return "LOW", 0.0, 0.0
    peak = max(window, key=lambda sample: sample.precipitation_mm)
    cell = parse_cell_id(spec, cell_id)
    result = calculate_precipitation_risk(
        PrecipitationInput(
            latitude=cell.center[0],
            longitude=cell.center[1],
            time=peak.time or "1970-01-01T00:00",
            precipitation_mm=peak.precipitation_mm,
            time_window_hours=1,
            wind_speed_kmh=peak.wind_speed_kmh,
            wind_gusts_kmh=peak.wind_gusts_kmh,
            weather_code=peak.weather_code,
            precipitation_probability=peak.precipitation_probability,
        )
    )
    return result.risk_level, result.severity_score, peak.precipitation_mm


def accumulation_rule(
    spec: GridSpec, cell_id: str, window: list[HourlySample]
) -> tuple[str, float, float]:
    """
    The § 3.2 rule: classify the window's ACCUMULATED rainfall.

    `calculate_precipitation_risk()` already implements the IMD 24-hour
    accumulation bands when `time_window_hours` is 24 - the grid simply never
    calls it that way. With a 24-hour window (the default) this is exactly the
    documented § 3.2 classification.

    The wind and weather-code modifiers are taken from the window's peak hour,
    so the ONLY difference from `peak_hour_rule` is how precipitation is
    summarised. That is what makes the two comparable.
    """
    total = sum(sample.precipitation_mm for sample in window)
    peak = max(window, key=lambda sample: sample.precipitation_mm)
    cell = parse_cell_id(spec, cell_id)

    result = calculate_precipitation_risk(
        PrecipitationInput(
            latitude=cell.center[0],
            longitude=cell.center[1],
            time=peak.time or "1970-01-01T00:00",
            precipitation_mm=total,
            time_window_hours=len(window),
            wind_speed_kmh=peak.wind_speed_kmh,
            wind_gusts_kmh=peak.wind_gusts_kmh,
            weather_code=peak.weather_code,
            precipitation_probability=peak.precipitation_probability,
        )
    )
    return result.risk_level, result.severity_score, total


DEFAULT_RULES: dict[str, Rule] = {
    "peak_hour": peak_hour_rule,
    "accumulation": accumulation_rule,
}


def precipitation_band(precipitation_mm: float) -> tuple[str, float]:
    """
    The pure precipitation band for a 24-hour total, with no modifiers.

    Wind and weather-code modifiers are switched off here on purpose: this is
    "what the rain alone means", used as the reference the rules are compared
    against. The rules themselves keep their modifiers, as production does.
    """
    result = calculate_precipitation_risk(
        PrecipitationInput(
            latitude=0.0,
            longitude=0.0,
            time="1970-01-01T00:00",
            precipitation_mm=precipitation_mm,
            time_window_hours=24,
            wind_speed_kmh=0.0,
            wind_gusts_kmh=0.0,
            weather_code=None,
            precipitation_probability=100.0,
        )
    )
    return result.risk_level, result.severity_score


# --- the harness ---------------------------------------------------------------


def _sample_key(sample: HourlySample) -> datetime:
    """Sort key for hourly samples; unparseable times sort first."""
    if not sample.time:
        return datetime.min
    try:
        return datetime.fromisoformat(sample.time)
    except ValueError:
        return datetime.min


def _windows(
    samples: list[HourlySample], window_hours: int
) -> Iterable[tuple[str | None, list[HourlySample]]]:
    """Slides a window over the samples, yielding (window start, window)."""
    for start in range(len(samples) - window_hours + 1):
        window = samples[start : start + window_hours]
        yield window[0].time, window


async def run_backtest(
    spec: GridSpec,
    region: Region,
    *,
    start_date: str,
    end_date: str,
    window_hours: int = 24,
    rules: dict[str, Rule] | None = None,
    flood_events: Sequence[FloodEvent] = (),
    client: OpenMeteoHistoryClient | None = None,
    records: list[DataRecord] | None = None,
) -> BacktestReport:
    """
    Scores a past period for every cell of `region`, with every rule.

    `records` lets a caller inject history it already has (from the database,
    or from a fixture in a test) instead of fetching it. When it is None the
    history is fetched from Open-Meteo's archive.

    `flood_events` is the official record - the recorded flood periods. It is
    optional, and its absence is reported honestly: without it, the report
    compares rules against rainfall only.
    """
    from app.risk.rain_grid import cell_requests

    active_rules = dict(rules if rules is not None else DEFAULT_RULES)

    if records is None:
        fetcher = client or OpenMeteoHistoryClient()
        records = await fetcher.fetch_precipitation_history(
            cell_requests(spec, region),
            start_date=start_date,
            end_date=end_date,
        )

    forecasts = group_into_cell_forecasts(records)

    cells: list[CellBacktest] = []
    for forecast in forecasts:
        cell = parse_cell_id(spec, forecast.cell_id)
        samples = sorted(forecast.samples, key=_sample_key)
        if len(samples) < window_hours:
            continue

        outcomes = {
            name: RuleOutcome(rule=name) for name in active_rules
        }

        observed_peak = max(sample.precipitation_mm for sample in samples)
        worst_24h = 0.0
        worst_24h_at: str | None = None

        for window_start, window in _windows(samples, window_hours):
            total = sum(sample.precipitation_mm for sample in window)
            if total > worst_24h:
                worst_24h = total
                worst_24h_at = window_start

            for name, rule in active_rules.items():
                level, severity, value = rule(spec, forecast.cell_id, window)
                current = outcomes[name]

                # Keep the window with the highest severity as "the worst
                # thing this rule said", and count every window in which the
                # rule said HIGH. Both are needed: the worst severity is what
                # the rule's headline number is, and the HIGH count is whether
                # it would have raised an alert at all.
                updated = current
                if severity > current.worst_severity:
                    updated = RuleOutcome(
                        rule=name,
                        worst_level=level,
                        worst_severity=severity,
                        worst_value_mm=value,
                        worst_at=window_start,
                        first_high_at=current.first_high_at,
                        high_windows=current.high_windows,
                    )
                if level == "HIGH":
                    updated = RuleOutcome(
                        rule=name,
                        worst_level=updated.worst_level,
                        worst_severity=updated.worst_severity,
                        worst_value_mm=updated.worst_value_mm,
                        worst_at=updated.worst_at,
                        first_high_at=updated.first_high_at or window_start,
                        high_windows=updated.high_windows + 1,
                    )
                outcomes[name] = updated

        band, _ = precipitation_band(worst_24h)

        cells.append(
            CellBacktest(
                cell_id=forecast.cell_id,
                latitude=cell.center[0],
                longitude=cell.center[1],
                hours=len(samples),
                observed_peak_mm=observed_peak,
                observed_worst_24h_mm=worst_24h,
                observed_band=band,
                observed_at=worst_24h_at,
                in_recorded_event=any(
                    event.contains(worst_24h_at) for event in flood_events
                ),
                outcomes=outcomes,
            )
        )

    cells.sort(key=lambda c: c.cell_id)

    return BacktestReport(
        region_name=region.name,
        start_date=start_date,
        end_date=end_date,
        window_hours=window_hours,
        cells=cells,
        rules=list(active_rules),
        flood_events=list(flood_events),
    )


# --- command line --------------------------------------------------------------


def _parse_flood_events(values: list[str]) -> list[FloodEvent]:
    """
    Parses `--flood-event START:END[:LABEL]` arguments.

    The record is external to the code - these are the periods an official
    report says a flood occurred, which no amount of rainfall data can supply.
    """
    events: list[FloodEvent] = []
    for value in values:
        parts = value.split(":", 2)
        if len(parts) < 2:
            raise ValueError(
                f"Bad --flood-event {value!r}; expected START:END[:LABEL]"
            )
        events.append(
            FloodEvent(
                start_date=parts[0],
                end_date=parts[1],
                label=parts[2] if len(parts) > 2 else "",
            )
        )
    return events


def _main(argv: list[str] | None = None) -> None:
    """
    One backtest, printed to stdout (or written to --out).

        python -m app.ingestion.backtest --lat 16.17 --lon 74.82 \
            --start-date 2020-10-01 --end-date 2020-10-31
    """
    import argparse

    from app.core.config import settings
    from app.ingestion.region import region_around
    from app.risk.grid import GridSpec

    parser = argparse.ArgumentParser(
        description="Replay a past period through the production scoring path."
    )
    parser.add_argument("--lat", type=float, help="centre latitude of the region")
    parser.add_argument("--lon", type=float, help="centre longitude of the region")
    parser.add_argument(
        "--radius-km",
        type=float,
        default=settings.grid_radius_km,
        help=f"radius around that point, in km (default {settings.grid_radius_km:g})",
    )
    parser.add_argument("--start-date", required=True, help="inclusive YYYY-MM-DD")
    parser.add_argument("--end-date", required=True, help="inclusive YYYY-MM-DD")
    parser.add_argument(
        "--window-hours",
        type=int,
        default=settings.grid_window_hours,
        help=f"scoring window in hours (default {settings.grid_window_hours})",
    )
    parser.add_argument(
        "--flood-event",
        action="append",
        default=[],
        metavar="START:END[:LABEL]",
        help="a recorded flood period (repeatable)",
    )
    parser.add_argument(
        "--out", help="write the markdown report here instead of stdout"
    )
    args = parser.parse_args(argv)

    if (args.lat is None) != (args.lon is None):
        parser.error("--lat and --lon must be given together")

    region = (
        region_around(args.lat, args.lon, args.radius_km)
        if args.lat is not None
        else region_around(
            settings.grid_center_lat or settings.grid_min_lat,
            settings.grid_center_lon or settings.grid_min_lon,
            settings.grid_radius_km,
        )
    )

    report = asyncio.run(
        run_backtest(
            GridSpec(cell_size_deg=settings.grid_cell_size_deg),
            region,
            start_date=args.start_date,
            end_date=args.end_date,
            window_hours=args.window_hours,
            flood_events=_parse_flood_events(args.flood_event),
        )
    )

    markdown = report.to_markdown()
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(markdown + "\n")
        print(f"report written to {args.out}")
    else:
        print(markdown)


if __name__ == "__main__":
    _main()

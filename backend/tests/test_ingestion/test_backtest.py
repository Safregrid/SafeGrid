"""
Tests for the backtest harness (app/ingestion/backtest.py).

No test here touches the network: the harness is given history as injected
records, so a test session can never depend on Open-Meteo being up.

The tests that matter most are the ones that pin the FINDING: with the grid's
current peak-hour rule, a day of heavy rain that the documented 24-hour
accumulation band calls HIGH is under-called. If somebody changes the rule and
that stops being true, this test says why it changed.
"""

from datetime import datetime, timedelta

import pytest

from app.ingestion.backtest import (
    BacktestReport,
    CellBacktest,
    FloodEvent,
    RuleOutcome,
    accumulation_rule,
    peak_hour_rule,
    precipitation_band,
    run_backtest,
)
from app.ingestion.region import region_around
from app.models.data import DataRecord
from app.models.hazard import GeoPoint
from app.risk.grid import GridSpec, cell_id_at
from app.risk.rain_grid import CellForecast, score_grid


SPEC = GridSpec(cell_size_deg=0.1)
CELL_LAT, CELL_LON = 16.15, 74.85
CELL_ID = cell_id_at(SPEC, CELL_LAT, CELL_LON)


def _records(hourly_mm: list[float], *, start: str = "2020-10-14T00:00") -> list[DataRecord]:
    """Builds history records for one cell, in the production id format."""
    first = datetime.fromisoformat(start)
    records = []
    for index, amount in enumerate(hourly_mm):
        stamp = first + timedelta(hours=index)
        records.append(
            DataRecord(
                id=f"{CELL_ID}:{stamp.isoformat()}",
                data_type="weather",
                source="open_meteo",
                timestamp=stamp,
                location=GeoPoint(coordinates=[CELL_LON, CELL_LAT]),
                magnitude=amount,
                probability=None,
                specific_data={
                    "precipitation_mm": amount,
                    "wind_speed_kmh": 0.0,
                    "wind_gusts_kmh": 0.0,
                    "weather_code": None,
                },
            )
        )
    return records


def _window(hourly_mm: list[float]):
    """The same hours as a list of HourlySample, for calling a rule directly."""
    from app.risk.rain_grid import HourlySample

    first = datetime.fromisoformat("2020-10-14T00:00")
    return [
        HourlySample(
            precipitation_mm=amount,
            wind_speed_kmh=0.0,
            wind_gusts_kmh=0.0,
            weather_code=None,
            precipitation_probability=100.0,
            time=(first + timedelta(hours=index)).isoformat(),
        )
        for index, amount in enumerate(hourly_mm)
    ]


# --- the rules ------------------------------------------------------------------


def test_the_peak_hour_rule_is_the_single_wettest_hour():
    """
    Peak-hour isolates the worst single hour. (Production grid default is
    accumulation since the 2026-12-05 demo decision; this rule stays as a
    comparison baseline in the backtest.)
    """
    window = _window([3.5] * 24)

    level, severity, value = peak_hour_rule(SPEC, CELL_ID, window)

    assert level == "LOW"
    assert value == 3.5
    assert severity >= 0.0


def test_the_peak_hour_rule_reads_the_peak_hour():
    """84 mm in 24 hours, but never more than 3.5 mm in any one hour."""
    window = _window([3.5] * 24)

    level, severity, value = peak_hour_rule(SPEC, CELL_ID, window)

    assert value == 3.5
    assert level == "LOW"


def test_the_accumulation_rule_reads_the_24_hour_total():
    """The same 24 hours, summed: 84 mm, which the § 3.2 band calls Heavy."""
    window = _window([3.5] * 24)

    level, severity, value = accumulation_rule(SPEC, CELL_ID, window)

    assert value == pytest.approx(84.0)
    assert level == "HIGH"


def test_the_rules_agree_on_a_heavy_rain_day():
    """
    Pin the 24-hour heavy-rain case.

    24 hours of 3.5 mm/h is 84 mm in a day - IMD "Heavy". Accumulation (and the
    pure 24h band) must call it HIGH. Peak-hour alone reads 3.5 mm/h and is LOW,
    which is the under-calling the backtest surfaced.
    """
    window = _window([3.5] * 24)

    assert peak_hour_rule(SPEC, CELL_ID, window)[0] == "LOW"
    assert accumulation_rule(SPEC, CELL_ID, window)[0] == "HIGH"
    assert precipitation_band(84.0)[0] == "HIGH"


def test_the_accumulation_rule_keeps_the_same_modifiers_as_the_peak_rule():
    """
    The two rules must differ ONLY in how precipitation is summarised.

    Otherwise a comparison between them measures the modifiers as well as the
    statistic, and the conclusion would be wrong.
    """
    from app.risk.rain_grid import HourlySample

    window = [
        HourlySample(
            precipitation_mm=3.5,
            wind_speed_kmh=60.0,  # a strong wind: +1.5 in both rules
            wind_gusts_kmh=70.0,
            weather_code=95,  # thunderstorm: floors HIGH
            precipitation_probability=100.0,
            time="2020-10-14T00:00",
        )
    ] * 24

    _, peak_severity, _ = peak_hour_rule(SPEC, CELL_ID, window)
    _, accum_severity, _ = accumulation_rule(SPEC, CELL_ID, window)

    # Same modifiers, different precipitation statistic: the accumulation rule
    # must be at least as severe, and here the thunderstorm floor lifts both.
    assert accum_severity >= peak_severity
    assert peak_hour_rule(SPEC, CELL_ID, window)[0] == "HIGH"


# --- the harness ----------------------------------------------------------------


async def test_the_backtest_reports_the_worst_window():
    """A heavy-rain day inside a quiet period is still the worst window."""
    hourly = [0.0] * 12 + [3.5] * 24 + [0.0] * 12
    region = region_around(CELL_LAT, CELL_LON, radius_km=12)

    report = await run_backtest(
        SPEC,
        region,
        start_date="2020-10-14",
        end_date="2020-10-14",
        records=_records(hourly),
    )

    assert len(report.cells) == 1
    cell = report.cells[0]
    assert cell.observed_worst_24h_mm == pytest.approx(84.0)
    assert cell.observed_band == "HIGH"
    # 24 hours * 3.5 mm/h = 84 mm (IMD Heavy). Accumulation catches it.
    assert cell.outcomes["peak_hour"].worst_level == "LOW"      # peak hour is only 3.5 mm/h
    assert cell.outcomes["accumulation"].worst_level == "HIGH"
    assert cell.outcomes["accumulation"].raised_high is True
    assert cell.outcomes["peak_hour"].raised_high is False


async def test_the_backtest_counts_a_missed_high():
    region = region_around(CELL_LAT, CELL_LON, radius_km=12)

    report = await run_backtest(
        SPEC,
        region,
        start_date="2020-10-14",
        end_date="2020-10-14",
        records=_records([3.5] * 24),
    )

    cell = report.cells[0]
    assert cell.missed_high("peak_hour") is True
    assert cell.missed_high("accumulation") is False

    summary = report.summary()
    assert summary["cells"] == 1
    assert summary["observed_high"] == 1
    assert summary["rules"]["peak_hour"]["missed_high"] == 1
    assert summary["rules"]["accumulation"]["missed_high"] == 0


async def test_a_miss_is_not_counted_when_the_rain_was_light():
    """`missed_high` means "the rain said heavy and we did not say so"."""
    region = region_around(CELL_LAT, CELL_LON, radius_km=12)

    report = await run_backtest(
        SPEC,
        region,
        start_date="2020-10-14",
        end_date="2020-10-14",
        records=_records([0.2] * 24),
    )

    cell = report.cells[0]
    assert cell.observed_band == "LOW"
    assert cell.missed_high("peak_hour") is False
    assert cell.missed_high("accumulation") is False


async def test_a_cell_with_too_few_hours_is_skipped_not_guessed():
    """
    A partial record cannot fill a 24-hour window.

    It is left out of the report rather than scored on what it has, which
    would be a claim about less rainfall than the model actually needs.
    """
    region = region_around(CELL_LAT, CELL_LON, radius_km=12)

    report = await run_backtest(
        SPEC,
        region,
        start_date="2020-10-14",
        end_date="2020-10-14",
        records=_records([3.5] * 6),
    )

    assert report.cells == []


async def test_a_recorded_flood_period_marks_the_cell():
    """
    Rainfall is not truth. The official record says whether a flood happened.
    """
    region = region_around(CELL_LAT, CELL_LON, radius_km=12)
    hourly = [0.0] * 12 + [3.5] * 24 + [0.0] * 12

    inside = await run_backtest(
        SPEC,
        region,
        start_date="2020-10-14",
        end_date="2020-10-14",
        records=_records(hourly),
        flood_events=[FloodEvent("2020-10-14", "2020-10-15", "Belagavi floods")],
    )
    outside = await run_backtest(
        SPEC,
        region,
        start_date="2020-10-14",
        end_date="2020-10-14",
        records=_records(hourly),
        flood_events=[FloodEvent("2019-08-01", "2019-08-31", "some other flood")],
    )

    assert inside.cells[0].in_recorded_event is True
    assert outside.cells[0].in_recorded_event is False


def test_a_flood_event_contains_only_its_own_dates():
    event = FloodEvent("2020-10-12", "2020-10-20", "Belagavi floods")

    assert event.contains("2020-10-15T06:00") is True
    assert event.contains("2020-10-12T00:00") is True
    assert event.contains("2020-10-20T23:00") is True
    assert event.contains("2020-10-11T23:00") is False
    assert event.contains("2020-10-21T00:00") is False
    assert event.contains(None) is False


async def test_the_report_says_when_it_has_no_recorded_events():
    """
    Without the official record, the report must say so rather than letting
    the rainfall comparison stand in for it.
    """
    region = region_around(CELL_LAT, CELL_LON, radius_km=12)

    report = await run_backtest(
        SPEC,
        region,
        start_date="2020-10-14",
        end_date="2020-10-14",
        records=_records([3.5] * 24),
    )

    markdown = report.to_markdown()
    assert "No recorded flood periods" in markdown
    assert "Rainfall is not truth" in markdown


async def test_the_report_names_the_rules_and_the_misses():
    region = region_around(CELL_LAT, CELL_LON, radius_km=12)

    report = await run_backtest(
        SPEC,
        region,
        start_date="2020-10-14",
        end_date="2020-10-14",
        records=_records([3.5] * 24),
    )

    markdown = report.to_markdown()
    assert "peak_hour" in markdown
    assert "accumulation" in markdown
    assert "missed 1" in markdown

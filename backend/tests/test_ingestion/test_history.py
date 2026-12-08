"""
Tests for the historical weather client (app/ingestion/history.py).

No test here touches the network. The archive API is public and keyless, but
CI must not depend on a third party being up - see tests/conftest.py.
"""

import httpx
import pytest

from app.ingestion.history import OpenMeteoHistoryClient
from app.ingestion.open_meteo import OpenMeteoError, split_grid_record_id


# The archive returns precipitation_probability as an all-null series: there is
# no probability of rain in a reanalysis.
ARCHIVE_RESPONSE = {
    "hourly": {
        "time": ["2020-10-14T00:00", "2020-10-14T01:00"],
        "precipitation": [12.0, 3.5],
        "precipitation_probability": [None, None],
        "wind_speed_10m": [8.0, 9.0],
        "wind_gusts_10m": [15.0, 16.0],
        "weather_code": [63, 61],
    }
}


class MockResponse:
    def __init__(self, data=None, status_code=200):
        self.data = data
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            request = httpx.Request("GET", "https://archive-api.open-meteo.com/v1/archive")
            response = httpx.Response(self.status_code, request=request)
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}", request=request, response=response
            )

    def json(self):
        return self.data


class MockAsyncClient:
    """Records the requests it was asked to make."""

    def __init__(self, response=None, error=None, calls=None):
        self.response = response
        self.error = error
        self.calls = calls if calls is not None else []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        pass

    async def get(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if self.error:
            raise self.error

        # Open-Meteo answers a multi-location request with one result per
        # location, in request order, so the mock has to do the same.
        params = kwargs.get("params") or {}
        locations = str(params.get("latitude", "")).count(",") + 1
        source = self.response
        if source is not None and isinstance(source.data, dict):
            return MockResponse(
                data=[source.data] * locations, status_code=source.status_code
            )
        return source


def _patch_client(monkeypatch, response=None, error=None):
    """Patches httpx.AsyncClient and returns the list that records the calls."""
    calls: list = []
    monkeypatch.setattr(
        "httpx.AsyncClient",
        lambda *a, **k: MockAsyncClient(
            response=response, error=error, calls=calls
        ),
    )
    return calls


def test_unknown_source_is_rejected():
    with pytest.raises(ValueError, match="Unknown history source"):
        OpenMeteoHistoryClient(source="nonsense")


def test_the_two_sources_use_their_own_endpoints():
    assert (
        OpenMeteoHistoryClient().BASE_URL
        == "https://archive-api.open-meteo.com/v1/archive"
    )
    assert (
        OpenMeteoHistoryClient(source="historical_forecast").BASE_URL
        == "https://historical-forecast-api.open-meteo.com/v1/forecast"
    )


async def test_history_records_use_the_same_id_scheme_as_forecasts(monkeypatch):
    """A history record must be indistinguishable from a forecast record."""
    _patch_client(monkeypatch, response=MockResponse(ARCHIVE_RESPONSE))

    client = OpenMeteoHistoryClient()
    records = await client.fetch_precipitation_history(
        [("grid:0.1:1061:2548", 16.15, 74.85)],
        start_date="2020-10-14",
        end_date="2020-10-14",
    )

    assert len(records) == 2
    cell_id, iso_time = split_grid_record_id(records[0].id)
    assert cell_id == "grid:0.1:1061:2548"
    assert iso_time == "2020-10-14T00:00"
    assert records[0].specific_data["precipitation_mm"] == 12.0
    assert records[0].data_type == "weather"
    assert records[0].source == "open_meteo"


async def test_null_probability_is_kept_as_absent(monkeypatch):
    """
    The archive has no probability of rain, and the record must not invent one.

    A reanalysis is a measurement, not a forecast: "100% chance of rain" would
    be a claim the source never made. None means "no probability information".
    """
    _patch_client(monkeypatch, response=MockResponse(ARCHIVE_RESPONSE))

    client = OpenMeteoHistoryClient()
    records = await client.fetch_precipitation_history(
        [("grid:0.1:1061:2548", 16.15, 74.85)],
        start_date="2020-10-14",
        end_date="2020-10-14",
    )

    assert records[0].probability is None


async def test_the_request_carries_the_date_range(monkeypatch):
    calls = _patch_client(monkeypatch, response=MockResponse(ARCHIVE_RESPONSE))

    client = OpenMeteoHistoryClient()
    await client.fetch_precipitation_history(
        [("grid:0.1:1061:2548", 16.15, 74.85)],
        start_date="2020-10-01",
        end_date="2020-10-31",
    )

    assert len(calls) == 1
    params = calls[0][1]["params"]
    assert params["start_date"] == "2020-10-01"
    assert params["end_date"] == "2020-10-31"
    # The archive has no notion of a forecast horizon.
    assert "forecast_days" not in params


async def test_a_region_larger_than_one_request_is_split(monkeypatch):
    calls = _patch_client(monkeypatch, response=MockResponse(ARCHIVE_RESPONSE))

    client = OpenMeteoHistoryClient()
    monkeypatch.setattr(client, "MAX_LOCATIONS_PER_REQUEST", 2)

    coords = [
        (f"grid:0.1:1061:{2548 + i}", 16.15, 74.85) for i in range(5)
    ]
    await client.fetch_precipitation_history(
        coords, start_date="2020-10-14", end_date="2020-10-14"
    )

    assert len(calls) == 3  # 2 + 2 + 1


async def test_an_empty_region_makes_no_request(monkeypatch):
    calls = _patch_client(monkeypatch, response=MockResponse(ARCHIVE_RESPONSE))

    client = OpenMeteoHistoryClient()
    records = await client.fetch_precipitation_history(
        [], start_date="2020-10-14", end_date="2020-10-14"
    )

    assert records == []
    assert calls == []


async def test_an_http_failure_becomes_an_open_meteo_error(monkeypatch):
    _patch_client(monkeypatch, response=MockResponse(status_code=500))

    client = OpenMeteoHistoryClient()
    with pytest.raises(OpenMeteoError, match="HTTP 500"):
        await client.fetch_precipitation_history(
            [("grid:0.1:1061:2548", 16.15, 74.85)],
            start_date="2020-10-14",
            end_date="2020-10-14",
        )

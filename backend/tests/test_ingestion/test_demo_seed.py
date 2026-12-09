"""Tests for load_demo_seed (demo-only snapshot into an empty DB)."""

import json

import pytest

from app.core.config import settings
from app.db import init_db, list_grid_cells
from app.db.session import Database
from app.ingestion.grid_run import load_demo_seed

STAMP = "2026-12-09T13:43:18.587004+00:00"

SEED_ROWS = [
    {
        "cell_id": "grid:0.1:1059:2546",
        "latitude": 16.17,
        "longitude": 74.82,
        "cell_size": 0.1,
        "risk_level": "LOW",
        "severity_score": 0.0,
        "precipitation_mm": 0.0,
        "affected_area": None,
        "computed_at": STAMP,
        "generated_at": STAMP,
    }
]


def _fresh_db() -> Database:
    database = Database(db_path=":memory:")
    init_db(database=database)
    return database


def _seed_file(tmp_path, rows=SEED_ROWS):
    path = tmp_path / "demo_seed.json"
    path.write_text(json.dumps(rows), encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def _seed_enabled(monkeypatch):
    monkeypatch.setattr(settings, "demo_seed_enabled", True)


def test_loads_seed_into_empty_db_preserving_stamp(tmp_path):
    database = _fresh_db()

    written = load_demo_seed(database, seed_path=_seed_file(tmp_path))

    assert written == 1
    cells = list_grid_cells(database=database)
    assert cells[0]["cell_id"] == "grid:0.1:1059:2546"
    assert cells[0]["generated_at"] == STAMP


def test_does_not_overwrite_existing_cells(tmp_path):
    database = _fresh_db()
    load_demo_seed(database, seed_path=_seed_file(tmp_path))

    # Second load is a no-op: live/seeded data already present wins.
    assert load_demo_seed(database, seed_path=_seed_file(tmp_path)) == 0
    assert len(list_grid_cells(database=database)) == 1


def test_disabled_setting_is_noop(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "demo_seed_enabled", False)
    database = _fresh_db()

    assert load_demo_seed(database, seed_path=_seed_file(tmp_path)) == 0
    assert list_grid_cells(database=database) == []

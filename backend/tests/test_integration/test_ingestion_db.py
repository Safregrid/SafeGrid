import pytest

from app.db import get_data_record, init_db, save_data_record
from app.db.session import Database
from app.ingestion.open_meteo import OpenMeteoClient
from app.models.data import DataRecord


@pytest.mark.asyncio
@pytest.mark.integration
async def test_open_meteo_data_record_persists_to_database(tmp_path):
    """Live network test: fetch from Open-Meteo and round-trip through SQLite."""
    database = Database(db_path=tmp_path / "integration.db")
    init_db(database=database)

    client = OpenMeteoClient()

    records = await client.fetch_precipitation(
        lat=14.617094,
        lon=74.844864,
    )

    assert records
    assert all(isinstance(record, DataRecord) for record in records)

    record = records[0]

    save_data_record(record, database=database)

    saved = get_data_record(record.id, database=database)

    assert saved is not None

    assert saved["id"] == record.id
    assert saved["data_type"] == record.data_type
    assert saved["source"] == record.source
    assert saved["probability"] == record.probability
    assert saved["specific_data"] == record.specific_data
    assert saved["latitude"] == record.location.coordinates[1]
    assert saved["longitude"] == record.location.coordinates[0]
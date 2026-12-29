"""Alembic upgrade/downgrade against a real MySQL database."""

from __future__ import annotations

import asyncio

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import create_async_engine

EXPECTED_TABLES = {
    "organization",
    "app_user",
    "farm",
    "parcel",
    "season_crop",
    "flight",
    "media_asset",
    "orthomosaic",
    "analysis_run",
    "detection",
    "parcel_stat",
    "weather_event",
    "mission",
    "mission_run",
    "mission_run_event",
}


def _config(url: str) -> Config:
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", url)
    return config


async def _tables(url: str) -> set[str]:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as connection:
            return set(
                await connection.run_sync(lambda sync_connection: inspect(sync_connection).get_table_names())
            )
    finally:
        await engine.dispose()


def test_upgrade_and_downgrade(migration_database_url: tuple[str, str]) -> None:
    _, url = migration_database_url
    config = _config(url)

    command.upgrade(config, "head")
    tables = asyncio.run(_tables(url))
    assert EXPECTED_TABLES.issubset(tables)

    command.downgrade(config, "base")
    tables_after = asyncio.run(_tables(url))
    assert EXPECTED_TABLES.isdisjoint(tables_after)

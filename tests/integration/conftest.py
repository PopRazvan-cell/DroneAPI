"""Integration-test database fixtures (real MySQL)."""

from __future__ import annotations

import asyncio
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from agridrone.api.main import create_app
from agridrone.core.config import Settings
from agridrone.core.constants import DEV_USER_EMAIL
from agridrone.db.models import AppUser, Farm, Organization


@dataclass(frozen=True, slots=True)
class TestDatabase:
    url: str
    name: str
    org_a_id: UUID
    org_b_id: UUID


def _explicit_test_url() -> str | None:
    return os.environ.get("TEST_DATABASE_URL")


def _base_url() -> str:
    return _explicit_test_url() or Settings().sqlalchemy_database_url


def _with_database(url: str, name: str) -> str:
    return make_url(url).set(database=name).render_as_string(hide_password=False)


def _database_name(url: str, suffix: str = "") -> str:
    name = make_url(url).database or "AgridroneTest"
    name = re.sub(r"[^A-Za-z0-9_]", "_", name)
    return f"{name}{suffix}"[:64]


def _alembic_config(url: str) -> Config:
    config = Config(str(Path("alembic.ini")))
    config.set_main_option("sqlalchemy.url", url)
    return config


async def _admin_connection(url: str):  # type: ignore[no-untyped-def]
    admin_url = make_url(url).set(database="mysql")
    return create_async_engine(
        admin_url.render_as_string(hide_password=False),
        isolation_level="AUTOCOMMIT",
    )


async def _create_database(url: str, name: str) -> None:
    engine = await _admin_connection(url)
    try:
        async with engine.connect() as connection:
            await connection.execute(
                text(
                    f"CREATE DATABASE IF NOT EXISTS `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"
                )
            )
    finally:
        await engine.dispose()


async def _drop_database(url: str, name: str) -> None:
    engine = await _admin_connection(url)
    try:
        async with engine.connect() as connection:
            await connection.execute(text(f"DROP DATABASE IF EXISTS `{name}`"))
    finally:
        await engine.dispose()


async def _ensure_test_orgs(url: str) -> tuple[UUID, UUID]:
    engine = create_async_engine(url)
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessionmaker() as session:
            admin = await session.scalar(select(AppUser).where(AppUser.email == DEV_USER_EMAIL))
            if admin is None:
                org_a = Organization(name="Test Org A", slug="test-org-a")
                session.add(org_a)
                await session.flush()
                admin = AppUser(
                    org_id=org_a.id,
                    email=DEV_USER_EMAIL,
                    name="Dev Admin",
                    role="admin",
                    is_active=True,
                )
                session.add(admin)
                await session.flush()
                org_a_id = org_a.id
            else:
                org_a_id = admin.org_id

            org_b = await session.scalar(select(Organization).where(Organization.slug == "test-org-b"))
            if org_b is None:
                org_b = Organization(name="Test Org B", slug="test-org-b")
                session.add(org_b)
                await session.flush()
            other = await session.scalar(select(AppUser).where(AppUser.email == "other@agridrone.local"))
            if other is None:
                session.add(
                    AppUser(
                        org_id=org_b.id,
                        email="other@agridrone.local",
                        name="Other User",
                        role="admin",
                        is_active=True,
                    )
                )
            await session.commit()
            return org_a_id, org_b.id
    finally:
        await engine.dispose()


async def _snapshot_farm_ids(url: str, org_id: UUID) -> set[UUID]:
    engine = create_async_engine(url)
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessionmaker() as session:
            return set(await session.scalars(select(Farm.id).where(Farm.org_id == org_id)))
    finally:
        await engine.dispose()


async def _cleanup_test_data(url: str, org_a_id: UUID, org_b_id: UUID, keep_farm_ids: set[UUID]) -> None:
    from sqlalchemy import delete

    engine = create_async_engine(url)
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessionmaker() as session:
            if keep_farm_ids:
                await session.execute(
                    delete(Farm).where(Farm.org_id == org_a_id, Farm.id.notin_(keep_farm_ids))
                )
            else:
                await session.execute(delete(Farm).where(Farm.org_id == org_a_id))
            await session.execute(delete(Organization).where(Organization.id == org_b_id))
            await session.commit()
    finally:
        await engine.dispose()


@pytest.fixture(scope="session")
def test_database() -> Iterator[TestDatabase]:
    explicit = _explicit_test_url()
    base = _base_url()
    if explicit:
        name = _database_name(base)
        database_url = _with_database(base, name)
        asyncio.run(_drop_database(base, name))
        asyncio.run(_create_database(base, name))
        owns_database = True
    else:
        database_url = Settings().sqlalchemy_database_url
        name = make_url(database_url).database or "Agridrone"
        owns_database = False

    command.upgrade(_alembic_config(database_url), "head")
    org_a_id, org_b_id = asyncio.run(_ensure_test_orgs(database_url))
    keep_farm_ids = asyncio.run(_snapshot_farm_ids(database_url, org_a_id))
    try:
        yield TestDatabase(
            url=database_url,
            name=name,
            org_a_id=org_a_id,
            org_b_id=org_b_id,
        )
    finally:
        if owns_database:
            asyncio.run(_drop_database(base, name))
        else:
            asyncio.run(_cleanup_test_data(database_url, org_a_id, org_b_id, keep_farm_ids))


@pytest.fixture
def test_settings(test_database: TestDatabase, tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        database_url_override=test_database.url,
        data_dir=tmp_path / "data",
        storage_dir=tmp_path / "data" / "store",
        redis_url="redis://127.0.0.1:1/0",
        cors_origins=["http://localhost:5173"],
    )


@pytest.fixture
def client(test_settings: Settings) -> Iterator[TestClient]:
    app = create_app(test_settings)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def auth_headers() -> dict[str, str]:
    return {"Authorization": "Bearer dev-token"}


@pytest.fixture(scope="session")
def migration_database_url() -> Iterator[tuple[str, str]]:
    base = os.environ.get("TEST_MIGRATION_DATABASE_URL")
    if not base:
        pytest.skip("TEST_MIGRATION_DATABASE_URL is not configured")
    name = _database_name(base, "_migrations")
    url = _with_database(base, name)
    asyncio.run(_drop_database(base, name))
    asyncio.run(_create_database(base, name))
    try:
        yield base, url
    finally:
        asyncio.run(_drop_database(base, name))

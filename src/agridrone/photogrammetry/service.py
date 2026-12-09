"""Persistence and orchestration around the photogrammetry engines."""

from __future__ import annotations

import asyncio
import logging
import tempfile
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agridrone.core.config import Settings
from agridrone.core.errors import NotFoundError
from agridrone.db.models import Farm, Flight, MediaAsset, Organization, Orthomosaic, Parcel
from agridrone.photogrammetry.mock import MockEngine
from agridrone.photogrammetry.nodeodm import NodeOdmEngine
from agridrone.photogrammetry.scenes import resolve_scene_dir
from agridrone.photogrammetry.types import (
    OdmOptions,
    PhotogrammetryEngine,
    PhotogrammetryError,
    PhotogrammetryResult,
)
from agridrone.storage.filestore import LocalFileStore
from agridrone.storage.keys import ortho_key

logger = logging.getLogger(__name__)


async def _load_bundle(session: AsyncSession, flight_id: UUID) -> tuple[Flight, Parcel, Organization]:
    row = (
        await session.execute(
            select(Flight, Parcel, Organization)
            .join(Parcel, Flight.parcel_id == Parcel.id)
            .join(Farm, Parcel.farm_id == Farm.id)
            .join(Organization, Farm.org_id == Organization.id)
            .where(Flight.id == flight_id)
        )
    ).first()
    if row is None:
        raise NotFoundError("Flight not found")
    return row[0], row[1], row[2]


async def _image_paths(session: AsyncSession, store: LocalFileStore, flight_id: UUID) -> list[Path]:
    rows = (
        await session.scalars(
            select(MediaAsset)
            .where(
                MediaAsset.flight_id == flight_id,
                MediaAsset.media_type == "photo",
                MediaAsset.status == "ready",
            )
            .order_by(MediaAsset.filename)
        )
    ).all()
    paths: list[Path] = []
    for row in rows:
        path = store.path(row.key)
        if path.is_file():
            paths.append(path)
    return paths


def _bounds_from_footprint(footprint: dict[str, Any] | None) -> dict[str, float] | None:
    if not footprint:
        return None
    from shapely.geometry import shape

    try:
        min_lon, min_lat, max_lon, max_lat = shape(footprint).bounds
    except Exception:
        return None
    return {
        "min_lon": float(min_lon),
        "min_lat": float(min_lat),
        "max_lon": float(max_lon),
        "max_lat": float(max_lat),
    }


async def _store_results(
    session: AsyncSession,
    store: LocalFileStore,
    *,
    flight: Flight,
    parcel: Parcel,
    organization: Organization,
    row: Orthomosaic,
    result: PhotogrammetryResult,
) -> None:
    ortho_storage_key = ortho_key(organization.id, parcel.id, flight.id, "orthophoto.cog.tif")
    await asyncio.to_thread(store.copy_file, ortho_storage_key, result.ortho_path)
    row.ortho_key = ortho_storage_key

    if result.dsm_path is not None:
        dsm_storage_key = ortho_key(organization.id, parcel.id, flight.id, "dsm.cog.tif")
        await asyncio.to_thread(store.copy_file, dsm_storage_key, result.dsm_path)
        row.dsm_key = dsm_storage_key
    if result.dtm_path is not None:
        dtm_storage_key = ortho_key(organization.id, parcel.id, flight.id, "dtm.cog.tif")
        await asyncio.to_thread(store.copy_file, dtm_storage_key, result.dtm_path)
        row.dtm_key = dtm_storage_key

    row.crs = result.crs
    row.gsd_cm = result.gsd_cm
    row.footprint = result.footprint
    row.bounds = _bounds_from_footprint(result.footprint)
    row.report = result.report
    row.error_message = None
    row.status = "succeeded"
    flight.status = "succeeded"
    await session.commit()
    await session.refresh(row)


async def process_flight(
    session: AsyncSession,
    store: LocalFileStore,
    settings: Settings,
    flight_id: UUID,
    *,
    engine: PhotogrammetryEngine | None = None,
    options: OdmOptions | None = None,
    force: bool = False,
) -> Orthomosaic:
    """Run photogrammetry for a flight and persist the quality metadata.

    Predictable engine failures are recorded as ``failed`` with a useful
    ``error_message``; they do not escape as unhandled exceptions.
    """
    flight, parcel, organization = await _load_bundle(session, flight_id)
    row = await session.scalar(select(Orthomosaic).where(Orthomosaic.flight_id == flight_id))
    if row is not None and row.status == "succeeded" and not force:
        return row
    if row is None:
        row = Orthomosaic(flight_id=flight_id, status="pending")
        session.add(row)
    row.status = "processing"
    row.error_message = None
    flight.status = "processing"
    await session.commit()

    try:
        images = await _image_paths(session, store, flight_id)
        if engine is None:
            if settings.photogrammetry_mode == "mock":
                scene_dir = resolve_scene_dir(flight.notes, settings.data_dir / "synthetic")
                engine = MockEngine(scene_dir)
            else:
                engine = NodeOdmEngine(settings.nodeodm_url)
        resolved_options = options or OdmOptions()
        with tempfile.TemporaryDirectory(prefix="agridrone-photo-") as temporary:
            result = await asyncio.to_thread(
                engine.process,
                flight.id,
                images,
                None,
                resolved_options,
                Path(temporary),
            )
            await _store_results(
                session,
                store,
                flight=flight,
                parcel=parcel,
                organization=organization,
                row=row,
                result=result,
            )
        return row
    except Exception as exc:
        message = str(exc) or exc.__class__.__name__
        logger.warning("Photogrammetry failed for flight %s: %s", flight_id, message)
        row.status = "failed"
        row.error_message = message[:2000]
        flight.status = "failed"
        await session.commit()
        await session.refresh(row)
        if not isinstance(exc, PhotogrammetryError):
            logger.exception("Unexpected photogrammetry error for flight %s", flight_id)
        return row

"""Persistence-side media ingestion (DB + local FileStore)."""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agridrone.core.errors import NotFoundError
from agridrone.core.ids import uuid7
from agridrone.db.models import Flight, MediaAsset, Organization, Parcel
from agridrone.ingest.association import point_inside_parcel
from agridrone.ingest.exif import read_photo_exif
from agridrone.ingest.media import validate_media_filename
from agridrone.ingest.quality import blur_score, is_blurry
from agridrone.ingest.thumbnails import make_thumbnail, make_video_thumbnail
from agridrone.ingest.video import probe_video
from agridrone.storage.filestore import LocalFileStore
from agridrone.storage.keys import media_key, thumbnail_key, upload_key


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _localize_capture_time(value: datetime | None, timezone_name: str) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(UTC)
    try:
        timezone = ZoneInfo(timezone_name)
    except Exception:
        timezone = ZoneInfo("Europe/Bucharest")
    return value.replace(tzinfo=timezone).astimezone(UTC)


async def ingest_stored_media(
    session: AsyncSession,
    store: LocalFileStore,
    *,
    flight: Flight,
    parcel: Parcel,
    organization: Organization,
    key: str,
    filename: str,
    media_type: str,
) -> tuple[MediaAsset, bool]:
    """Extract metadata, deduplicate and create a media_asset row.

    Returns ``(asset, created)``. When the same content already exists for the
    flight, the existing asset is returned and ``created`` is false.
    """
    path = store.path(key)
    if not path.is_file():
        raise NotFoundError(f"Media file not found: {key}")
    sha256 = await asyncio.to_thread(_sha256_file, path)
    existing = await session.scalar(
        select(MediaAsset).where(MediaAsset.flight_id == flight.id, MediaAsset.sha256 == sha256)
    )
    if existing is not None:
        return existing, False

    media_id = uuid7()
    warnings: list[str] = []
    captured_at: datetime | None = None
    latitude: float | None = None
    longitude: float | None = None
    altitude_m: float | None = None
    camera_make: str | None = None
    camera_model: str | None = None
    quality: float | None = None
    blurry = False

    if media_type == "photo":
        exif = await asyncio.to_thread(read_photo_exif, path)
        captured_at = _localize_capture_time(exif.captured_at, organization.timezone)
        latitude = exif.latitude
        longitude = exif.longitude
        altitude_m = exif.altitude_m
        camera_make = exif.make
        camera_model = exif.model
        quality = await asyncio.to_thread(blur_score, path)
        blurry = is_blurry(quality)
        if blurry:
            warnings.append("blurry")
    else:
        metadata = await asyncio.to_thread(probe_video, path)
        if metadata is None:
            warnings.append("video_probe_failed")
        else:
            captured_at = _localize_capture_time(metadata.captured_at, organization.timezone)
            if metadata.width is None or metadata.height is None:
                warnings.append("video_dimensions_unknown")

    if captured_at is None:
        warnings.append("missing_capture_time")
    if latitude is None or longitude is None:
        warnings.append("missing_gps")
    elif not point_inside_parcel(latitude=latitude, longitude=longitude, parcel_geojson=parcel.geom):
        warnings.append("outside_parcel")

    thumb_key: str | None = None
    if media_type == "photo":
        thumb_key = thumbnail_key(organization.id, parcel.id, flight.id, media_id)
        descriptor, temp_name = tempfile.mkstemp(suffix=".jpg")
        os.close(descriptor)
        temp_path = Path(temp_name)
        try:
            await asyncio.to_thread(make_thumbnail, path, temp_path)
            store.write_atomic(thumb_key, temp_path.read_bytes())
        finally:
            temp_path.unlink(missing_ok=True)
    else:
        thumb_key = thumbnail_key(organization.id, parcel.id, flight.id, media_id)
        descriptor, temp_name = tempfile.mkstemp(suffix=".jpg")
        os.close(descriptor)
        temp_path = Path(temp_name)
        try:
            created = await asyncio.to_thread(make_video_thumbnail, path, temp_path)
            if created:
                store.write_atomic(thumb_key, temp_path.read_bytes())
            else:
                warnings.append("thumbnail_unavailable")
                thumb_key = None
        finally:
            temp_path.unlink(missing_ok=True)

    asset = MediaAsset(
        id=media_id,
        flight_id=flight.id,
        key=key,
        filename=filename,
        sha256=sha256,
        size_bytes=path.stat().st_size,
        media_type=media_type,
        captured_at=captured_at,
        latitude=latitude,
        longitude=longitude,
        altitude_m=altitude_m,
        camera_make=camera_make,
        camera_model=camera_model,
        thumbnail_key=thumb_key,
        warnings=warnings or None,
        quality_score=quality,
        is_blurry=blurry,
        status="ready",
    )
    session.add(asset)
    await session.commit()
    await session.refresh(asset)
    return asset, True


async def ingest_local_file(
    session: AsyncSession,
    store: LocalFileStore,
    *,
    flight: Flight,
    parcel: Parcel,
    organization: Organization,
    source: Path,
) -> tuple[MediaAsset, bool]:
    """Copy a local file into storage and ingest it (CLI fallback)."""
    filename, media_type = validate_media_filename(source.name)
    upload_id = uuid7()
    temporary_key = upload_key(str(upload_id))
    temporary_path = store.path(temporary_key)
    temporary_path.parent.mkdir(parents=True, exist_ok=True)
    await asyncio.to_thread(shutil.copyfile, source, temporary_path)
    target_key = media_key(organization.id, parcel.id, flight.id, filename, media_type)
    if store.exists(target_key):
        directory, name = target_key.rsplit("/", 1)
        target_key = f"{directory}/{upload_id}_{name}"
    store.move(temporary_key, target_key)
    try:
        asset, created = await ingest_stored_media(
            session,
            store,
            flight=flight,
            parcel=parcel,
            organization=organization,
            key=target_key,
            filename=filename,
            media_type=media_type,
        )
    except Exception:
        store.delete(target_key)
        raise
    if not created:
        store.delete(target_key)
    return asset, created

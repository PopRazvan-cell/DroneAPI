"""Media upload-session, listing, signed files and capture summary."""

from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agridrone.api.deps import CurrentUserDep, DbDep, FileStoreDep, SettingsDep
from agridrone.api.v1.schemas import (
    CaptureSummaryOut,
    MediaOut,
    Page,
    UploadSessionOut,
)
from agridrone.core.errors import ForbiddenError, InvalidInputError, NotFoundError
from agridrone.db.models import Farm, Flight, MediaAsset, MediaRejection, Organization, Parcel
from agridrone.geo.parcels import parse_bbox_query
from agridrone.ingest.capture import MediaRecord, capture_summary
from agridrone.storage.tokens import UploadTokenSigner

router = APIRouter(tags=["media"])
_SIGNED_URL_TTL = 900


async def _flight_bundle(db: DbDep, flight_id: UUID, org_id: UUID) -> tuple[Flight, Parcel, Organization]:
    row = (
        await db.execute(
            select(Flight, Parcel, Organization)
            .join(Parcel, Flight.parcel_id == Parcel.id)
            .join(Farm, Parcel.farm_id == Farm.id)
            .join(Organization, Farm.org_id == Organization.id)
            .where(Flight.id == flight_id, Organization.id == org_id)
        )
    ).first()
    if row is None:
        raise NotFoundError("Flight not found")
    return row[0], row[1], row[2]


def _media_out(asset: MediaAsset, store: FileStoreDep) -> MediaOut:
    return MediaOut(
        id=asset.id,
        flight_id=asset.flight_id,
        filename=asset.filename,
        media_type=asset.media_type,
        captured_at=asset.captured_at,
        latitude=asset.latitude,
        longitude=asset.longitude,
        altitude_m=asset.altitude_m,
        camera_make=asset.camera_make,
        camera_model=asset.camera_model,
        quality_score=asset.quality_score,
        is_blurry=asset.is_blurry,
        status=asset.status,
        warnings=asset.warnings,
        size_bytes=asset.size_bytes,
        sha256=asset.sha256,
        file_url=store.signed_url(f"media/{asset.id}", _SIGNED_URL_TTL),
        thumbnail_url=(
            store.signed_url(f"media/{asset.id}/thumbnail", _SIGNED_URL_TTL) if asset.thumbnail_key else None
        ),
    )


@router.post("/flights/{flight_id}/upload-session", response_model=UploadSessionOut)
async def create_upload_session(
    flight_id: UUID,
    db: DbDep,
    settings: SettingsDep,
    current_user: CurrentUserDep,
) -> UploadSessionOut:
    await _flight_bundle(db, flight_id, current_user.org_id)
    signer = UploadTokenSigner(settings.secret_key.get_secret_value())
    token = signer.issue(
        org_id=current_user.org_id,
        flight_id=flight_id,
        ttl_seconds=settings.upload_token_ttl_minutes * 60,
    )
    return UploadSessionOut(
        tus_endpoint=settings.tus_url,
        upload_token=token,
        max_file_size=settings.max_upload_size_mb * 1024 * 1024,
    )


@router.get("/flights/{flight_id}/media", response_model=Page[MediaOut])
async def list_media(
    flight_id: UUID,
    db: DbDep,
    store: FileStoreDep,
    current_user: CurrentUserDep,
    media_type: Annotated[str | None, Query(alias="type")] = None,
    bbox: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[MediaOut]:
    await _flight_bundle(db, flight_id, current_user.org_id)
    conditions = [MediaAsset.flight_id == flight_id]
    if media_type is not None:
        if media_type not in {"photo", "video"}:
            raise InvalidInputError("type must be photo or video")
        conditions.append(MediaAsset.media_type == media_type)
    if bbox is not None:
        min_lon, min_lat, max_lon, max_lat = parse_bbox_query(bbox)
        conditions.extend(
            [
                MediaAsset.longitude >= min_lon,
                MediaAsset.longitude <= max_lon,
                MediaAsset.latitude >= min_lat,
                MediaAsset.latitude <= max_lat,
            ]
        )
    total = await db.scalar(select(func.count()).select_from(MediaAsset).where(*conditions))
    rows = (
        await db.scalars(
            select(MediaAsset)
            .where(*conditions)
            .order_by(MediaAsset.captured_at, MediaAsset.filename)
            .offset(offset)
            .limit(limit)
        )
    ).all()
    return Page(items=[_media_out(row, store) for row in rows], total=int(total or 0))


@router.get("/media/{media_id}", response_model=MediaOut)
async def get_media(
    media_id: UUID,
    db: DbDep,
    store: FileStoreDep,
    current_user: CurrentUserDep,
) -> MediaOut:
    asset = await db.scalar(
        select(MediaAsset)
        .join(Flight, MediaAsset.flight_id == Flight.id)
        .join(Parcel, Flight.parcel_id == Parcel.id)
        .join(Farm, Parcel.farm_id == Farm.id)
        .where(MediaAsset.id == media_id, Farm.org_id == current_user.org_id)
    )
    if asset is None:
        raise NotFoundError("Media not found")
    return _media_out(asset, store)


@router.get("/flights/{flight_id}/capture-summary", response_model=CaptureSummaryOut)
async def get_capture_summary(
    flight_id: UUID,
    db: DbDep,
    current_user: CurrentUserDep,
) -> CaptureSummaryOut:
    _, parcel, _ = await _flight_bundle(db, flight_id, current_user.org_id)
    assets = (
        await db.scalars(
            select(MediaAsset).where(MediaAsset.flight_id == flight_id).order_by(MediaAsset.captured_at)
        )
    ).all()
    records = [
        MediaRecord(
            captured_at=asset.captured_at,
            latitude=asset.latitude,
            longitude=asset.longitude,
            altitude_m=asset.altitude_m,
            media_type=asset.media_type,
            warnings=tuple(asset.warnings or []),
            filename=asset.filename,
        )
        for asset in assets
    ]
    rejections = (
        await db.scalars(
            select(MediaRejection)
            .where(MediaRejection.flight_id == flight_id)
            .order_by(MediaRejection.created_at)
        )
    ).all()
    records.extend(
        MediaRecord(
            captured_at=None,
            latitude=None,
            longitude=None,
            altitude_m=None,
            media_type="unknown",
            accepted=False,
            rejection_reason=rejection.reason,
            filename=rejection.filename,
        )
        for rejection in rejections
    )
    summary = capture_summary(records, parcel.geom)
    return CaptureSummaryOut(**summary)


async def _media_asset(db: AsyncSession, media_id: UUID) -> MediaAsset:
    asset = await db.scalar(select(MediaAsset).where(MediaAsset.id == media_id))
    if asset is None:
        raise NotFoundError("Media not found")
    return asset


def _file_response(path: Path, request: Request) -> Response:
    stat = path.stat()
    etag = f'"{stat.st_mtime_ns}-{stat.st_size}"'
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag})
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return FileResponse(
        path,
        media_type=media_type,
        headers={
            "Cache-Control": "private, max-age=300",
            "ETag": etag,
            "Accept-Ranges": "bytes",
        },
    )


@router.get("/files/media/{media_id}")
async def serve_media_file(
    media_id: UUID,
    exp: int,
    sig: str,
    db: DbDep,
    store: FileStoreDep,
    request: Request,
) -> Response:
    resource = f"media/{media_id}"
    if not store.verify_signed_url(resource, exp, sig):
        raise ForbiddenError("Invalid or expired file URL")
    asset = await _media_asset(db, media_id)
    if not store.exists(asset.key):
        raise NotFoundError("File not found")
    return _file_response(store.path(asset.key), request)


@router.get("/files/media/{media_id}/thumbnail")
async def serve_media_thumbnail(
    media_id: UUID,
    exp: int,
    sig: str,
    db: DbDep,
    store: FileStoreDep,
    request: Request,
) -> Response:
    resource = f"media/{media_id}/thumbnail"
    if not store.verify_signed_url(resource, exp, sig):
        raise ForbiddenError("Invalid or expired file URL")
    asset = await _media_asset(db, media_id)
    if not asset.thumbnail_key or not store.exists(asset.thumbnail_key):
        raise NotFoundError("Thumbnail not found")
    return _file_response(store.path(asset.thumbnail_key), request)


@router.get("/files/{key:path}")
async def serve_signed_file(
    key: str,
    exp: int,
    sig: str,
    store: FileStoreDep,
    request: Request,
) -> Response:
    if not store.verify_signed_url(key, exp, sig):
        raise ForbiddenError("Invalid or expired file URL")
    if not store.exists(key):
        raise NotFoundError("File not found")
    return _file_response(store.path(key), request)

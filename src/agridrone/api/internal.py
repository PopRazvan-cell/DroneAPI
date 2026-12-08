"""tusd HTTP hooks (internal Docker-network endpoint)."""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import select

from agridrone.api.deps import DbDep, FileStoreDep, SettingsDep
from agridrone.core.errors import NotFoundError
from agridrone.core.ids import uuid7
from agridrone.db.models import Farm, Flight, MediaRejection, Organization, Parcel
from agridrone.ingest.media import validate_media_filename
from agridrone.ingest.service import ingest_stored_media
from agridrone.storage.keys import media_key, upload_key
from agridrone.storage.tokens import InvalidUploadToken, UploadTokenSigner

logger = logging.getLogger(__name__)
router = APIRouter(tags=["internal"])


def _accept() -> JSONResponse:
    # Leave the response untouched so tusd keeps its protocol status
    # (201 Created for create, 204 No Content for PATCH).
    return JSONResponse({})


def _reject(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse(
        {
            "HTTPResponse": {
                "StatusCode": status,
                "Body": message,
                "Header": {"Content-Type": "text/plain; charset=utf-8"},
            },
            "RejectUpload": True,
        }
    )


def _get(mapping: dict[str, Any], name: str) -> Any:
    if name in mapping:
        return mapping[name]
    for key, value in mapping.items():
        if key.lower() == name.lower():
            return value
    return None


async def _record_rejection(db: DbDep, flight_id: UUID, filename: str, reason: str, size: int | None) -> None:
    try:
        db.add(
            MediaRejection(
                id=uuid7(),
                flight_id=flight_id,
                filename=filename or "(missing filename)",
                reason=reason,
                size_bytes=size,
            )
        )
        await db.commit()
    except Exception:
        await db.rollback()
        logger.exception("Could not record media rejection for flight %s", flight_id)


async def _load_flight(
    db: DbDep, flight_id: UUID, org_id: UUID
) -> tuple[Flight, Parcel, Organization] | None:
    row = (
        await db.execute(
            select(Flight, Parcel, Organization)
            .join(Parcel, Flight.parcel_id == Parcel.id)
            .join(Farm, Parcel.farm_id == Farm.id)
            .join(Organization, Farm.org_id == Organization.id)
            .where(Flight.id == flight_id, Organization.id == org_id)
        )
    ).first()
    return (row[0], row[1], row[2]) if row else None


@router.post("/internal/tus-hooks")
async def tus_hooks(
    payload: dict[str, Any],
    db: DbDep,
    store: FileStoreDep,
    settings: SettingsDep,
) -> JSONResponse:
    hook_type = str(_get(payload, "Type") or _get(payload, "type") or "")
    event = _get(payload, "Event") or _get(payload, "event") or {}
    upload = _get(event, "Upload") or _get(event, "upload") or {}
    metadata = _get(upload, "MetaData") or _get(upload, "metadata") or {}
    if not isinstance(metadata, dict):
        metadata = {}

    token = str(_get(metadata, "upload_token") or "")
    flight_value = str(_get(metadata, "flight_id") or "")
    filename_value = str(_get(metadata, "filename") or "")
    signer = UploadTokenSigner(settings.secret_key.get_secret_value())
    try:
        claims = signer.verify(token)
    except InvalidUploadToken as exc:
        logger.warning("Rejected tus upload: %s", exc)
        return _reject("Invalid or expired upload token", 403)

    if not flight_value:
        return _reject("Missing flight_id metadata")
    try:
        flight_id = UUID(flight_value)
    except ValueError:
        return _reject("Invalid flight_id metadata")
    if flight_id != claims.flight_id:
        return _reject("flight_id does not match upload token", 403)
    bundle = await _load_flight(db, flight_id, claims.org_id)
    if bundle is None:
        return _reject("Flight not found", 404)
    flight, parcel, organization = bundle

    if hook_type == "pre-create":
        size = _get(upload, "Size") or _get(upload, "size")
        if size is None:
            return _reject("Deferred upload size is not supported", 411)
        try:
            size_int = int(size)
        except (TypeError, ValueError):
            await _record_rejection(db, flight.id, filename_value, "invalid upload size", None)
            return _reject("Invalid upload size")
        if size_int > settings.max_upload_size_mb * 1024 * 1024:
            await _record_rejection(db, flight.id, filename_value, "file exceeds max upload size", size_int)
            return _reject("File exceeds AGRIDRONE_MAX_UPLOAD_SIZE_MB", 413)
        if not filename_value:
            return _reject("Missing filename metadata")
        try:
            _, _ = validate_media_filename(filename_value)
        except Exception as exc:
            await _record_rejection(db, flight.id, filename_value, str(exc), size_int)
            return _reject(str(exc), 415)
        return _accept()

    if hook_type != "post-finish":
        return _accept()

    upload_id = _get(upload, "ID") or _get(upload, "id")
    if not upload_id:
        return _reject("Missing upload id")
    size = _get(upload, "Size") or _get(upload, "size")
    try:
        if size is None or int(size) > settings.max_upload_size_mb * 1024 * 1024:
            return _reject("File exceeds AGRIDRONE_MAX_UPLOAD_SIZE_MB", 413)
    except (TypeError, ValueError):
        return _reject("Invalid upload size")
    try:
        safe_name, media_type = validate_media_filename(filename_value)
    except Exception as exc:
        return _reject(str(exc), 415)

    source_key = upload_key(str(upload_id))
    target_key = media_key(organization.id, parcel.id, flight.id, safe_name, media_type)
    if store.exists(target_key):
        stem = target_key.rsplit("/", 1)
        target_key = f"{stem[0]}/{upload_id}_{stem[1]}"
    if not store.exists(source_key):
        logger.error("tus post-finish file missing: %s", source_key)
        return _reject("Uploaded file not found", 404)
    try:
        store.move(source_key, target_key)
        asset, created = await ingest_stored_media(
            db,
            store,
            flight=flight,
            parcel=parcel,
            organization=organization,
            key=target_key,
            filename=safe_name,
            media_type=media_type,
        )
        if not created:
            store.delete(target_key)
        logger.info("Ingested media %s from upload %s (created=%s)", asset.id, upload_id, created)
    except NotFoundError:
        return _reject("Uploaded file not found", 404)
    except Exception:
        logger.exception("Media ingest failed for upload %s", upload_id)
        return _reject("Media ingest failed", 500)
    return _accept()

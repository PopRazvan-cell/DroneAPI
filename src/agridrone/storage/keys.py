"""Storage keys from contracts §8."""

from __future__ import annotations

from pathlib import PurePosixPath

from agridrone.core.errors import InvalidInputError

PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".heic"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm", ".mkv", ".avi"}


def safe_filename(filename: str) -> str:
    name = PurePosixPath(filename.replace("\\", "/")).name
    if not name or name in {".", ".."} or "\x00" in name:
        raise InvalidInputError("Invalid filename")
    return name


def media_type_for_filename(filename: str) -> str | None:
    suffix = PurePosixPath(filename).suffix.lower()
    if suffix in PHOTO_EXTENSIONS:
        return "photo"
    if suffix in VIDEO_EXTENSIONS:
        return "video"
    return None


def upload_key(upload_id: str) -> str:
    return f"_uploads/{upload_id}"


def media_key(
    org_id: object,
    parcel_id: object,
    flight_id: object,
    filename: str,
    media_type: str,
) -> str:
    subdir = "video" if media_type == "video" else "raw"
    return f"{org_id}/parcels/{parcel_id}/flights/{flight_id}/{subdir}/{safe_filename(filename)}"


def thumbnail_key(org_id: object, parcel_id: object, flight_id: object, media_id: object) -> str:
    return f"{org_id}/parcels/{parcel_id}/flights/{flight_id}/thumbs/{media_id}.jpg"


def ortho_key(org_id: object, parcel_id: object, flight_id: object, filename: str) -> str:
    """Return the contract key for an orthophoto, DSM or DTM."""
    return f"{org_id}/parcels/{parcel_id}/flights/{flight_id}/ortho/{safe_filename(filename)}"

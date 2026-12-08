"""Pure EXIF and video metadata readers."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import piexif


@dataclass(frozen=True, slots=True)
class PhotoExif:
    captured_at: datetime | None = None
    latitude: float | None = None
    longitude: float | None = None
    altitude_m: float | None = None
    make: str | None = None
    model: str | None = None
    focal_length_mm: float | None = None


def _rational(value: Any) -> float | None:
    if isinstance(value, (tuple, list)) and len(value) == 2:
        denominator = float(value[1])
        return float(value[0]) / denominator if denominator else None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _dms_to_degrees(value: Any, ref: bytes | None) -> float | None:
    if not isinstance(value, (tuple, list)) or len(value) != 3:
        return None
    degrees = _rational(value[0])
    minutes = _rational(value[1])
    seconds = _rational(value[2])
    if degrees is None or minutes is None or seconds is None:
        return None
    result = degrees + minutes / 60.0 + seconds / 3600.0
    if ref in {b"S", b"W"}:
        result = -result
    return result


_XMP_ALTITUDE_ATTRIBUTE = re.compile(rb"drone-dji:RelativeAltitude\s*=\s*[\"']([+-]?\d+(?:\.\d+)?)[\"']")
_XMP_ALTITUDE_ELEMENT = re.compile(
    rb"<drone-dji:RelativeAltitude>\s*([+-]?\d+(?:\.\d+)?)\s*</drone-dji:RelativeAltitude>"
)


def read_xmp_relative_altitude(path: Path) -> float | None:
    """Read DJI's XMP RelativeAltitude, which is often absent from EXIF."""
    try:
        payload = path.read_bytes()[: 8 * 1024 * 1024]
    except OSError:
        return None
    for pattern in (_XMP_ALTITUDE_ATTRIBUTE, _XMP_ALTITUDE_ELEMENT):
        match = pattern.search(payload)
        if match is not None:
            try:
                return float(match.group(1))
            except ValueError:
                continue
    return None


def read_photo_exif(path: Path) -> PhotoExif:
    try:
        exif = piexif.load(str(path))
    except Exception:
        exif = {}
    zeroth = exif.get("0th", {})
    exif_ifd = exif.get("Exif", {})
    gps = exif.get("GPS", {})

    captured_at: datetime | None = None
    raw_date = exif_ifd.get(piexif.ExifIFD.DateTimeOriginal) or zeroth.get(piexif.ImageIFD.DateTime)
    if isinstance(raw_date, bytes):
        try:
            captured_at = datetime.strptime(raw_date.decode("ascii"), "%Y:%m:%d %H:%M:%S")
        except ValueError:
            captured_at = None

    latitude = _dms_to_degrees(gps.get(piexif.GPSIFD.GPSLatitude), gps.get(piexif.GPSIFD.GPSLatitudeRef))
    longitude = _dms_to_degrees(gps.get(piexif.GPSIFD.GPSLongitude), gps.get(piexif.GPSIFD.GPSLongitudeRef))
    altitude = _rational(gps.get(piexif.GPSIFD.GPSAltitude))
    if altitude is not None and gps.get(piexif.GPSIFD.GPSAltitudeRef) == 1:
        altitude = -altitude
    if altitude is None:
        altitude = read_xmp_relative_altitude(path)

    def _text(value: Any) -> str | None:
        if isinstance(value, bytes):
            return value.decode("utf-8", errors="replace").strip("\x00") or None
        if isinstance(value, str):
            return value or None
        return None

    return PhotoExif(
        captured_at=captured_at,
        latitude=latitude,
        longitude=longitude,
        altitude_m=altitude,
        make=_text(zeroth.get(piexif.ImageIFD.Make)),
        model=_text(zeroth.get(piexif.ImageIFD.Model)),
        focal_length_mm=_rational(exif_ifd.get(piexif.ExifIFD.FocalLength)),
    )

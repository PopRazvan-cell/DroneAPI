"""Mock photos must contain readable GPS and camera EXIF."""

from __future__ import annotations

from pathlib import Path

import piexif
import pytest

from agridrone.mock.photos import generate_photos
from agridrone.mock.synthetic.scene import generate_scene


def _rational(value: tuple[int, int]) -> float:
    return value[0] / value[1]


def _dms_to_degrees(value: tuple[tuple[int, int], ...], ref: bytes) -> float:
    degrees = _rational(value[0])
    minutes = _rational(value[1])
    seconds = _rational(value[2])
    result = degrees + minutes / 60.0 + seconds / 3600.0
    return -result if ref in {b"S", b"W"} else result


def test_photos_have_exif_gps(tmp_path: Path) -> None:
    scene = generate_scene("tiny", 5, tmp_path / "scene", overwrite=True)
    result = generate_photos(scene.out_dir, max_photos=2, altitude_m=80.0)

    assert result.count == 1
    photos = sorted(result.out_dir.glob("*.jpg"))
    assert len(photos) == 1

    exif = piexif.load(str(photos[0]))
    gps = exif["GPS"]
    assert gps[piexif.GPSIFD.GPSLatitudeRef] in {b"N", b"S"}
    assert gps[piexif.GPSIFD.GPSLongitudeRef] in {b"E", b"W"}
    latitude = _dms_to_degrees(gps[piexif.GPSIFD.GPSLatitude], gps[piexif.GPSIFD.GPSLatitudeRef])
    longitude = _dms_to_degrees(gps[piexif.GPSIFD.GPSLongitude], gps[piexif.GPSIFD.GPSLongitudeRef])
    assert 44.0 < latitude < 45.0
    assert 26.0 < longitude < 28.0
    assert _rational(gps[piexif.GPSIFD.GPSAltitude]) == 80.0

    zeroth = exif["0th"]
    assert zeroth[piexif.ImageIFD.Make] == b"DJI"
    assert zeroth[piexif.ImageIFD.Model] == b"FC7303"
    assert exif["Exif"][piexif.ExifIFD.DateTimeOriginal]
    assert exif["Exif"][piexif.ExifIFD.FocalLength] == (449, 100)


def test_photos_from_plan_use_real_mission_points(tmp_path: Path) -> None:
    import json

    from agridrone.mission.grid import plan_grid
    from agridrone.mock.photos import generate_photos_from_plan

    scene = generate_scene("tiny", 6, tmp_path / "scene", overwrite=True)
    parcel_payload = json.loads(scene.files["parcel"].read_text(encoding="utf-8"))
    plan = plan_grid(
        parcel_payload["features"][0]["geometry"],
        {"altitude_m": 50.0, "front_overlap": 0.70, "side_overlap": 0.75},
        parcel_id="tiny-parcel",
        name="Tiny plan",
    )
    payload = plan.signed_payload(mission_id="00000000-0000-0000-0000-000000000001")
    plan_path = tmp_path / "mission.json"
    plan_path.write_text(json.dumps(payload), encoding="utf-8")

    result = generate_photos_from_plan(scene.out_dir, plan_path, max_photos=1)
    assert result.count == 1
    photos = sorted(result.out_dir.glob("*.jpg"))
    assert len(photos) == 1
    exif = piexif.load(str(photos[0]))
    gps = exif["GPS"]
    latitude = _dms_to_degrees(gps[piexif.GPSIFD.GPSLatitude], gps[piexif.GPSIFD.GPSLatitudeRef])
    longitude = _dms_to_degrees(gps[piexif.GPSIFD.GPSLongitude], gps[piexif.GPSIFD.GPSLongitudeRef])
    first = payload["photo_points"][0]
    assert latitude == pytest.approx(first["lat"], abs=1e-4)
    assert longitude == pytest.approx(first["lon"], abs=1e-4)
    assert _rational(gps[piexif.GPSIFD.GPSAltitude]) == pytest.approx(50.0, abs=0.01)

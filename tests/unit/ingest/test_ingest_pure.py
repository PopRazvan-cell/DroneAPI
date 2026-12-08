"""Unit tests for pure ingest helpers (step 04)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from pyproj import Transformer

from agridrone.core.errors import InvalidInputError
from agridrone.ingest.association import point_inside_parcel
from agridrone.ingest.capture import MediaRecord, capture_summary
from agridrone.ingest.exif import read_photo_exif, read_xmp_relative_altitude
from agridrone.ingest.media import validate_media_filename
from agridrone.ingest.quality import blur_score, is_blurry
from agridrone.mock.photos import generate_photos
from agridrone.mock.synthetic.scene import generate_scene


def test_mock_photo_exif_roundtrip(tmp_path: Path) -> None:
    scene = generate_scene("tiny", 11, tmp_path / "scene", overwrite=True)
    photos = generate_photos(scene.out_dir, max_photos=1)
    photo = next(photos.out_dir.glob("*.jpg"))

    exif = read_photo_exif(photo)
    assert exif.captured_at == datetime(2026, 6, 15, 10, 0, 0)
    assert exif.latitude is not None and 44.0 < exif.latitude < 45.0
    assert exif.longitude is not None and 26.0 < exif.longitude < 28.0
    assert exif.altitude_m == pytest.approx(80.0)
    assert exif.make == "DJI"
    assert exif.model == "FC7303"
    assert exif.focal_length_mm == pytest.approx(4.49)


def test_xmp_relative_altitude_fallback(tmp_path: Path) -> None:
    photo = tmp_path / "xmp.jpg"
    photo.write_bytes(b"jpeg" + b'drone-dji:RelativeAltitude="+42.50"' + b"trailer")
    assert read_xmp_relative_altitude(photo) == pytest.approx(42.5)


def test_blur_score_separates_flat_and_sharp_images(tmp_path: Path) -> None:
    flat = np.full((256, 256), 127, dtype=np.uint8)
    Image.fromarray(flat).save(tmp_path / "flat.png")

    checker = (np.indices((256, 256)).sum(axis=0) // 8 % 2 * 255).astype(np.uint8)
    Image.fromarray(checker).save(tmp_path / "sharp.png")

    flat_score = blur_score(tmp_path / "flat.png")
    sharp_score = blur_score(tmp_path / "sharp.png")
    assert flat_score < sharp_score
    assert is_blurry(flat_score)
    assert not is_blurry(sharp_score)


def test_media_filename_validation() -> None:
    assert validate_media_filename("DJI_0001.JPG") == ("DJI_0001.JPG", "photo")
    assert validate_media_filename("movie.MP4") == ("movie.MP4", "video")
    with pytest.raises(InvalidInputError):
        validate_media_filename("notes.txt")


def _square_bbox() -> tuple[dict[str, object], Transformer]:
    to_utm = Transformer.from_crs(4326, 32635, always_xy=True)
    to_wgs = Transformer.from_crs(32635, 4326, always_xy=True)
    center_x, center_y = to_utm.transform(27.10, 44.55)
    corners = [
        (center_x - 100, center_y - 100),
        (center_x + 100, center_y - 100),
        (center_x + 100, center_y + 100),
        (center_x - 100, center_y + 100),
        (center_x - 100, center_y - 100),
    ]
    ring = [to_wgs.transform(x, y) for x, y in corners]
    return {"type": "Polygon", "coordinates": [ring]}, to_wgs


def test_point_inside_parcel_uses_metric_buffer() -> None:
    parcel, to_wgs = _square_bbox()
    to_utm = Transformer.from_crs(4326, 32635, always_xy=True)
    center_x, center_y = to_utm.transform(27.10, 44.55)
    outside_near = to_wgs.transform(center_x + 130, center_y)
    outside_far = to_wgs.transform(center_x + 250, center_y)
    assert point_inside_parcel(27.10, 44.55, parcel)
    assert point_inside_parcel(outside_near[0], outside_near[1], parcel)
    assert not point_inside_parcel(outside_far[0], outside_far[1], parcel)


def test_capture_summary_counts_and_coverage() -> None:
    parcel, _ = _square_bbox()
    first = (27.099, 44.549)
    second = (27.101, 44.549)
    third = (27.101, 44.551)
    fourth = (27.099, 44.551)
    records = [
        MediaRecord(
            captured_at=datetime(2026, 6, 15, 10, 0, tzinfo=UTC),
            latitude=first[1],
            longitude=first[0],
            altitude_m=80,
            media_type="photo",
        ),
        MediaRecord(
            captured_at=datetime(2026, 6, 15, 10, 1, tzinfo=UTC),
            latitude=second[1],
            longitude=second[0],
            altitude_m=90,
            media_type="photo",
            warnings=("blurry",),
        ),
        MediaRecord(
            captured_at=datetime(2026, 6, 15, 10, 2, tzinfo=UTC),
            latitude=third[1],
            longitude=third[0],
            altitude_m=100,
            media_type="photo",
        ),
        MediaRecord(
            captured_at=datetime(2026, 6, 15, 10, 3, tzinfo=UTC),
            latitude=fourth[1],
            longitude=fourth[0],
            altitude_m=100,
            media_type="video",
        ),
    ]
    summary = capture_summary(records, parcel)
    assert summary["media_count"] == 4
    assert summary["photo_count"] == 3
    assert summary["video_count"] == 1
    assert summary["avg_altitude_m"] == pytest.approx(92.5)
    assert summary["coverage_pct"] > 0
    assert summary["warning_counts"] == {"blurry": 1}

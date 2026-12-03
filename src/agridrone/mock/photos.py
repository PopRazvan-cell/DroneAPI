"""Generate mock drone photos with GPS EXIF from a synthetic scene."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import piexif
import rasterio
from PIL import Image
from rasterio.enums import Resampling
from rasterio.windows import from_bounds

from agridrone.mock.synthetic.georef import to_wgs84_point

IMAGE_WIDTH = 4000
IMAGE_HEIGHT = 3000
SENSOR_WIDTH_MM = 6.3
FOCAL_MM = 4.49


@dataclass(frozen=True, slots=True)
class PhotoResult:
    count: int
    out_dir: Path
    gsd_m: float


def _positions(low: float, high: float, footprint: float, step: float) -> list[float]:
    if high - low <= footprint:
        return [(low + high) / 2.0]
    count = max(2, int(np.ceil((high - low - footprint) / step)) + 1)
    return [float(value) for value in np.linspace(low + footprint / 2, high - footprint / 2, count)]


def _dms(value: float) -> tuple[tuple[int, int], tuple[int, int], tuple[int, int]]:
    value = abs(value)
    degrees = int(value)
    minutes_float = (value - degrees) * 60.0
    minutes = int(minutes_float)
    seconds = round((minutes_float - minutes) * 60.0 * 10_000.0)
    return (degrees, 1), (minutes, 1), (seconds, 10_000)


def _exif(latitude: float, longitude: float, altitude_m: float, timestamp: datetime) -> bytes:
    date_text = timestamp.strftime("%Y:%m:%d %H:%M:%S")
    exif: dict[str, object] = {
        "0th": {
            piexif.ImageIFD.Make: b"DJI",
            piexif.ImageIFD.Model: b"FC7303",
            piexif.ImageIFD.DateTime: date_text.encode("ascii"),
        },
        "Exif": {
            piexif.ExifIFD.DateTimeOriginal: date_text.encode("ascii"),
            piexif.ExifIFD.DateTimeDigitized: date_text.encode("ascii"),
            piexif.ExifIFD.FocalLength: (449, 100),
            piexif.ExifIFD.FocalLengthIn35mmFilm: 24,
        },
        "GPS": {
            piexif.GPSIFD.GPSVersionID: (2, 3, 0, 0),
            piexif.GPSIFD.GPSLatitudeRef: b"N" if latitude >= 0 else b"S",
            piexif.GPSIFD.GPSLatitude: _dms(latitude),
            piexif.GPSIFD.GPSLongitudeRef: b"E" if longitude >= 0 else b"W",
            piexif.GPSIFD.GPSLongitude: _dms(longitude),
            piexif.GPSIFD.GPSAltitudeRef: 0,
            piexif.GPSIFD.GPSAltitude: (round(altitude_m * 100), 100),
            piexif.GPSIFD.GPSMapDatum: b"WGS-84",
        },
        "1st": {},
        "thumbnail": None,
    }
    return piexif.dump(exif)


def generate_photos(
    scene_dir: Path,
    *,
    out_dir: Path | None = None,
    altitude_m: float = 80.0,
    overlap_forward: float = 0.75,
    overlap_side: float = 0.70,
    max_photos: int | None = None,
) -> PhotoResult:
    """Crop the scene orthophoto into camera-like JPEGs with EXIF."""
    scene_dir = Path(scene_dir)
    ortho_path = scene_dir / "orthophoto.cog.tif"
    if not ortho_path.is_file():
        raise FileNotFoundError(f"Missing orthophoto: {ortho_path}")
    if not 0.0 <= overlap_forward < 1.0 or not 0.0 <= overlap_side < 1.0:
        raise ValueError("Overlap values must be in [0, 1)")
    if altitude_m <= 0:
        raise ValueError("Altitude must be positive")

    output = Path(out_dir) if out_dir is not None else scene_dir / "photos"
    output.mkdir(parents=True, exist_ok=True)

    photo_gsd = (SENSOR_WIDTH_MM / 1000.0) * altitude_m / ((FOCAL_MM / 1000.0) * IMAGE_WIDTH)
    footprint_w = IMAGE_WIDTH * photo_gsd
    footprint_h = IMAGE_HEIGHT * photo_gsd
    step_x = footprint_w * (1.0 - overlap_side)
    step_y = footprint_h * (1.0 - overlap_forward)
    timestamp = datetime(2026, 6, 15, 10, 0, 0)
    count = 0

    with rasterio.open(ortho_path) as dataset:
        bounds = dataset.bounds
        xs = _positions(bounds.left, bounds.right, footprint_w, step_x)
        ys = _positions(bounds.bottom, bounds.top, footprint_h, step_y)
        for y in reversed(ys):
            for x in xs:
                if max_photos is not None and count >= max_photos:
                    break
                window = from_bounds(
                    x - footprint_w / 2.0,
                    y - footprint_h / 2.0,
                    x + footprint_w / 2.0,
                    y + footprint_h / 2.0,
                    dataset.transform,
                )
                data = dataset.read(
                    [1, 2, 3],
                    window=window,
                    out_shape=(3, IMAGE_HEIGHT, IMAGE_WIDTH),
                    boundless=True,
                    fill_value=0,
                    resampling=Resampling.bilinear,
                )
                image = Image.fromarray(np.transpose(data, (1, 2, 0)), mode="RGB")
                lon, lat = to_wgs84_point(x, y)
                path = output / f"DJI_{count + 1:04d}.jpg"
                image.save(path, format="JPEG", quality=90)
                piexif.insert(
                    _exif(lat, lon, altitude_m, timestamp + timedelta(seconds=2 * count)),
                    str(path),
                )
                count += 1
            if max_photos is not None and count >= max_photos:
                break

    return PhotoResult(count=count, out_dir=output, gsd_m=photo_gsd)

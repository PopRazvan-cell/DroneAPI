"""Minimal Cloud Optimized GeoTIFF conversion (extended in step 06)."""

from __future__ import annotations

from pathlib import Path

from rio_cogeo.cogeo import cog_translate


def to_cog(source: Path, destination: Path, *, block_size: int = 512) -> Path:
    """Convert a raster to a tiled, overviewed COG, keeping the source CRS."""
    source = Path(source)
    destination = Path(destination)
    if not source.is_file():
        raise FileNotFoundError(f"Raster not found: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    cog_translate(
        source,
        destination,
        {
            "driver": "GTiff",
            "tiled": True,
            "blockxsize": block_size,
            "blockysize": block_size,
        },
        quiet=True,
    )
    return destination

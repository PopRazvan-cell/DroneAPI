"""Synthetic PNG tiles for the H4 stub endpoints.

When the pipeline lands, tiles will come from COGs through ``titiler.core``. For now the
API renders deterministic 256x256 RGBA PNG tiles without external dependencies so the
web map can display every raster layer through the real tile endpoints.
"""

from __future__ import annotations

import struct
import zlib
from functools import lru_cache

_TILE_SIZE = 256
_CELL = 32
_GRID = _TILE_SIZE // _CELL


def _chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def _encode_rgba(width: int, height: int, rows: list[bytes]) -> bytes:
    raw = b"".join(b"\x00" + row for row in rows)
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(raw, 6))
        + _chunk(b"IEND", b"")
    )


def _mix(a: int, b: int, factor: float) -> int:
    return max(0, min(255, round(a + (b - a) * factor)))


def _color(layer: str, cx: int, cy: int, z: int, x: int, y: int) -> tuple[int, int, int, int]:
    seed = (cx * 73856093) ^ (cy * 19349663) ^ (x * 83492791) ^ (y * 2654435761) ^ (z * 97)
    noise = (seed & 0xFF) / 255.0
    stripe = (cx + cy + x + y + z) % 3

    if layer == "ortho":
        if stripe == 0:
            return (
                _mix(82, 122, noise),
                _mix(104, 154, noise),
                _mix(48, 72, noise),
                255,
            )
        return (
            _mix(120, 162, noise),
            _mix(108, 142, noise),
            _mix(66, 98, noise),
            255,
        )
    if layer == "dsm":
        factor = (cy * _GRID + cx + (z + x + y) % _GRID) / float(_GRID * _GRID)
        return (
            _mix(70, 206, factor),
            _mix(104, 172, factor),
            _mix(62, 78, factor),
            255,
        )
    if layer in {"mask", "prob_water"}:
        wet = ((cx * 3 + cy * 5 + x + y * 2 + z) % 7) in {0, 1, 2}
        if not wet:
            return (0, 0, 0, 0)
        alpha = 170 if layer == "mask" else 110 + int(noise * 90)
        return (30 + int(noise * 40), 120 + int(noise * 40), 214 + int(noise * 30), alpha)
    if layer == "risk":
        level = (cx * 2 + cy * 3 + x + y + z) % 4
        palette = {
            0: (39, 110, 241, 0),
            1: (59, 130, 246, 150),
            2: (245, 158, 11, 190),
            3: (220, 38, 38, 220),
        }
        return palette[level]
    return (128, 128, 128, 255)


@lru_cache(maxsize=256)
def render_tile_png(layer: str, z: int, x: int, y: int) -> bytes:
    """Return a deterministic PNG tile for a layer/coordinate."""
    cell_rows: list[bytes] = []
    for cy in range(_GRID):
        row_cells = [_color(layer, cx, cy, z, x, y) for cx in range(_GRID)]
        pixel_row = b"".join(bytes(color) * _CELL for color in row_cells)
        cell_rows.append(pixel_row)
    rows = [pixel_row for pixel_row in cell_rows for _ in range(_CELL)]
    return _encode_rgba(_TILE_SIZE, _TILE_SIZE, rows)

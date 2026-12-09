"""Resolve the synthetic scene associated with a flight."""

from __future__ import annotations

import re
from pathlib import Path

from agridrone.photogrammetry.types import PhotogrammetryError

_SCENE_HINT = re.compile(r"scene_dir\s*[=:]\s*([^\s,;]+)")
_SYNTHETIC_PATH = re.compile(r"([^\s,;]*[/\\]synthetic[/\\][^\s,;]+)")


def resolve_scene_dir(notes: str | None, scenes_root: Path) -> Path:
    """Find a generated scene from flight notes, with a demo fallback."""
    if notes:
        for pattern in (_SCENE_HINT, _SYNTHETIC_PATH):
            match = pattern.search(notes)
            if match is None:
                continue
            candidate = Path(match.group(1))
            if not candidate.is_absolute():
                candidate = Path.cwd() / candidate
            if (candidate / "orthophoto.cog.tif").is_file():
                return candidate
    # Seed/demo flights predate the scene_dir hint in notes.
    for fallback in ("water_s42", "tiny_s1"):
        candidate = scenes_root / fallback
        if (candidate / "orthophoto.cog.tif").is_file():
            return candidate
    raise PhotogrammetryError(
        "No synthetic scene is associated with this flight; set flight.notes "
        "with scene_dir=<path> or generate data/synthetic/water_s42"
    )

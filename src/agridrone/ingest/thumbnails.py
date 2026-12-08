"""Photo/video thumbnail generation."""

from __future__ import annotations

import subprocess
from pathlib import Path

from PIL import Image


def make_thumbnail(source: Path, destination: Path, max_size: int = 512) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source) as image:
        thumbnail = image.convert("RGB")
        thumbnail.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
        thumbnail.save(destination, format="JPEG", quality=85)


def make_video_thumbnail(source: Path, destination: Path, offset_seconds: float = 1.0) -> bool:
    """Extract one video frame with ffmpeg; return False when ffmpeg is unavailable."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        result = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-ss",
                str(offset_seconds),
                "-i",
                str(source),
                "-frames:v",
                "1",
                "-vf",
                "scale=512:-1",
                str(destination),
            ],
            capture_output=True,
            check=False,
            timeout=30,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and destination.is_file()

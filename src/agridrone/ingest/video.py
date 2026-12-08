"""Optional video probing through ffprobe."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class VideoMetadata:
    captured_at: datetime | None = None
    duration_s: float | None = None
    width: int | None = None
    height: int | None = None


def probe_video(path: Path) -> VideoMetadata | None:
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(path),
            ],
            capture_output=True,
            check=False,
            text=True,
            timeout=30,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None

    video_stream: dict[str, Any] = next(
        (stream for stream in payload.get("streams", []) if stream.get("codec_type") == "video"),
        {},
    )
    duration = payload.get("format", {}).get("duration")
    captured_at = None
    creation_time = payload.get("format", {}).get("tags", {}).get("creation_time")
    if isinstance(creation_time, str):
        try:
            captured_at = datetime.fromisoformat(creation_time.replace("Z", "+00:00"))
        except ValueError:
            captured_at = None
    return VideoMetadata(
        captured_at=captured_at,
        duration_s=float(duration) if duration else None,
        width=int(video_stream["width"]) if "width" in video_stream else None,
        height=int(video_stream["height"]) if "height" in video_stream else None,
    )

"""Media type validation and naming helpers."""

from __future__ import annotations

from agridrone.core.errors import InvalidInputError
from agridrone.storage.keys import media_type_for_filename, safe_filename


def validate_media_filename(filename: str) -> tuple[str, str]:
    """Return (safe_filename, media_type) or raise a clear domain error."""
    name = safe_filename(filename)
    media_type = media_type_for_filename(name)
    if media_type is None:
        raise InvalidInputError(f"Unsupported media type for {name!r}; use an image or video file")
    return name, media_type

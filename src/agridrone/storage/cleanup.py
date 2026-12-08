"""Periodic cleanup of abandoned tus uploads."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from agridrone.storage.filestore import FileStore


def cleanup_stale_uploads(
    store: FileStore,
    *,
    older_than: timedelta = timedelta(hours=48),
    now: datetime | None = None,
) -> list[str]:
    """Delete files under ``_uploads`` older than the cutoff and return their keys."""
    current = now or datetime.now(UTC)
    cutoff = current.timestamp() - older_than.total_seconds()
    deleted: list[str] = []
    for key in store.list("_uploads"):
        path = store.path(key)
        try:
            if path.stat().st_mtime < cutoff:
                store.delete(key)
                deleted.append(key)
        except FileNotFoundError:
            continue
    return deleted

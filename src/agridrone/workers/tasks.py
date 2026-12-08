"""Celery tasks for periodic maintenance."""

from __future__ import annotations

import logging
from datetime import timedelta

from agridrone.core.config import get_settings
from agridrone.storage.cleanup import cleanup_stale_uploads
from agridrone.storage.filestore import LocalFileStore
from agridrone.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="agridrone.cleanup_stale_uploads")
def cleanup_stale_uploads_task() -> int:
    settings = get_settings()
    store = LocalFileStore(settings.storage_dir, settings.secret_key.get_secret_value())
    deleted = cleanup_stale_uploads(store, older_than=timedelta(hours=48))
    logger.info("Deleted %s stale tus upload(s)", len(deleted))
    return len(deleted)

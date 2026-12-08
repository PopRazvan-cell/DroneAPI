"""``agridrone ingest`` commands (step 04 fallback importer)."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from typing import Annotated
from uuid import UUID

import typer
from sqlalchemy import select

from agridrone.core.config import Settings, get_settings
from agridrone.core.ids import uuid7
from agridrone.db.models import Farm, Flight, MediaRejection, Organization, Parcel
from agridrone.db.session import session_scope
from agridrone.ingest.media import validate_media_filename
from agridrone.storage.cleanup import cleanup_stale_uploads
from agridrone.storage.filestore import LocalFileStore

ingest_app = typer.Typer(
    help="Ingest photos/videos from a local folder into a flight.",
    no_args_is_help=True,
)


@ingest_app.command("folder")
def ingest_folder_command(
    folder: Annotated[Path, typer.Argument(help="Folder containing photos and/or videos.")],
    flight: Annotated[UUID, typer.Option("--flight", help="Destination flight UUID.")],
) -> None:
    """Copy every supported media file into storage and create media assets."""
    source_dir = Path(folder)
    if not source_dir.is_dir():
        typer.echo(f"Not a folder: {source_dir}", err=True)
        raise typer.Exit(code=1)
    try:
        asyncio.run(_ingest_folder(source_dir, flight, get_settings()))
    except typer.Exit:
        raise
    except Exception as exc:
        typer.echo(f"Ingest failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@ingest_app.command("cleanup")
def cleanup_command(
    older_than_hours: Annotated[
        int,
        typer.Option("--older-than-hours", help="Delete incomplete uploads older than this."),
    ] = 48,
) -> None:
    """Delete abandoned tus uploads from ``_uploads``."""
    if older_than_hours < 1:
        raise typer.BadParameter("--older-than-hours must be at least 1")
    settings = get_settings()
    store = LocalFileStore(settings.storage_dir, settings.secret_key.get_secret_value())
    deleted = cleanup_stale_uploads(store, older_than=timedelta(hours=older_than_hours))
    typer.echo(f"Deleted {len(deleted)} stale upload(s).")


async def _ingest_folder(source_dir: Path, flight_id: UUID, settings: Settings) -> None:
    from agridrone.ingest.service import ingest_local_file

    async with session_scope(settings) as session:
        row = (
            await session.execute(
                select(Flight, Parcel, Organization)
                .join(Parcel, Flight.parcel_id == Parcel.id)
                .join(Farm, Parcel.farm_id == Farm.id)
                .join(Organization, Farm.org_id == Organization.id)
                .where(Flight.id == flight_id)
            )
        ).first()
        if row is None:
            typer.echo(f"Flight not found: {flight_id}", err=True)
            raise typer.Exit(code=1)
        flight, parcel, organization = row

        store = LocalFileStore(settings.storage_dir, settings.secret_key.get_secret_value())
        created_count = 0
        duplicate_count = 0
        rejected_count = 0
        failed_count = 0
        for path in sorted(source_dir.rglob("*")):
            if not path.is_file():
                continue
            try:
                validate_media_filename(path.name)
            except Exception as exc:
                rejected_count += 1
                session.add(
                    MediaRejection(
                        id=uuid7(),
                        flight_id=flight.id,
                        filename=path.name,
                        reason=str(exc),
                        size_bytes=path.stat().st_size,
                    )
                )
                await session.commit()
                typer.echo(f"Rejected {path.name}: {exc}", err=True)
                continue
            try:
                _, created = await ingest_local_file(
                    session,
                    store,
                    flight=flight,
                    parcel=parcel,
                    organization=organization,
                    source=path,
                )
            except Exception as exc:
                failed_count += 1
                typer.echo(f"Failed {path.name}: {exc}", err=True)
                continue
            if created:
                created_count += 1
                typer.echo(f"Ingested {path.name}")
            else:
                duplicate_count += 1
                typer.echo(f"Duplicate skipped: {path.name}")

        typer.echo(
            f"Ingest complete: {created_count} new, {duplicate_count} duplicates, "
            f"{rejected_count} rejected, {failed_count} failed."
        )
        if failed_count:
            raise typer.Exit(code=1)

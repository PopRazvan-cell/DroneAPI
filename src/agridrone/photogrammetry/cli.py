"""``agridrone photogrammetry`` commands."""

from __future__ import annotations

import asyncio
from typing import Annotated
from uuid import UUID

import typer

from agridrone.core.config import Settings, get_settings
from agridrone.db.session import session_scope

photogrammetry_app = typer.Typer(
    help="Run mock or NodeODM photogrammetry for a flight.",
    no_args_is_help=True,
)


@photogrammetry_app.command("run")
def run_command(
    flight: Annotated[UUID, typer.Option("--flight", help="Flight UUID to process.")],
    force: Annotated[
        bool,
        typer.Option("--force", help="Recompute even if a successful result already exists."),
    ] = False,
) -> None:
    """Run photogrammetry and persist orthophoto/DSM/DTM keys."""
    settings = get_settings()
    try:
        asyncio.run(_run(settings, flight, force=force))
    except typer.Exit:
        raise
    except Exception as exc:
        typer.echo(f"Photogrammetry failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc


async def _run(settings: Settings, flight_id: UUID, *, force: bool) -> None:
    from agridrone.photogrammetry.service import process_flight
    from agridrone.storage.filestore import LocalFileStore

    store = LocalFileStore(settings.storage_dir, settings.secret_key.get_secret_value())
    async with session_scope(settings) as session:
        row = await process_flight(session, store, settings, flight_id, force=force)
    if row.status != "succeeded":
        typer.echo(f"Photogrammetry {row.status}: {row.error_message}", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"Orthomosaic: {row.ortho_key}")
    typer.echo(f"DSM: {row.dsm_key}")
    typer.echo(f"DTM: {row.dtm_key}")
    typer.echo(f"GSD: {row.gsd_cm} cm/px; CRS: {row.crs}")

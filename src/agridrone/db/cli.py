"""Database CLI commands."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated

import typer

db_app = typer.Typer(
    help="Database migrations and seed data.",
    no_args_is_help=True,
)


@db_app.command("seed")
def seed_command(
    file: Annotated[
        Path,
        typer.Option("--file", help="Seed fixture produced by `agridrone mock seed-db`."),
    ] = Path("data/synthetic/seed.json"),
    force: Annotated[
        bool,
        typer.Option("--force", help="Delete and recreate the demo organization."),
    ] = False,
) -> None:
    """Insert the demo organization, farm, parcels and flights into MySQL."""
    from agridrone.core.config import get_settings
    from agridrone.db.seed import load_seed_plan, seed_database

    seed_path = Path(file)
    if not seed_path.is_file():
        from agridrone.mock.seed import build_seed_plan, scene_dirs, write_seed_plan

        try:
            paths = scene_dirs(Path("data/synthetic"))
        except FileNotFoundError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(code=1) from exc
        plan = build_seed_plan(paths)
        write_seed_plan(plan, seed_path)
        typer.echo(f"Seed fixture created at {seed_path}")
    else:
        plan = load_seed_plan(seed_path)

    try:
        result = asyncio.run(seed_database(get_settings(), plan, force=force))
    except Exception as exc:
        typer.echo(f"Database seed failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if not result.created:
        typer.echo("Demo organization already exists; use --force to recreate it.")
        return
    typer.echo(
        f"Seeded organization {result.organization_id} "
        f"with {result.parcels} parcels, {result.crops} crops and {result.flights} flights."
    )

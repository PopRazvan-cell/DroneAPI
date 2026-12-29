"""Typer commands for synthetic mock data."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

mock_app = typer.Typer(
    help="Generate synthetic scenes, photos and public datasets.",
    no_args_is_help=True,
)


@mock_app.command("generate")
def generate_command(
    preset: Annotated[
        str,
        typer.Option("--preset", "-p", help="water, gaps_rows, gaps_dense or tiny."),
    ] = "water",
    seed: Annotated[int, typer.Option("--seed", help="Deterministic random seed.")] = 42,
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Output directory; defaults to data/synthetic/<preset>_s<seed>."),
    ] = None,
    water_level_delta: Annotated[
        float,
        typer.Option("--water-level-delta", help="Water level shift in metres (positive = higher)."),
    ] = 0.0,
    lighting: Annotated[
        str,
        typer.Option("--lighting", help="neutral, warm or cool."),
    ] = "neutral",
    overwrite: Annotated[
        bool,
        typer.Option("--overwrite", help="Replace an existing non-empty output directory."),
    ] = False,
) -> None:
    """Generate one synthetic scene with orthophoto, DSM and ground truth."""
    from agridrone.mock.synthetic.presets import PRESET_NAMES, get_preset
    from agridrone.mock.synthetic.scene import LIGHTING_OPTIONS, generate_scene

    if preset not in PRESET_NAMES:
        raise typer.BadParameter(f"Unknown preset {preset!r}; choose one of: {', '.join(PRESET_NAMES)}")
    if lighting not in LIGHTING_OPTIONS:
        raise typer.BadParameter(
            f"Unknown lighting {lighting!r}; choose one of: {', '.join(LIGHTING_OPTIONS)}"
        )
    output = Path(out) if out is not None else Path("data/synthetic") / f"{preset}_s{seed}"
    if output.exists() and any(output.iterdir()) and not overwrite:
        typer.echo(f"Output directory is not empty: {output} (use --overwrite)", err=True)
        raise typer.Exit(code=1)

    result = generate_scene(
        preset,
        seed,
        output,
        water_level_delta_m=water_level_delta,
        lighting=lighting,
        overwrite=overwrite,
    )
    metrics = result.metrics
    typer.echo(f"Generated {get_preset(preset).name} seed={seed} in {output}")
    typer.echo(
        "  "
        f"water_pct={metrics['water_pct']:.2f} "
        f"wet_soil_pct={metrics['wet_soil_pct']:.2f} "
        f"gap_pct={metrics['gap_pct']:.2f} "
        f"veg_cover_pct={metrics['veg_cover_pct']:.2f}"
    )


@mock_app.command("datasets")
def datasets_command() -> None:
    """List the public datasets known by the downloader."""
    from agridrone.mock.public.datasets import list_datasets

    for spec in list_datasets():
        size = f"{spec.approx_size_mb:.0f} MB" if spec.approx_size_mb is not None else "? MB"
        typer.echo(f"{spec.key:24} {spec.access:10} {size:>10}  {spec.license}")


@mock_app.command("download")
def download_command(
    dataset: Annotated[
        str,
        typer.Option("--dataset", "-d", help="Dataset key from `agridrone mock datasets`."),
    ],
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Output directory; defaults to data/public/<dataset>."),
    ] = None,
    force: Annotated[
        bool,
        typer.Option("--force", help="Replace an existing automatic dataset directory."),
    ] = False,
) -> None:
    """Download a public dataset or write a manual-access manifest."""
    from agridrone.mock.public.datasets import get_dataset
    from agridrone.mock.public.download import download_dataset

    try:
        spec = get_dataset(dataset)
    except KeyError as exc:
        raise typer.BadParameter(str(exc)) from exc

    output = Path(out) if out is not None else Path("data/public") / dataset
    try:
        result = download_dataset(spec, output, force=force)
    except FileExistsError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    except Exception as exc:
        typer.echo(f"Download failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if result.downloaded:
        total_mb = result.manifest["total_bytes"] / 1_000_000
        typer.echo(f"Downloaded {spec.name} to {result.out_dir}")
        typer.echo(f"  files: {result.manifest['file_count']} ({total_mb:.1f} MB)")
        typer.echo(f"  license: {spec.license}")
        typer.echo(f"  manifest: {result.manifest_path}")
    else:
        typer.echo(f"{spec.name} requires manual access.")
        typer.echo(f"  access: {spec.source_url}")
        typer.echo(f"  license: {spec.license}")
        typer.echo(f"  manifest: {result.manifest_path}")


@mock_app.command("samples")
def samples_command(
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Output directory; defaults to data/samples."),
    ] = None,
    force: Annotated[
        bool,
        typer.Option("--force", help="Re-download existing files."),
    ] = False,
    list_only: Annotated[
        bool,
        typer.Option("--list", help="Only list the curated samples."),
    ] = False,
) -> None:
    """Download free-licence sample photos and videos for the gallery."""
    from agridrone.mock.samples import SAMPLES, download_samples

    if list_only:
        for spec in SAMPLES.values():
            typer.echo(f"{spec.key:26} {spec.kind:6} {spec.license:12} {spec.title}")
        return

    output = Path(out) if out is not None else Path("data/samples")
    manifest_path, sources_path = download_samples(output, force=force)
    typer.echo(f"Sample media downloaded to {output}")
    typer.echo(f"  manifest: {manifest_path}")
    typer.echo(f"  sources: {sources_path}")


@mock_app.command("seed-db")
def seed_db_command(
    scenes_dir: Annotated[
        Path,
        typer.Option("--scenes-dir", help="Directory containing the generated scenes."),
    ] = Path("data/synthetic"),
    out: Annotated[
        Path,
        typer.Option("--out", help="Seed fixture output path."),
    ] = Path("data/synthetic/seed.json"),
) -> None:
    """Build the demo seed fixture; DB insertion is done by step 03."""
    from agridrone.mock.seed import build_seed_plan, scene_dirs, write_seed_plan

    try:
        paths = scene_dirs(scenes_dir)
    except FileNotFoundError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc

    plan = build_seed_plan(paths)
    path = write_seed_plan(plan, out)
    typer.echo(f"Seed fixture written to {path}")
    typer.echo(f"  parcels={len(plan['parcels'])} crops={len(plan['crops'])} flights={len(plan['flights'])}")
    typer.echo("  DB insertion is implemented in step 03 (`agridrone db seed`).")


@mock_app.command("photos")
def photos_command(
    scene: Annotated[
        Path | None,
        typer.Option("--scene", exists=True, file_okay=False, help="Synthetic scene directory."),
    ] = None,
    plan: Annotated[
        Path | None,
        typer.Option("--plan", exists=True, help="Mission JSON; uses its real photo points."),
    ] = None,
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Photo output directory; defaults to <scene>/photos."),
    ] = None,
    altitude: Annotated[
        float,
        typer.Option("--altitude", help="Flight altitude in metres."),
    ] = 80.0,
    overlap_forward: Annotated[
        float,
        typer.Option("--overlap-forward", help="Forward overlap, 0..1."),
    ] = 0.75,
    overlap_side: Annotated[
        float,
        typer.Option("--overlap-side", help="Side overlap, 0..1."),
    ] = 0.70,
    max_photos: Annotated[
        int | None,
        typer.Option("--max-photos", help="Optional limit for quick tests."),
    ] = None,
) -> None:
    """Cut a synthetic orthophoto into JPEGs with GPS EXIF."""
    from agridrone.mock.photos import (
        find_scene_for_plan,
        generate_photos,
        generate_photos_from_plan,
    )

    if plan is not None:
        scene_dir = scene or find_scene_for_plan(plan)
        result = generate_photos_from_plan(
            scene_dir,
            plan,
            out_dir=out,
            max_photos=max_photos,
        )
    else:
        if scene is None:
            typer.echo("Either --scene or --plan is required", err=True)
            raise typer.Exit(code=2)
        result = generate_photos(
            scene,
            out_dir=out,
            altitude_m=altitude,
            overlap_forward=overlap_forward,
            overlap_side=overlap_side,
            max_photos=max_photos,
        )
    typer.echo(f"Wrote {result.count} photos to {result.out_dir} (GSD {result.gsd_m * 100:.2f} cm)")

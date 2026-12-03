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


@mock_app.command("photos")
def photos_command(
    scene: Annotated[
        Path,
        typer.Option("--scene", exists=True, file_okay=False, help="Synthetic scene directory."),
    ],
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
    from agridrone.mock.photos import generate_photos

    result = generate_photos(
        scene,
        out_dir=out,
        altitude_m=altitude,
        overlap_forward=overlap_forward,
        overlap_side=overlap_side,
        max_photos=max_photos,
    )
    typer.echo(f"Wrote {result.count} photos to {result.out_dir} (GSD {result.gsd_m * 100:.2f} cm)")

"""CLI for step 09 data conversion, manifests and visual QA."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import typer

from ml.data.agriculture_vision import convert_agriculture_vision_dataset
from ml.data.dronedeploy import convert_dronedeploy_dataset
from ml.data.licenses import SOURCES
from ml.data.synthetic import convert_synthetic_dataset
from ml.data.visualize import make_example_mosaic, summarise_manifest

app = typer.Typer(help="AgriDrone ML data converters and visualization (step 09).", no_args_is_help=True)
LOGGER = logging.getLogger(__name__)


def _configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


@app.command("convert-synthetic")
def convert_synthetic_command(
    data_dir: Path = typer.Option(Path("data/synthetic"), "--data-dir", help="Synthetic scenes root."),
    out: Path = typer.Option(Path("data/ml/synthetic"), "--out", help="Output dataset directory."),
    target_gsd: float | None = typer.Option(None, "--target-gsd", help="Target GSD in metres (default native)."),
    tile_size: int = typer.Option(512, "--tile-size", min=64),
    include_gap: bool = typer.Option(True, "--include-gap/--no-include-gap"),
    min_valid_fraction: float = typer.Option(0.0, "--min-valid-fraction", min=0.0, max=1.0),
    split_seed: int = typer.Option(42, "--split-seed"),
    overwrite: bool = typer.Option(False, "--overwrite"),
) -> None:
    """Convert step 02A synthetic scenes into 512px PNG tiles + manifest.parquet."""
    _configure_logging()
    records = convert_synthetic_dataset(
        data_dir,
        out,
        tile_size=tile_size,
        target_gsd_m=target_gsd,
        include_gap=include_gap,
        split_seed=split_seed,
        min_valid_fraction=min_valid_fraction,
        overwrite=overwrite,
    )
    typer.echo(json.dumps({"tiles": len(records), "out": str(out), **summarise_manifest(out)}, indent=2))


@app.command("convert-dronedeploy")
def convert_dronedeploy_command(
    root: Path = typer.Option(..., "--root", exists=True, help="Authorised DroneDeploy dataset root."),
    out: Path = typer.Option(Path("data/ml/dronedeploy"), "--out"),
    source_gsd: float = typer.Option(0.10, "--source-gsd", help="DroneDeploy native GSD (10 cm/px)."),
    target_gsd: float | None = typer.Option(None, "--target-gsd"),
    tile_size: int = typer.Option(512, "--tile-size", min=64),
    split_map: Path | None = typer.Option(None, "--split-map", help="Optional JSON scene->split map."),
    overwrite: bool = typer.Option(False, "--overwrite"),
) -> None:
    """Convert an authorised local DroneDeploy copy (licence not explicit)."""
    _configure_logging()
    records = convert_dronedeploy_dataset(
        root,
        out,
        tile_size=tile_size,
        target_gsd_m=target_gsd,
        source_gsd_m=source_gsd,
        split_map=split_map,
        overwrite=overwrite,
    )
    typer.echo(json.dumps({"tiles": len(records), "out": str(out), **summarise_manifest(out)}, indent=2))


@app.command("convert-agriculture-vision")
def convert_agriculture_vision_command(
    root: Path = typer.Option(..., "--root", exists=True, help="Authorised Agriculture-Vision root."),
    out: Path = typer.Option(Path("data/ml/agriculture_vision"), "--out"),
    source_gsd: float = typer.Option(0.10, "--source-gsd"),
    target_gsd: float | None = typer.Option(None, "--target-gsd"),
    label_version: str = typer.Option("2020", "--label-version", help="2020, 2021 or auto."),
    tile_size: int = typer.Option(512, "--tile-size", min=64),
    max_tiles: int | None = typer.Option(None, "--max-tiles", min=1),
    overwrite: bool = typer.Option(False, "--overwrite"),
) -> None:
    """Convert an authorised local Agriculture-Vision copy (non-commercial only)."""
    _configure_logging()
    if label_version not in {"2020", "2021", "auto"}:
        raise typer.BadParameter("label-version must be 2020, 2021 or auto")
    records = convert_agriculture_vision_dataset(
        root,
        out,
        tile_size=tile_size,
        target_gsd_m=target_gsd,
        source_gsd_m=source_gsd,
        label_version=label_version,  # type: ignore[arg-type]
        max_tiles=max_tiles,
        overwrite=overwrite,
    )
    typer.echo(json.dumps({"tiles": len(records), "out": str(out), **summarise_manifest(out)}, indent=2))


@app.command("visualize")
def visualize_command(
    dataset: Path = typer.Option(..., "--dataset", exists=True, help="Converted dataset directory."),
    out: Path = typer.Option(Path("docs/ml/tile_examples.jpg"), "--out"),
    count: int = typer.Option(20, "--count", min=1),
    seed: int = typer.Option(42, "--seed"),
    tile_px: int = typer.Option(256, "--tile-px", min=64),
    columns: int = typer.Option(5, "--columns", min=1),
    min_valid_fraction: float = typer.Option(0.25, "--min-valid-fraction", min=0.0, max=1.0),
) -> None:
    """Render random RGB tiles with the ground-truth mask overlaid."""
    path = make_example_mosaic(
        dataset, out, count=count, seed=seed, tile_px=tile_px, columns=columns,
        min_valid_fraction=min_valid_fraction,
    )
    typer.echo(f"Wrote {path}")


@app.command("licenses")
def licenses_command(
    out: Path | None = typer.Option(None, "--out", help="Optional path for sources JSON."),
) -> None:
    """Print verified dataset licence metadata."""
    payload = {"verified_at": "2026-12-28", "sources": {k: v.as_dict() for k, v in SOURCES.items()}}
    text = json.dumps(payload, indent=2, ensure_ascii=False)
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
        typer.echo(f"Wrote {out}")
    else:
        typer.echo(text)


if __name__ == "__main__":
    app()

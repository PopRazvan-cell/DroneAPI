"""CLI for water/gaps analysis, evaluation and benchmarks (steps 07–08)."""

from __future__ import annotations

import json
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Annotated, Any

import typer

analyze_app = typer.Typer(help="Run water/gaps analyses (steps 07–08).", no_args_is_help=True)
bench_app = typer.Typer(help="Run synthetic benchmarks.", no_args_is_help=True)


def _load_params(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {}
    text = Path(path).read_text(encoding="utf-8")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        payload = {}
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or ":" not in line:
                continue
            key, raw = line.split(":", 1)
            raw = raw.split("#", 1)[0].strip().strip("\"'")
            if raw.lower() in {"true", "false"}:
                payload[key.strip()] = raw.lower() == "true"
            else:
                try:
                    payload[key.strip()] = float(raw) if "." in raw else int(raw)
                except ValueError:
                    payload[key.strip()] = raw
    if not isinstance(payload, dict):
        raise typer.BadParameter("Params file must contain a JSON/YAML mapping")
    return payload


def _parcel_geometry_utm(path: Path) -> Any:
    from shapely.geometry import shape

    from agridrone.geo.crs import to_utm

    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if payload.get("type") == "FeatureCollection":
        geometry = payload["features"][0]["geometry"]
    elif payload.get("type") == "Feature":
        geometry = payload["geometry"]
    else:
        geometry = payload
    return to_utm(shape(geometry))


@analyze_app.command("water")
def analyze_water_command(
    ortho: Annotated[Path, typer.Option("--ortho", exists=True, help="Orthophoto COG/GeoTIFF.")],
    parcel: Annotated[Path, typer.Option("--parcel", exists=True, help="Parcel GeoJSON (WGS84).")],
    out: Annotated[Path, typer.Option("--out", help="Output directory.")],
    dsm: Annotated[Path | None, typer.Option("--dsm", exists=True, help="Optional DSM COG.")] = None,
    params_file: Annotated[
        Path | None, typer.Option("--params", exists=True, help="JSON/YAML parameter overrides.")
    ] = None,
) -> None:
    """Run the water baseline on an orthophoto and write mask/detections/stats."""
    from agridrone.cv.common.base import AnalysisInput, AnalysisType
    from agridrone.cv.eval import detections_to_geojson
    from agridrone.cv.registry import get_analyzer

    try:
        geometry = _parcel_geometry_utm(parcel)
        params = _load_params(params_file)
        out_dir = Path(out)
        result = get_analyzer(AnalysisType.WATER).run(
            AnalysisInput(
                ortho_path=Path(ortho),
                dsm_path=Path(dsm) if dsm else None,
                parcel_geom_utm=geometry,
                params=params,
            ),
            out_dir,
        )
        (out_dir / "stats.json").write_text(
            json.dumps(result.stats, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        detections_to_geojson(result.detections, out_dir / "detections.geojson")
    except typer.Exit:
        raise
    except Exception as exc:
        typer.echo(f"Analysis failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"Mask: {result.mask_path}")
    typer.echo(json.dumps(result.stats, indent=2, ensure_ascii=False))


def eval_command(
    pred: Annotated[Path, typer.Option("--pred", exists=True, help="Predicted mask COG.")],
    truth: Annotated[Path, typer.Option("--truth", exists=True, help="Ground-truth mask COG.")],
    out_dir: Annotated[
        Path | None, typer.Option("--out-dir", help="Directory for eval.json/errors.png.")
    ] = None,
) -> None:
    """Evaluate a predicted mask against a truth mask."""
    from agridrone.cv.eval import evaluate_files

    try:
        report = evaluate_files(Path(pred), Path(truth), out_dir=Path(out_dir) if out_dir else None)
    except Exception as exc:
        typer.echo(f"Evaluation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(
        f"water: IoU={report['iou']:.4f} precision={report['precision']:.4f} "
        f"recall={report['recall']:.4f} area_error={report['water_area_rel_error']:.4f}"
    )
    typer.echo(f"Wrote {report['artifacts']['eval_json']} and {report['artifacts']['errors_png']}")


def _parse_seeds(value: str) -> list[int]:
    value = value.strip()
    if ".." in value:
        start, end = value.split("..", 1)
        return list(range(int(start), int(end) + 1))
    if "," in value:
        return [int(part.strip()) for part in value.split(",") if part.strip()]
    count = int(value)
    return list(range(1, count + 1))


def _bench_one(args: tuple[int, bool, str | None, bool]) -> dict[str, Any]:
    seed, with_dsm, work_dir, keep_scenes = args

    from shapely.geometry import shape

    from agridrone.cv.common.base import AnalysisInput, AnalysisType
    from agridrone.cv.eval import evaluate_masks, load_aligned_masks
    from agridrone.cv.registry import get_analyzer
    from agridrone.geo.crs import to_utm
    from agridrone.mock.synthetic.scene import generate_scene

    root = Path(work_dir) if work_dir else Path(tempfile.mkdtemp(prefix="agridrone-bench-"))
    scene_dir = root / f"water_s{seed}"
    if not (scene_dir / "orthophoto.cog.tif").is_file():
        generate_scene("water", seed, scene_dir, overwrite=True)
    ortho = scene_dir / "orthophoto.cog.tif"
    parcel_payload = json.loads((scene_dir / "parcel.geojson").read_text(encoding="utf-8"))
    geometry_wgs = shape(parcel_payload["features"][0]["geometry"])
    params: dict[str, Any] = {"write_debug": False}
    mode = "dsm" if with_dsm else "rgb"
    dsm_path = scene_dir / "dsm.cog.tif" if with_dsm else None
    out_dir = root / f"out_s{seed}_{mode}"
    result = get_analyzer(AnalysisType.WATER).run(
        AnalysisInput(
            ortho_path=ortho,
            parcel_geom_utm=to_utm(geometry_wgs),
            dsm_path=dsm_path,
            params=params,
        ),
        out_dir,
    )
    pred_mask, truth_mask, pixel_area = load_aligned_masks(result.mask_path, scene_dir / "truth_mask.cog.tif")
    metrics = evaluate_masks(pred_mask, truth_mask)
    water = metrics["water"] or {}
    truth_water = int((truth_mask == 3).sum())
    pred_water = int((pred_mask == 3).sum())
    area_error = abs(pred_water - truth_water) / truth_water if truth_water else 0.0
    item = {
        "iou": float(water.get("iou", 0.0)),
        "precision": float(water.get("precision", 0.0)),
        "recall": float(water.get("recall", 0.0)),
        "area_rel_error": float(area_error),
        "water_area_m2": float(pred_water * pixel_area),
        "truth_water_area_m2": float(truth_water * pixel_area),
    }
    if not keep_scenes and not work_dir:
        import shutil

        shutil.rmtree(root, ignore_errors=True)
    return {"seed": seed, "modes": {mode: item}}


def _bench_water(
    seeds: list[int],
    *,
    with_dsm: bool,
    jobs: int,
    work_dir: Path | None,
    keep_scenes: bool,
) -> dict[str, Any]:
    values = [(seed, with_dsm, str(work_dir) if work_dir else None, keep_scenes) for seed in seeds]
    if jobs <= 1:
        rows = [_bench_one(value) for value in values]
    else:
        with ProcessPoolExecutor(max_workers=jobs) as executor:
            rows = list(executor.map(_bench_one, values))
    metrics: dict[str, list[float]] = {"iou": [], "area_rel_error": [], "precision": [], "recall": []}
    for row in rows:
        for mode, item in row["modes"].items():
            if (with_dsm and mode == "dsm") or (not with_dsm and mode == "rgb"):
                for key in metrics:
                    metrics[key].append(float(item[key]))
    summary: dict[str, Any] = {
        "seeds": seeds,
        "with_dsm": with_dsm,
        "runs": rows,
        "mean": {key: float(sum(vals) / len(vals)) if vals else 0.0 for key, vals in metrics.items()},
        "std": {
            key: float((sum((v - (sum(vals) / len(vals))) ** 2 for v in vals) / len(vals)) ** 0.5)
            if vals
            else 0.0
            for key, vals in metrics.items()
        },
    }
    return summary


@bench_app.command("water")
def bench_water_command(
    seeds: Annotated[str, typer.Option("--seeds", help="Range like 1..20, comma list, or count.")] = "1..20",
    with_dsm: Annotated[bool, typer.Option("--dsm/--no-dsm", help="Use DSM prior (default true).")] = True,
    jobs: Annotated[int, typer.Option("--jobs", min=1, help="Parallel scene workers.")] = 1,
    work_dir: Annotated[
        Path | None, typer.Option("--work-dir", help="Persist generated scenes here.")
    ] = None,
    keep_scenes: Annotated[
        bool, typer.Option("--keep-scenes", help="Keep generated scenes in temp dir.")
    ] = False,
    out: Annotated[Path | None, typer.Option("--out", help="Write benchmark summary JSON.")] = None,
    check: Annotated[bool, typer.Option("--check", help="Fail if acceptance thresholds are missed.")] = False,
) -> None:
    """Run the water baseline over synthetic seeds and report mean/std metrics."""
    seed_list = _parse_seeds(seeds)
    if work_dir is not None:
        Path(work_dir).mkdir(parents=True, exist_ok=True)
    summary = _bench_water(
        seed_list,
        with_dsm=with_dsm,
        jobs=jobs,
        work_dir=Path(work_dir) if work_dir else None,
        keep_scenes=keep_scenes,
    )
    if out is not None:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    mean = summary["mean"]
    std = summary["std"]
    typer.echo(
        f"water ({'DSM' if with_dsm else 'RGB'}, {len(seed_list)} seeds): "
        f"IoU={mean['iou']:.4f}±{std['iou']:.4f} "
        f"area_err={mean['area_rel_error']:.4f}±{std['area_rel_error']:.4f} "
        f"precision={mean['precision']:.4f} recall={mean['recall']:.4f}"
    )
    if check:
        if with_dsm and mean["iou"] < 0.80:
            typer.echo("Acceptance failed: IoU(water) with DSM < 0.80", err=True)
            raise typer.Exit(code=1)
        if not with_dsm and mean["iou"] < 0.60:
            typer.echo("Acceptance failed: IoU(water) without DSM < 0.60", err=True)
            raise typer.Exit(code=1)
        if mean["area_rel_error"] > 0.10:
            typer.echo("Acceptance failed: water area error > 10%", err=True)
            raise typer.Exit(code=1)

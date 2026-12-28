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


@analyze_app.command("gaps")
def analyze_gaps_command(
    ortho: Annotated[Path, typer.Option("--ortho", exists=True, help="Orthophoto COG/GeoTIFF.")],
    parcel: Annotated[Path, typer.Option("--parcel", exists=True, help="Parcel GeoJSON (WGS84).")],
    out: Annotated[Path, typer.Option("--out", help="Output directory.")],
    mode: Annotated[str, typer.Option("--mode", help="auto, rows or dense.")] = "auto",
    params_file: Annotated[
        Path | None, typer.Option("--params", exists=True, help="JSON/YAML parameter overrides.")
    ] = None,
) -> None:
    """Run the crop-gap baseline on an orthophoto."""
    from agridrone.cv.common.base import AnalysisInput, AnalysisType
    from agridrone.cv.eval import detections_to_geojson
    from agridrone.cv.registry import get_analyzer

    if mode not in {"auto", "rows", "dense"}:
        raise typer.BadParameter("mode must be auto, rows or dense")
    try:
        params = _load_params(params_file)
        params["mode"] = mode
        out_dir = Path(out)
        result = get_analyzer(AnalysisType.GAPS).run(
            AnalysisInput(
                ortho_path=Path(ortho),
                parcel_geom_utm=_parcel_geometry_utm(parcel),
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
        typer.echo(f"Gap analysis failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"Mask: {result.mask_path}")
    typer.echo(json.dumps(result.stats, indent=2, ensure_ascii=False))


def eval_command(
    pred: Annotated[Path, typer.Option("--pred", exists=True, help="Predicted mask COG.")],
    truth: Annotated[Path, typer.Option("--truth", exists=True, help="Ground-truth mask COG.")],
    out_dir: Annotated[
        Path | None, typer.Option("--out-dir", help="Directory for eval.json/errors.png.")
    ] = None,
    class_code: Annotated[
        int, typer.Option("--class-code", help="Class code to evaluate (3=water, 6=gap).")
    ] = 3,
) -> None:
    """Evaluate a predicted mask against a truth mask."""
    from agridrone.cv.eval import evaluate_files

    try:
        report = evaluate_files(
            Path(pred),
            Path(truth),
            out_dir=Path(out_dir) if out_dir else None,
            class_code=class_code,
        )
    except Exception as exc:
        typer.echo(f"Evaluation failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(
        f"{report['class_name']}: IoU={report['iou']:.4f} precision={report['precision']:.4f} "
        f"recall={report['recall']:.4f} area_error={report['area_rel_error']:.4f}"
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


def _bench_gaps_one(args: tuple[str, int, str | None]) -> dict[str, Any]:
    preset, seed, work_dir = args

    import numpy as np
    import rasterio
    from rasterio.features import rasterize
    from shapely.geometry import mapping, shape

    from agridrone.cv.common.base import AnalysisInput, AnalysisType
    from agridrone.cv.eval import evaluate_gap_mask, rasterize_gap_truth
    from agridrone.cv.registry import get_analyzer
    from agridrone.geo.crs import to_utm
    from agridrone.geo.grid import make_grid
    from agridrone.mock.synthetic.scene import generate_scene

    root = Path(work_dir) if work_dir else Path(tempfile.mkdtemp(prefix="agridrone-gaps-bench-"))
    scene_dir = root / f"{preset}_s{seed}"
    if not (scene_dir / "orthophoto.cog.tif").is_file():
        generate_scene(preset, seed, scene_dir, overwrite=True)
    scene_json = json.loads((scene_dir / "scene.json").read_text(encoding="utf-8"))
    parcel_payload = json.loads((scene_dir / "parcel.geojson").read_text(encoding="utf-8"))
    geometry = to_utm(shape(parcel_payload["features"][0]["geometry"]))
    out_dir = root / f"out_{preset}_s{seed}"
    result = get_analyzer(AnalysisType.GAPS).run(
        AnalysisInput(
            ortho_path=scene_dir / "orthophoto.cog.tif",
            parcel_geom_utm=geometry,
            params={"mode": "auto", "write_debug": False},
        ),
        out_dir,
    )
    with rasterio.open(result.mask_path) as pred_ds:
        pred_mask = pred_ds.read(1)
        transform = pred_ds.transform
        crs = pred_ds.crs
    truth_mask = rasterize_gap_truth(scene_dir / "truth_gaps.geojson", result.mask_path)
    metrics = evaluate_gap_mask(pred_mask, truth_mask)
    expected_rows = preset == "gaps_rows"
    selected_rows = result.stats.get("selected_rows", 0.0) >= 0.5
    item: dict[str, Any] = {
        **metrics,
        "mode_correct": bool(selected_rows == expected_rows),
        "selected_rows": bool(selected_rows),
    }
    if preset == "gaps_rows":
        truth_angle = float(scene_json.get("row_angle_deg") or 0.0)
        truth_spacing = float(scene_json.get("row_spacing_m") or 0.0)
        angle = float(result.stats.get("row_angle_deg", 0.0))
        spacing = float(result.stats.get("row_spacing_m", 0.0))
        item["angle_error_deg"] = abs((angle - truth_angle + 90.0) % 180.0 - 90.0)
        item["spacing_rel_error"] = abs(spacing - truth_spacing) / truth_spacing if truth_spacing > 0 else 0.0
    else:
        grid = make_grid(geometry, 2.0, crs=crs.to_string() if crs else "EPSG:32635")
        ids = rasterize(
            [(mapping(g), i + 1) for i, g in enumerate(grid.geometry)],
            out_shape=pred_mask.shape,
            transform=transform,
            fill=0,
            dtype="int32",
        )
        valid = pred_mask > 0
        counts = np.bincount(ids[valid].ravel(), minlength=len(grid) + 1)[1:]
        pred_counts = np.bincount(ids[valid & (pred_mask == 6)].ravel(), minlength=len(grid) + 1)[1:]
        truth_counts = np.bincount(ids[valid & truth_mask].ravel(), minlength=len(grid) + 1)[1:]
        pred_cells = np.divide(pred_counts, np.maximum(counts, 1)) >= 0.5
        truth_cells = np.divide(truth_counts, np.maximum(counts, 1)) >= 0.5
        union = int((pred_cells | truth_cells).sum())
        item["grid_iou"] = float((pred_cells & truth_cells).sum() / union) if union else 1.0
    return {
        "preset": preset,
        "seed": seed,
        "metrics": item,
        "stats": result.stats,
    }


def _bench_gaps(
    preset: str,
    seeds: list[int],
    *,
    jobs: int,
    work_dir: Path | None,
) -> dict[str, Any]:
    values = [(preset, seed, str(work_dir) if work_dir else None) for seed in seeds]
    if jobs <= 1:
        rows = [_bench_gaps_one(value) for value in values]
    else:
        with ProcessPoolExecutor(max_workers=jobs) as executor:
            rows = list(executor.map(_bench_gaps_one, values))
    keys = ["iou", "precision", "recall", "gap_pct_rel_error", "mode_correct"]
    if preset == "gaps_rows":
        keys.extend(["angle_error_deg", "spacing_rel_error"])
    else:
        keys.append("grid_iou")
    summary: dict[str, Any] = {"preset": preset, "seeds": seeds, "runs": rows, "mean": {}, "std": {}}
    for key in keys:
        values_for_key = [float(run["metrics"].get(key, 0.0)) for run in rows]
        mean = sum(values_for_key) / len(values_for_key) if values_for_key else 0.0
        variance = (
            sum((value - mean) ** 2 for value in values_for_key) / len(values_for_key)
            if values_for_key
            else 0.0
        )
        summary["mean"][key] = mean
        summary["std"][key] = variance**0.5
    return summary


@bench_app.command("gaps")
def bench_gaps_command(
    preset: Annotated[str, typer.Option("--preset", help="gaps_rows or gaps_dense.")] = "gaps_rows",
    seeds: Annotated[str, typer.Option("--seeds", help="Range like 1..20, comma list, or count.")] = "1..20",
    jobs: Annotated[int, typer.Option("--jobs", min=1, help="Parallel scene workers.")] = 1,
    work_dir: Annotated[
        Path | None, typer.Option("--work-dir", help="Persist generated scenes here.")
    ] = None,
    out: Annotated[Path | None, typer.Option("--out", help="Write benchmark summary JSON.")] = None,
    check: Annotated[bool, typer.Option("--check", help="Fail if acceptance thresholds are missed.")] = False,
) -> None:
    """Run the gaps baseline on synthetic seeds and report mean/std metrics."""
    if preset not in {"gaps_rows", "gaps_dense"}:
        raise typer.BadParameter("preset must be gaps_rows or gaps_dense")
    seed_list = _parse_seeds(seeds)
    if work_dir is not None:
        Path(work_dir).mkdir(parents=True, exist_ok=True)
    summary = _bench_gaps(
        preset,
        seed_list,
        jobs=jobs,
        work_dir=Path(work_dir) if work_dir else None,
    )
    if out is not None:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    mean = summary["mean"]
    std = summary["std"]
    typer.echo(
        f"{preset} ({len(seed_list)} seeds): IoU={mean['iou']:.4f}±{std['iou']:.4f} "
        f"recall={mean['recall']:.4f} gap_err={mean['gap_pct_rel_error']:.4f} "
        f"mode_ok={mean['mode_correct']:.2f}"
    )
    if check:
        if mean["mode_correct"] < 1.0:
            typer.echo("Acceptance failed: auto mode did not choose the expected detector", err=True)
            raise typer.Exit(code=1)
        if preset == "gaps_rows":
            if mean["angle_error_deg"] > 1.0:
                typer.echo("Acceptance failed: row angle error > 1 degree", err=True)
                raise typer.Exit(code=1)
            if mean["spacing_rel_error"] > 0.05:
                typer.echo("Acceptance failed: row spacing error > 5%", err=True)
                raise typer.Exit(code=1)
            if mean["recall"] < 0.85 or mean["gap_pct_rel_error"] > 0.15:
                typer.echo("Acceptance failed: row gap recall/area threshold", err=True)
                raise typer.Exit(code=1)
        elif mean["grid_iou"] < 0.70:
            typer.echo("Acceptance failed: dense grid IoU < 0.70", err=True)
            raise typer.Exit(code=1)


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

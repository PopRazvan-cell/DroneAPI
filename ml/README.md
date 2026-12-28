# AgriDrone ML (`ml/`)

Separate `uv` project for step 09 (segmentation data, training, evaluation, ONNX export).
Data is kept outside git under `data/ml/`; only licences, code, tests and a small synthetic
QA mosaic are committed.

## Licence verification (2026-12-28)

| Source | Role | Licence / use | Status |
|---|---|---|---|
| `synthetic` (step 02A) | Pre-training, pipeline tests | Project-generated; no third-party restriction | Available locally |
| `dronedeploy` | Real drone water/vegetation/soil | **No explicit licence found**; repo archived, no LICENSE file, Dropbox sample 403; permission required before commercial use/redistribution | Not downloaded; converter ready |
| `agriculture_vision` | Water/planter-skip/weed domain pretraining | **Non-commercial academic research only; no redistribution; official channel only** | Not downloaded; converter ready |
| `odm_brighton_beach` | Raw DJI photos + DSM | BSD-2-Clause; no pixel segmentation labels | Local, not used as supervised ML data |

Machine-readable metadata is written to `sources.json` and reviewed in `docs/ml/licenses.json` and copied into every row of
`manifest.parquet` by the converters.

![20 random synthetic tiles with mask overlay](../docs/ml/tile_examples.jpg)

## Pas 1 — data converters + manifest + QA

```bash
# Install data-stage dependencies (torch/MLflow/ONNX are in optional groups for later stages)
uv sync --project ml --group dev

# Convert the local synthetic scenes (native GSD by default; use --target-gsd 0.05 if desired)
uv run --project ml python -m ml.data.cli convert-synthetic \
  --data-dir data/synthetic --out data/ml/synthetic --overwrite

# Convert an authorised local DroneDeploy copy (when available)
uv run --project ml python -m ml.data.cli convert-dronedeploy \
  --root /path/to/dataset-sample --out data/ml/dronedeploy

# Convert an authorised local Agriculture-Vision copy (when available)
uv run --project ml python -m ml.data.cli convert-agriculture-vision \
  --root /path/to/Agriculture-Vision-2021 --out data/ml/agriculture_vision --label-version 2021

# Render 20 deterministic random tiles with mask overlay
uv run --project ml python -m ml.data.cli visualize \
  --dataset data/ml/synthetic --out docs/ml/tile_examples.jpg --count 20 --seed 42
```

Common tile layout:

```
<tile_id> PNG RGB 512x512    images/<tile_id>.png
<tile_id> PNG uint8 mask     masks/<tile_id>.png   # §5 codes + 255=ignore
optional NIR sidecar         nir/<tile_id>.png     # Agriculture-Vision only
manifest.parquet             source, scene, split, GSD, classes, licence metadata
sources.json                 verified source licence details and evidence URLs
manifest.json                compact summary counts
```

Splits are assigned **per scene/field** (never per random tile). DroneDeploy and
Agriculture-Vision preserve their source splits; artificial scenes use deterministic scene
hashing/splitting with seed 42.

### Label mappings

- **Synthetic:** truth mask codes 1–5; class 6 (`gap`) is rasterized from `truth_gaps.geojson`
  as the step-08 output overlay; `0` outside parcel becomes `255 ignore`.
- **DroneDeploy:** `GROUND→1 soil`, `VEGETATION→2`, `WATER→3`; `BUILDING/CLUTTER/CAR→7 other`;
  `IGNORE→255`. Accepts both original RGB colour labels (BGR colour table reversed to RGB)
  and upstream index chips.
- **Agriculture-Vision:** only anomaly target pixels are supervised: standing water/water→3,
  planter_skip→6, weed_cluster→5; background and other anomalies stay `255 ignore`. Valid
  region = intersection of `masks/` and `boundaries/`; anything outside is ignore. NIR is
  preserved as optional sidecar.

Training/export dependencies are declared in optional groups (`--group train`, `--group export`)
so the data stage installs quickly. Pas 2/3/4 are not run until the example mosaic is reviewed.

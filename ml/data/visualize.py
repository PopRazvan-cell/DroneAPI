"""Deterministic tile/mask overlay mosaic for step 09 data QA."""

from __future__ import annotations

import random
from pathlib import Path

import numpy as np
import pandas as pd
from PIL import Image, ImageDraw, ImageFont

from agridrone.core.classes import CLASS_COLORS, CLASS_NAMES, ClassCode
from ml.data.tiles import IGNORE_CODE

FONT_DIR = Path("/usr/share/fonts/opensans")


def _font(size: int, weight: str = "Regular") -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    aliases = {"Semibold": "SemiBold", "Extrabold": "ExtraBold"}
    weight = aliases.get(weight, weight)
    path = FONT_DIR / f"OpenSans-{weight}.ttf"
    if path.is_file():
        return ImageFont.truetype(str(path), size=size)
    return ImageFont.load_default()


def _hex_to_rgb(color: str | None) -> tuple[int, int, int]:
    if not color or color == "transparent":
        return (0, 0, 0)
    value = color.lstrip("#")
    return (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16))


PALETTE: dict[int, tuple[int, int, int]] = {
    int(code): _hex_to_rgb(CLASS_COLORS.get(code))
    for code in ClassCode
    if code not in {ClassCode.NODATA, ClassCode.IGNORE}
}


def _mask_overlay(image: np.ndarray, mask: np.ndarray, alpha: float = 0.55) -> np.ndarray:
    overlay = np.zeros_like(image, dtype=np.float32)
    painted = np.zeros(mask.shape, dtype=bool)
    for code, color in PALETTE.items():
        selected = mask == code
        overlay[selected] = color
        painted |= selected
    output = image.astype(np.float32)
    output[painted] = (1.0 - alpha) * output[painted] + alpha * overlay[painted]
    return np.clip(output, 0, 255).astype(np.uint8)


def make_example_mosaic(
    dataset_dir: Path,
    out_path: Path,
    *,
    count: int = 20,
    seed: int = 42,
    tile_px: int = 256,
    columns: int = 5,
    min_valid_fraction: float = 0.25,
    manifest_name: str = "manifest.parquet",
) -> Path:
    """Pick ``count`` random converted tiles and render RGB + mask overlay grid."""
    dataset_dir = Path(dataset_dir)
    out_path = Path(out_path)
    frame = pd.read_parquet(dataset_dir / manifest_name, engine="pyarrow")
    if frame.empty:
        raise ValueError(f"Manifest is empty: {dataset_dir / manifest_name}")
    eligible = frame[frame["valid_fraction"] >= min_valid_fraction]
    if len(eligible) < count:
        eligible = frame
    count = min(count, len(eligible))
    rng = random.Random(seed)
    indices = rng.sample(range(len(eligible)), count)
    selected = eligible.iloc[indices]
    rows = (count + columns - 1) // columns
    gap = 14
    caption_h = 46
    margin = 24
    header_h = 70
    footer_h = 74
    cell_w = tile_px
    cell_h = tile_px + caption_h
    width = margin * 2 + columns * cell_w + (columns - 1) * gap
    height = header_h + margin + rows * cell_h + (rows - 1) * gap + footer_h + margin
    canvas = Image.new("RGB", (width, height), (247, 244, 236))
    draw = ImageDraw.Draw(canvas)
    draw.text((margin, 20), f"AgriDrone ML data QA — {count} random tiles cu masca suprapusă",
              font=_font(24, "ExtraBold"), fill=(23, 49, 38))
    draw.text((margin, 50), f"dataset: {dataset_dir} · seed={seed} · culori din contractul §5 · ignore rămâne fără suprapunere",
              font=_font(12, "Regular"), fill=(93, 107, 97))

    for index, (_, row) in enumerate(selected.iterrows()):
        grid_row, grid_col = divmod(index, columns)
        x0 = margin + grid_col * (cell_w + gap)
        y0 = header_h + margin + grid_row * (cell_h + gap)
        with Image.open(dataset_dir / row["image_path"]) as image_file:
            image = np.asarray(image_file.convert("RGB").resize((tile_px, tile_px), Image.Resampling.LANCZOS))
        with Image.open(dataset_dir / row["mask_path"]) as mask_file:
            mask = np.asarray(mask_file.convert("L").resize((tile_px, tile_px), Image.Resampling.NEAREST))
        overlay = _mask_overlay(image, mask)
        canvas.paste(Image.fromarray(overlay, mode="RGB"), (x0, y0))
        draw.rectangle((x0, y0, x0 + tile_px - 1, y0 + tile_px - 1), outline=(190, 182, 165), width=1)
        # Caption
        draw.rectangle((x0, y0 + tile_px, x0 + tile_px, y0 + tile_px + caption_h), fill=(255, 255, 255))
        classes = row["classes_present"]
        if isinstance(classes, str):
            class_list = [int(v) for v in classes.strip("[]").split(",") if v.strip()]
        else:
            class_list = [int(v) for v in list(classes)]
        names = ", ".join(CLASS_NAMES.get(ClassCode(code), str(code)) for code in class_list)
        scene_short = str(row["scene"])[:24]
        draw.text((x0 + 7, y0 + tile_px + 5), f"{row['split']} · {row['source']} · {scene_short}",
                  font=_font(12, "Bold"), fill=(23, 49, 38))
        draw.text((x0 + 7, y0 + tile_px + 24), f"{names or 'doar ignore'}",
                  font=_font(10, "Regular"), fill=(93, 107, 97))

    legend_y = height - footer_h
    legend_x = margin
    for code in (ClassCode.SOIL, ClassCode.VEGETATION, ClassCode.WATER, ClassCode.WET_SOIL,
                 ClassCode.WEED, ClassCode.GAP, ClassCode.OTHER, ClassCode.IGNORE):
        color = _hex_to_rgb(CLASS_COLORS.get(code)) if code != ClassCode.IGNORE else (230, 230, 230)
        draw.rounded_rectangle((legend_x, legend_y + 16, legend_x + 18, legend_y + 34), radius=5,
                               fill=color, outline=(80, 80, 80))
        label = f"{int(code)} {CLASS_NAMES.get(code, str(code))}"
        draw.text((legend_x + 24, legend_y + 18), label, font=_font(12, "Regular"), fill=(23, 49, 38))
        legend_x += 165
    draw.text((margin, height - 32), "Suprapunere: masca adevărată colorată peste RGB (alpha 0.55).",
              font=_font(11, "Regular"), fill=(93, 107, 97))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, quality=93)
    return out_path


def summarise_manifest(dataset_dir: Path, manifest_name: str = "manifest.parquet") -> dict[str, object]:
    """Return compact counts for a converted dataset."""
    frame = pd.read_parquet(Path(dataset_dir) / manifest_name, engine="pyarrow")
    summary: dict[str, object] = {
        "tiles": int(len(frame)),
        "by_source": frame["source"].value_counts().sort_index().to_dict(),
        "by_split": frame["split"].value_counts().sort_index().to_dict(),
        "scenes": int(frame["scene"].nunique()),
        "sources": sorted(str(v) for v in frame["source"].unique()),
    }
    return summary

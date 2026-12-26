"""Coregister a source orthophoto to a reference using ORB + RANSAC."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import numpy as np
from scipy import ndimage
from skimage.feature import ORB, match_descriptors
from skimage.measure import ransac
from skimage.transform import resize

from agridrone.geo.cog import CogKind
from agridrone.geo.raster import open_aligned, write_cog_like


class CoregistrationError(RuntimeError):
    """Raised when there are not enough reliable matches to register images."""


@dataclass(frozen=True, slots=True)
class CoregistrationResult:
    """Result of aligning a source orthophoto to a reference grid."""

    aligned_path: Path
    transform: np.ndarray
    error_px: float
    error_m: float
    matches: int
    inliers: int


class _AffineModel:
    """Least-squares 2D affine model used by skimage RANSAC."""

    def __init__(self) -> None:
        self.params = np.eye(3)[:2]

    @classmethod
    def from_estimate(cls, source: np.ndarray, target: np.ndarray) -> _AffineModel | None:
        model = cls()
        return model if model.estimate(source, target) else None

    def estimate(self, source: np.ndarray, target: np.ndarray) -> bool:
        if len(source) < 3:
            return False
        design = np.column_stack([source, np.ones(len(source))])
        solution, _, rank, _ = np.linalg.lstsq(design, target, rcond=None)
        if rank < 3:
            return False
        self.params = solution.T
        return True

    def residuals(self, source: np.ndarray, target: np.ndarray) -> np.ndarray:
        design = np.column_stack([source, np.ones(len(source))])
        predicted = design @ self.params.T
        return cast(np.ndarray, np.linalg.norm(predicted - target, axis=1))


def _gray(data: np.ndarray, mask: np.ndarray) -> np.ndarray:
    gray = data[:3].astype(np.float32).mean(axis=0) if data.shape[0] >= 3 else data[0].astype(np.float32)
    gray = np.where(mask, gray, np.nanmedian(gray[mask]) if mask.any() else 0.0)
    low, high = float(np.nanmin(gray)), float(np.nanmax(gray))
    if high > low:
        gray = (gray - low) / (high - low)
    return gray.astype(np.float32)


def _features(gray: np.ndarray, max_size: int) -> tuple[np.ndarray, np.ndarray, float, float]:
    height, width = gray.shape
    scale = min(1.0, max_size / max(height, width))
    if scale < 1.0:
        small = resize(  # type: ignore[no-untyped-call]
            gray,
            (max(2, round(height * scale)), max(2, round(width * scale))),
            anti_aliasing=True,
        )
    else:
        small = gray
    detector = ORB(  # type: ignore[no-untyped-call]
        n_keypoints=800, fast_threshold=0.04, harris_k=0.04
    )
    detector.detect_and_extract(small)  # type: ignore[no-untyped-call]
    keypoints = cast(np.ndarray, detector.keypoints)
    descriptors = cast(np.ndarray, detector.descriptors)
    scale_y = small.shape[0] / height
    scale_x = small.shape[1] / width
    full = np.column_stack([keypoints[:, 1] / scale_x, keypoints[:, 0] / scale_y])
    return full, descriptors, scale_x, scale_y


def _warp_band(band: np.ndarray, affine_xy: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    inverse = np.linalg.inv(affine_xy)
    # scipy uses (row, col); affine uses (x=col, y=row).
    matrix = np.array([[inverse[1, 1], inverse[1, 0]], [inverse[0, 1], inverse[0, 0]]])
    offset = np.array([inverse[1, 2], inverse[0, 2]])
    return cast(
        np.ndarray,
        ndimage.affine_transform(
            band.astype(np.float32),
            matrix=matrix,
            offset=offset,
            output_shape=shape,
            order=1,
            mode="constant",
            cval=0.0,
        ),
    )


def coregister(
    src_ortho: Path,
    ref_ortho: Path,
    *,
    out_path: Path | None = None,
    max_size: int = 1024,
) -> CoregistrationResult:
    """Align a source orthophoto to a reference orthophoto and write a COG.

    The returned affine maps source pixel ``(x, y)`` coordinates to reference
    pixel ``(x, y)`` coordinates. ``error_px``/``error_m`` are the inlier RMS
    residuals converted using the reference pixel size.
    """
    src_ortho = Path(src_ortho)
    ref_ortho = Path(ref_ortho)
    destination = out_path or src_ortho.with_name(f"{src_ortho.stem}_coregistered{src_ortho.suffix}")
    aligned = open_aligned([ref_ortho, src_ortho])
    reference, source = aligned[0], aligned[1]
    gray_ref = _gray(reference.data, reference.mask)
    gray_src = _gray(source.data, source.mask)

    kp_src, desc_src, _, _ = _features(gray_src, max_size)
    kp_ref, desc_ref, _, _ = _features(gray_ref, max_size)
    if len(kp_src) < 3 or len(kp_ref) < 3:
        raise CoregistrationError("Not enough ORB keypoints for coregistration")
    matches = match_descriptors(  # type: ignore[no-untyped-call]
        desc_src, desc_ref, cross_check=True, max_ratio=0.9
    )
    if len(matches) < 6:
        raise CoregistrationError(f"Too few feature matches: {len(matches)}")
    source_xy = kp_src[matches[:, 0]]
    target_xy = kp_ref[matches[:, 1]]
    model: Any
    model, inliers = ransac(  # type: ignore[no-untyped-call]
        (source_xy, target_xy),
        _AffineModel,
        min_samples=3,
        residual_threshold=3.0,
        max_trials=3000,
        rng=np.random.default_rng(0),
    )
    if model is None or inliers is None or int(inliers.sum()) < 4:
        raise CoregistrationError("RANSAC could not estimate a reliable affine transform")
    residuals = model.residuals(source_xy[inliers], target_xy[inliers])
    error_px = float(np.sqrt(np.mean(residuals**2)))
    pixel_size = abs(reference.transform.a)
    affine_xy = np.eye(3)
    affine_xy[:2, :] = model.params

    warped = np.stack(
        [
            _warp_band(source.data[band], affine_xy, (reference.data.shape[1], reference.data.shape[2]))
            for band in range(source.data.shape[0])
        ]
    )
    kind: CogKind = "rgb" if warped.shape[0] == 3 else "dem"
    write_cog_like(
        ref_ortho,
        warped.astype(reference.data.dtype),
        destination,
        kind,
        nodata=reference.nodata,
    )
    return CoregistrationResult(
        aligned_path=destination,
        transform=affine_xy,
        error_px=error_px,
        error_m=error_px * pixel_size,
        matches=len(matches),
        inliers=int(inliers.sum()),
    )

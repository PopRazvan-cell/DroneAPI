"""Flight path duration, photo count and battery split estimation (step 14)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from agridrone.mission.types import BatterySplit, Leg


@dataclass(frozen=True, slots=True)
class EstimateResult:
    """Estimates and battery segmentation for an ordered route."""

    duration_min: float
    photos: int
    batteries: int
    battery_splits: tuple[BatterySplit, ...]
    path_length_m: float
    flight_time_s: float


def _distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def estimate_mission(
    route_points_utm: Sequence[tuple[float, float]],
    legs: Sequence[Leg],
    *,
    speed_ms: float,
    usable_flight_min: float = 18.0,
    home_reserve_min: float = 2.0,
    turn_penalty_s: float = 8.0,
) -> EstimateResult:
    """Estimate path length/time and split the route across battery packs.

    The route is a contiguous photo-point sequence in UTM. A fixed turn penalty
    is charged whenever consecutive points belong to different legs. Each
    battery pays a conservative reserve for the return-to-home leg.
    """
    if speed_ms <= 0:
        raise ValueError("speed_ms must be positive")
    if usable_flight_min <= 0:
        raise ValueError("usable_flight_min must be positive")
    if home_reserve_min < 0:
        raise ValueError("home_reserve_min must be non-negative")
    if home_reserve_min >= usable_flight_min:
        raise ValueError("home_reserve_min must be less than usable_flight_min")
    if turn_penalty_s < 0:
        raise ValueError("turn_penalty_s must be non-negative")
    points = list(route_points_utm)
    if not points:
        return EstimateResult(0.0, 0, 0, (), 0.0, 0.0)
    leg_by_point: list[int | None] = [None] * len(points)
    for leg in legs:
        for index in range(max(0, leg.start_point), min(len(points), leg.end_point + 1)):
            leg_by_point[index] = leg.index
    # Some callers may pass only points; fall back to sequential point legs.
    if all(index is None for index in leg_by_point):
        leg_by_point = list(range(len(points)))

    step_distances: list[float] = []
    step_turn_penalties: list[float] = []
    for index in range(1, len(points)):
        step_distances.append(_distance(points[index - 1], points[index]))
        changed = leg_by_point[index] != leg_by_point[index - 1]
        step_turn_penalties.append(turn_penalty_s if changed else 0.0)
    path_length = float(sum(step_distances))
    flight_time_s = path_length / speed_ms + float(sum(step_turn_penalties))

    capacity_s = (usable_flight_min - home_reserve_min) * 60.0
    splits: list[BatterySplit] = []
    first = 0
    elapsed = 0.0
    for index in range(1, len(points)):
        step_time = step_distances[index - 1] / speed_ms + step_turn_penalties[index - 1]
        if elapsed + step_time > capacity_s and index > first:
            splits.append(BatterySplit(battery=len(splits) + 1, first_point=first, last_point=index - 1))
            first = index
            elapsed = 0.0
        else:
            elapsed += step_time
    splits.append(BatterySplit(battery=len(splits) + 1, first_point=first, last_point=len(points) - 1))
    return EstimateResult(
        duration_min=round(flight_time_s / 60.0, 1),
        photos=len(points),
        batteries=len(splits),
        battery_splits=tuple(splits),
        path_length_m=round(path_length, 2),
        flight_time_s=round(flight_time_s, 2),
    )


def combine_batteries(splits: Sequence[BatterySplit]) -> list[BatterySplit]:
    """Merge adjacent splits that touch (useful after point filtering)."""
    merged: list[BatterySplit] = []
    for split in splits:
        if merged and split.first_point <= merged[-1].last_point + 1:
            previous = merged[-1]
            merged[-1] = BatterySplit(
                battery=previous.battery,
                first_point=previous.first_point,
                last_point=max(previous.last_point, split.last_point),
            )
        else:
            merged.append(BatterySplit(len(merged) + 1, split.first_point, split.last_point))
    return merged

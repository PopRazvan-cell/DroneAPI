"""Property-based mission grid tests on convex and concave parcels."""

from __future__ import annotations

import itertools
import math

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from shapely import affinity
from shapely.geometry import Point, Polygon, box, mapping, shape

from agridrone.geo.crs import to_4326
from agridrone.mission.camera import footprint_m
from agridrone.mission.grid import MissionParams, plan_grid
from agridrone.mission.types import validate_mission_payload

UTM_CRS = 32635


def _local_parcel(geometry: Polygon) -> dict[str, object]:
    # Synthetic UTM coordinates in Romania (EPSG:32635), near Bărăgan.
    shifted = affinity.translate(geometry, xoff=780_000.0, yoff=4_940_000.0)
    return mapping(to_4326(shifted, UTM_CRS))  # type: ignore[return-value]


@st.composite
def convex_parcels(draw: st.DrawFn) -> dict[str, object]:
    width = draw(st.floats(min_value=90.0, max_value=260.0))
    height = draw(st.floats(min_value=70.0, max_value=200.0))
    sides = draw(st.integers(min_value=4, max_value=7))
    radius = min(width, height) * 0.36
    points = [
        Point(radius * math.cos(2 * math.pi * i / sides), radius * math.sin(2 * math.pi * i / sides))
        for i in range(sides)
    ]
    hull = Polygon([(p.x, p.y) for p in points]).convex_hull
    if not isinstance(hull, Polygon) or hull.area < 1_000:
        hull = box(0, 0, width, height)
    return _local_parcel(hull)


@st.composite
def concave_parcels(draw: st.DrawFn) -> dict[str, object]:
    width = draw(st.floats(min_value=120.0, max_value=280.0))
    height = draw(st.floats(min_value=100.0, max_value=220.0))
    notch_w = width * draw(st.floats(min_value=0.20, max_value=0.45))
    notch_h = height * draw(st.floats(min_value=0.30, max_value=0.60))
    # U-shape: a rectangle with a notch entering from the top edge.
    polygon = Polygon(
        [
            (0, 0),
            (width, 0),
            (width, height),
            (width - notch_w, height),
            (width - notch_w, notch_h),
            (notch_w, notch_h),
            (notch_w, height),
            (0, height),
        ]
    )
    return _local_parcel(polygon)


def _check_plan(parcel_4326: dict[str, object], params: MissionParams) -> None:
    plan = plan_grid(parcel_4326, params, parcel_id="p-test", name="Hypothesis parcel")
    payload = plan.signed_payload(mission_id="00000000-0000-0000-0000-000000000001")
    validate_mission_payload(payload)
    assert plan.photo_points
    assert plan.legs
    assert plan.battery_splits
    # Consecutive battery ranges must form a contiguous partition.
    expected_first = 0
    for split in plan.battery_splits:
        assert split.first_point == expected_first
        assert split.last_point >= split.first_point
        expected_first = split.last_point + 1
    assert expected_first == len(plan.photo_points)
    # Point indices and leg ranges are consistent.
    for index, point in enumerate(plan.photo_points):
        assert point.index == index
        assert 0 <= point.leg < len(plan.legs)
    for leg in plan.legs:
        assert 0 <= leg.start_point <= leg.end_point < len(plan.photo_points)
        assert all(plan.photo_points[i].leg == leg.index for i in range(leg.start_point, leg.end_point + 1))

    parcel_utm = shape(parcel_4326)
    from agridrone.geo.crs import to_utm

    parcel_utm = to_utm(parcel_utm)
    flight_area = parcel_utm.buffer(params.buffer_m)
    from pyproj import Transformer

    transformer = Transformer.from_crs(4326, UTM_CRS, always_xy=True)
    xs, ys = transformer.transform(
        [point.lon for point in plan.photo_points],
        [point.lat for point in plan.photo_points],
    )
    photo_utm = list(zip(xs, ys, strict=True))
    tolerance = 0.02
    for x, y in photo_utm:
        assert flight_area.buffer(tolerance).covers(Point(x, y))

    across, along = footprint_m(params.altitude_m)
    side_step = across * (1.0 - params.side_overlap)
    front_step = along * (1.0 - params.front_overlap)
    # Measure spacing between parallel flight lines from line midpoints.
    # Use the orientation implied by the planner's line endpoints in UTM.
    line_u = []
    for line_feature in plan.lines:
        p0, p1 = line_feature.coordinates
        x0, y0 = transformer.transform(p0[0], p0[1])[0], transformer.transform(p0[0], p0[1])[1]
        x1, y1 = transformer.transform(p1[0], p1[1])[0], transformer.transform(p1[0], p1[1])[1]
        if math.hypot(x1 - x0, y1 - y0) > 1e-6:
            line_u.append(
                ((x1 - x0) / math.hypot(x1 - x0, y1 - y0), (y1 - y0) / math.hypot(x1 - x0, y1 - y0))
            )
    if line_u:
        # All legs share one of two opposite directions (serpentine); take abs dot.
        ux, uy = line_u[0]
        # Normal orientation sign may flip per line because of alternation; use
        # midpoint projections and compare unique line-offset clusters.
        normals = []
        for feature in plan.lines:
            p0, p1 = feature.coordinates
            x0, y0 = transformer.transform(p0[0], p0[1])
            x1, y1 = transformer.transform(p1[0], p1[1])
            mx, my = (x0 + x1) / 2, (y0 + y1) / 2
            normals.append(-uy * mx + ux * my)
        normals.sort()
        # Multiple legs can be on the same infinite line; group by proximity.
        clusters: list[float] = []
        for value in normals:
            if not clusters or abs(value - clusters[-1]) > side_step * 0.5:
                clusters.append(value)
            else:
                clusters[-1] = (clusters[-1] + value) / 2
        diffs = [clusters[i + 1] - clusters[i] for i in range(len(clusters) - 1)]
        for diff in diffs:
            assert diff == pytest.approx(side_step, abs=0.015)

    # Coverage: sample points in the parcel and verify a photo footprint covers them.
    samples = []
    minx, miny, maxx, maxy = parcel_utm.bounds
    for i in range(11):
        for j in range(11):
            x = minx + (maxx - minx) * (i + 0.5) / 11
            y = miny + (maxy - miny) * (j + 0.5) / 11
            point = Point(x, y)
            if parcel_utm.covers(point):
                samples.append((x, y))
    # Recompute UTM direction from first line feature accurately.
    p0, p1 = plan.lines[0].coordinates
    x0, y0 = transformer.transform(p0[0], p0[1])
    x1, y1 = transformer.transform(p1[0], p1[1])
    ux, uy = (x1 - x0), (y1 - y0)
    length = math.hypot(ux, uy)
    ux, uy = ux / length, uy / length
    nx, ny = -uy, ux
    for sx, sy in samples:
        covered = False
        for px, py in photo_utm:
            dx, dy = sx - px, sy - py
            along_dist = abs(dx * ux + dy * uy)
            across_dist = abs(dx * nx + dy * ny)
            if along_dist <= along / 2 + 1e-3 and across_dist <= across / 2 + 1e-3:
                covered = True
                break
        assert covered, f"Parcel point ({sx}, {sy}) not covered"
    # Photo spacing within each leg matches front_step except possibly one margin.
    for leg in plan.legs:
        leg_points = photo_utm[leg.start_point : leg.end_point + 1]
        if len(leg_points) >= 2:
            for (ax, ay), (bx, by) in itertools.pairwise(leg_points):
                spacing = math.hypot(bx - ax, by - ay)
                assert spacing == pytest.approx(front_step, abs=0.02)


@settings(
    max_examples=5,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture],
)
@given(convex_parcels())
def test_grid_convex_parcels(parcel: dict[str, object]) -> None:
    _check_plan(parcel, MissionParams(altitude_m=80.0, front_overlap=0.70, side_overlap=0.75, buffer_m=5.0))


@settings(
    max_examples=5,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture],
)
@given(concave_parcels())
def test_grid_concave_parcels(parcel: dict[str, object]) -> None:
    _check_plan(parcel, MissionParams(altitude_m=80.0, front_overlap=0.70, side_overlap=0.75, buffer_m=5.0))


def test_concave_parcel_has_multiple_segments_on_some_line() -> None:
    u_shape = Polygon([(0, 0), (300, 0), (300, 200), (220, 200), (220, 80), (80, 80), (80, 200), (0, 200)])
    payload = _local_parcel(u_shape)
    plan = plan_grid(payload, MissionParams(altitude_m=80.0, buffer_m=5.0))
    # The U arms require at least one line split into two legs.
    assert len(plan.legs) > len(plan.lines) // 2


def test_twenty_hectares_battery_capacity_is_in_expected_range() -> None:
    side = math.sqrt(200_000.0)
    square = box(780_000.0 - side / 2, 4_940_000.0 - side / 2, 780_000.0 + side / 2, 4_940_000.0 + side / 2)
    payload = mapping(to_4326(square, UTM_CRS))
    plan = plan_grid(payload, MissionParams(altitude_m=80.0, front_overlap=0.70, side_overlap=0.75))
    assert plan.estimates["batteries"] == 2
    assert plan.photo_count > 250
    first_split = plan.battery_splits[0]
    first_points = first_split.last_point - first_split.first_point + 1
    first_area_ha = 20.0 * first_points / plan.photo_count
    assert 12.0 <= first_area_ha <= 15.0

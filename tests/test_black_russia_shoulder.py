"""Only supplied synthetic geometry. No client, map files or observation code."""

import math
from dataclasses import replace

import numpy as np
import pytest

from scripts.pilot.black_russia_network import NoRoute, Road, RoadNetwork
from scripts.pilot.black_russia_network_replan import phase_problems
from scripts.pilot.black_russia_shoulder import Pavement, shoulder_route

CLEAR = Pavement(0.0, 0.0, 0.0, 2.7, 2.0)


def road(levels=lambda x, y: [0.0]):
    return RoadNetwork(
        {i: (80 * i, 0, 0) for i in range(4)}, [Road(i, i + 1) for i in range(3)], levels
    )


def trip(network=None, origin=(5.0, -8.4), goal=(230.0, -2.48), **kw):
    options = dict(
        start_heading=-18.0,
        pavement=lambda x, y, z: CLEAR,
        covered=lambda a, b: True,
        parking=lambda x, y, z, yaw: True,
        arrival_radius=0.1,
    )
    options.update(kw)
    return shoulder_route(network or road(), origin, goal, **options)


@pytest.mark.parametrize(
    "side,angle",
    [(5.92, -18.0), (1.52, 30.0), (7.52, 55.0), (0.0, 0.0), (0.02, 360.0), (-0.8, 2.0)],
)
def test_actual_origin_preserved_and_curve_and_speed_rechecked(side, angle):
    net = road()
    origin = (5.0, -2.48 - side)
    result = trip(net, origin, start_heading=angle)
    r = result.route
    p = r.path
    assert r.ready and math.dist(p.xyz[0, :2], origin) < 1.0e-7 and r.entry_gap_m == 0.0
    assert r.transfer_m < 0.001 and np.allclose(p.xyz[-1], (230.0, -2.48, 0.0))
    assert result.side_m == pytest.approx(side)
    assert result.lane_projection == pytest.approx((5.0, -2.48, 0.0))
    assert result.initial_error_deg < 5 and result.merge_lateral_at_16 <= 2.4
    assert result.survey_samples >= 1080 and result.minimum_clearance_m == 2.7
    assert 12 <= result.merge_m <= 40 and p.xyz[result.merge_index, 1] == pytest.approx(-2.48)
    assert np.all(p.xyz[:, 1] <= -0.85) and np.all(np.diff(p.xyz[:, 0]) > 0)
    assert p.kmh[0] == p.kmh[-1] == 0.0 and p.kmh[p.along <= 40].max() <= 16.000001
    assert not p.kmh.flags.writeable and p.kmh.max() > 25
    acceleration = np.diff((p.kmh / 3.6) ** 2) / (2 * np.diff(p.along))
    assert max(acceleration) <= 1.700001 and min(acceleration) >= -2.200001
    assert max((p.kmh / 3.6) ** 2 * p.curvature) <= 2.400001
    assert not phase_problems(net.levels, p.xyz)
    assert r.legs()[0][0] == list(origin)
    assert [q.target for q in r.roads] == [1, 2, 3]


def test_can_depart_in_a_rotated_coordinate_frame_and_match_an_explicit_upper_level():
    points = {i: (33.0, 50.0 - 80 * i, 7.0) for i in range(4)}
    net = RoadNetwork(points, [Road(i, i + 1) for i in range(3)], lambda x, y: iter((0.0, 7.0)))
    s = (24.6, 45.0, 7.0)
    g = (30.52, -180.0, 7.0)
    result = trip(
        net,
        s,
        g,
        start_heading=-108.0,
        stop_heading=-90.0,
        pavement=lambda *a: Pavement(7.0, 7.1, 0.03, 3.0, 2.0),
    )
    assert result.lane_projection == pytest.approx((30.52, 45.0, 7.0))
    assert result.side_m == pytest.approx(5.92)
    assert np.allclose(result.route.path.xyz[:, 2], 7.0, atol=1e-12, rtol=0.0)
    with pytest.raises(NoRoute, match="ambiguous_level"):
        trip(net, s[:2], g, start_heading=-108.0)
    with pytest.raises(NoRoute, match="unverified_entry"):
        trip(net, (*s[:2], 14.0), g, start_heading=-108.0)


def test_refuse_an_opposite_lane_and_wrong_heading_without_relocating():
    with pytest.raises(NoRoute, match="no_shoulder_entry"):
        trip(origin=(5.0, 1.5), start_heading=12.0)
    with pytest.raises(NoRoute):
        trip(start_heading=175.0)
    with pytest.raises(NoRoute, match="no_shoulder_curve"):
        trip(origin=(5.0, -12.0), start_heading=-60)
    with pytest.raises(NoRoute):
        trip(origin=(5.0, -20.0), departure_radius=60)
    with pytest.raises(NoRoute):
        trip(stop_heading=170)


@pytest.mark.parametrize(
    "hit,reason",
    [
        (None, "missing_pavement"),
        (True, "missing_pavement"),
        (replace(CLEAR, floor_z=math.nan), "invalid_pavement"),
        (replace(CLEAR, road_z=math.inf), "invalid_pavement"),
        (replace(CLEAR, headroom=True), "invalid_pavement"),
        (replace(CLEAR, clear_radius=-1.0), "blocked_shoulder"),
        (replace(CLEAR, grade=-0.01), "unmatched_pavement"),
        (replace(CLEAR, grade=0.25), "unmatched_pavement"),
        (replace(CLEAR, floor_z=0.4, road_z=0.4), "unmatched_pavement"),
        (replace(CLEAR, road_z=0.1451), "unmatched_pavement"),
        (replace(CLEAR, clear_radius=1.54), "blocked_shoulder"),
        (replace(CLEAR, headroom=1.99), "blocked_shoulder"),
    ],
)
def test_reject_incomplete_or_disagreeing_surface_evidence(hit, reason):
    with pytest.raises(NoRoute, match=reason):
        trip(pavement=lambda x, y, z: hit)


def test_narrow_physical_gap_cannot_escape_between_two_fixed_sample_grids():
    # A true point sample cannot cover the full continuum of a chord.
    def covered(a, b):
        return not a[0] <= 8.00476 <= b[0]

    with pytest.raises(NoRoute, match="shoulder_gap"):
        trip(covered=covered)
    with pytest.raises(NoRoute, match="shoulder_gap"):
        trip(covered=lambda a, b: 1)


def test_late_sample_rechecks_real_headroom_and_step_even_when_route_was_clear():
    def ceiling(x, y, z):
        return replace(CLEAR, headroom=1.95) if 14 < x < 14.08 else CLEAR

    with pytest.raises(NoRoute, match="blocked_shoulder"):
        trip(pavement=ceiling)

    def step(x, y, z):
        h = 0.21 if x >= 12.5 else -0.21
        return replace(CLEAR, floor_z=h, road_z=h)

    with pytest.raises(NoRoute, match="shoulder_step"):
        trip(pavement=step)
    with pytest.raises(NoRoute, match="unmatched_pavement"):
        trip(road(lambda x, y: [0.6]))


def test_reject_unsupported_right_margin_despite_clear_center():
    net = road(lambda x, y: [] if y < -8.55 else [0.0])
    with pytest.raises(NoRoute, match="narrow_shoulder"):
        trip(net, start_heading=5.0)


def test_short_first_link_cannot_extend_a_new_merge_through_an_immediate_turn():
    net = RoadNetwork(
        {0: (0.0, 0.0, 0.0), 1: (14.0, 0.0, 0.0), 2: (14.0, 60.0, 0.0), 3: (14.0, 135.0, 0.0)},
        [Road(0, 1), Road(1, 2), Road(2, 3)],
        lambda x, y: [0.0],
    )
    with pytest.raises(NoRoute):
        trip(net, goal=(16.48, 130.0))


def test_closures_remain_directional_and_single_use_input_is_preserved_in_search():
    net = road()
    with pytest.raises(NoRoute):
        trip(net, blocked_roads=(iter(pair) for pair in [(1, 2)]))
    with pytest.raises(NoRoute):
        trip(net, blocked_turns=(iter(triple) for triple in [(0, 1, 2)]))
    with pytest.raises(ValueError, match="unknown_road"):
        trip(net, blocked_roads=[(2, 1)])
    assert trip(net).route.ready


def test_parking_rejection_is_final_and_a_shorter_stop_preserves_transfer_distance():
    with pytest.raises(NoRoute, match="no_verified_stop"):
        trip(parking=lambda x, y, z, yaw: False)
    r = trip(parking=lambda x, y, z, yaw: bool(x < 226.0), arrival_radius=15.0).route
    assert r.path.xyz[-1, 0] < 226.0 and 4.0 < r.transfer_m <= 15.0
    assert math.dist((230.0, -2.48), r.path.xyz[-1, :2]) == pytest.approx(r.transfer_m)


@pytest.mark.parametrize(
    "bad",
    [
        dict(pavement=None),
        dict(parking=False),
        dict(covered=1),
        dict(start_heading=None),
        dict(margin=True),
        dict(margin=0.34),
        dict(margin=1.51),
        dict(margin=math.nan),
        dict(max_attempts=True),
        dict(max_attempts=0),
        dict(max_attempts=17),
        dict(cruise=40),
    ],
)
def test_missing_survey_or_invalid_budget(bad):
    with pytest.raises(ValueError):
        trip(**bad)


def test_interval_provider_must_confirm_precise_and_exported_chords():
    x0 = 5.000004
    for failed in (5.0, x0):
        with pytest.raises(NoRoute, match="shoulder_gap"):
            trip(origin=(x0, -8.4), covered=lambda a, b: a[0] != failed)


def test_declared_evidence_limits_are_inclusive_except_the_grade():
    ok = Pavement(0.0, 0.145, 0.249999, 1.55, 2.0)
    item = trip(pavement=lambda *a: ok, margin=0.35)
    assert item.minimum_clearance_m == 1.55
    assert item.survey_samples >= 1080


def test_a_failed_approach_never_decays_to_the_lane_projection():
    def support(x, y):
        return [] if 8.0 < x < 10.0 and y < -3.1 else [0.0]

    # The road itself is uninterrupted. The side approach is not.
    net = road(support)
    assert net.plan((5.0, -2.48), (230.0, -2.48), arrival_radius=0.1).ready
    with pytest.raises(NoRoute):
        trip(net)


def test_road_with_a_change_of_height_is_measured_on_the_actual_grade():
    vertices = {i: (i * 80.0, 0.0, i * 4.0) for i in range(4)}
    net = RoadNetwork(vertices, [Road(i, i + 1) for i in range(3)], lambda x, y: [x * 0.05])

    def pavement(x, y, z):
        return Pavement(x * 0.05, x * 0.05, 0.05, 2.0, 2.0)

    item = trip(net, pavement=pavement)
    assert item.route.path.xyz[0, 2] == pytest.approx(0.25)
    assert item.route.path.xyz[-1, 2] == pytest.approx(11.5)
    assert item.route.ready

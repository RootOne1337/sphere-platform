"""Synthetic roads only. Real route samples and installed assets stay on the test stand."""

import math

import numpy as np
import pytest

from scripts.pilot.black_russia_course import Course
from scripts.pilot.black_russia_network import NoRoute, Road, RoadNetwork


def plane(x, y):
    return [0.0]


def network(points, levels=plane, edges=None):
    if edges is None:
        edges = zip(range(len(points) - 1), range(1, len(points)))
    return RoadNetwork(dict(enumerate(points)), [Road(*e) for e in edges], levels)


def requested(net, start, end, **kwargs):
    return net.plan(start, end, departure_radius=0.1, arrival_radius=0.1, **kwargs)


def test_partial_edge_projection_obeys_both_directions():
    net = network([(0, 0, 0), (150, 0, 0)], edges=[(0, 1), (1, 0)])
    forward = requested(net, (22, -2.48), (64, -2.48))
    backward = requested(net, (64, 2.48), (22, 2.48))
    assert forward.ready and backward.ready
    assert forward.path.along[-1] == pytest.approx(42)
    assert np.allclose(forward.path.xyz[:, 1], -2.48)
    assert np.allclose(backward.path.xyz[:, 1], 2.48)
    assert forward.path.xyz[:, 0] == pytest.approx(backward.path.xyz[::-1, 0])
    with pytest.raises(NoRoute, match="disconnected"):
        requested(net, (64, -2.48), (22, -2.48))


def test_same_edge_behind_requires_a_forward_loop():
    pts = [(0, 0, 0), (90, 0, 0), (90, 80, 0), (0, 80, 0)]
    net = network(pts, edges=[(0, 1), (1, 2), (2, 3), (3, 0)])
    route = requested(net, (65, -2.48), (25, -2.48))
    assert [r.source for r in route.roads] == [0, 1, 2, 3, 0]
    assert route.path.along[-1] > 270


def test_a_turn_can_invalidate_the_shortest_incoming_link():
    # A sharp reversal from the diagonal is illegal. Arriving from below still works.
    pts = [(0, 0, 0), (40, 0, 0), (100, 0, 0), (60, 20, 0), (40, -70, 0), (100, -70, 0)]
    net = network(pts, edges=[(0, 1), (1, 2), (1, 4), (4, 5), (5, 2), (2, 3)])
    edge = net.edges[-1]
    result = requested(net, (8, -2.48), edge.at(38))
    assert [r.target for r in result.roads] == [1, 4, 5, 2, 3]
    assert not result.path.problems


def test_lone_reverse_join_and_unlinked_neighbours_do_not_invent_a_road():
    pts = [(0, 0, 0), (45, 0, 0), (49, 0, 0), (75, 0, 0)]
    for edges in [[(0, 1), (2, 3)], [(0, 1), (2, 1), (2, 3)]]:
        net = network(pts, edges=edges)
        with pytest.raises(NoRoute, match="disconnected"):
            requested(net, (2, -2.48), (70, -2.48))


def test_survey_recovers_explicit_missing_directed_link_at_a_supported_width():
    def narrow(x, y):
        return [0] if not 35 <= x <= 49 or -2.35 <= y <= -1.0 else []

    vertices = {i: (x, 0, 0) for i, x in enumerate((0, 30, 55, 80))}
    net = RoadNetwork.survey(
        vertices, [(0, 1), (1, 2), (2, 3), (3, 9)], narrow, surveyed=[(0, 1), (2, 3)]
    )
    result = requested(net, (5, -2.48), (75, -2.48))
    assert result.roads[1] == Road(1, 2, 1.92, True)
    assert all(narrow(*p[:2]) for p in result.path.xyz)
    assert all(p[1] < -1 for p in result.path.xyz)
    with pytest.raises(NoRoute):
        requested(net, (75, -2.48), (5, -2.48))


def test_survey_cannot_claim_a_missing_surface_even_for_a_prior_link():
    def broken(x, y):
        return [0] if abs(x - 35.5) > 0.21 else []

    net = RoadNetwork.survey({0: (0, 0, 0), 1: (80, 0, 0)}, [(0, 1)], broken, surveyed=[(0, 1)])
    with pytest.raises(NoRoute, match="missing_surface"):
        requested(net, (5, -2.48), (75, -2.48))
    r = requested(net, (5, -2.48), (75, -2.48), review=True)
    assert not r.ready and r.path.problems[0].reason == "missing_surface"
    assert r.path.problems[0].start_m < 30.5 < r.path.problems[0].end_m
    with pytest.raises(NoRoute, match="requires_review"):
        r.legs()


def test_replan_around_an_obstruction_mid_edge():
    def gap(x, y):
        return [] if 56 < x < 64 and abs(y) < 8 else [0]

    pts = [(0, 0, 0), (30, 0, 0), (90, 0, 0), (125, 0, 0), (30, 35, 0), (90, 35, 0)]
    net = network(pts, gap, [(0, 1), (1, 2), (2, 3), (1, 4), (4, 5), (5, 2)])
    result = requested(net, (5, -2.48), (120, -2.48))
    assert [r.target for r in result.roads] == [1, 4, 5, 2, 3]
    assert result.ready and max(result.path.xyz[:, 1]) > 32


def test_no_projecting_between_floors_or_across_a_surface_step():
    pts = [(0, 0, 0), (100, 0, 0), (0, 0, 8), (100, 0, 8)]
    net = network(pts, lambda x, y: [0, 8], [(0, 1), (2, 3)])
    with pytest.raises(NoRoute, match="ambiguous_level"):
        requested(net, (2, -2.48), (90, -2.48))
    r = requested(net, (2, -2.48, 8), (90, -2.48, 8))
    assert np.all(r.path.xyz[:, 2] == pytest.approx(8))
    with pytest.raises(NoRoute, match="no_departure"):
        requested(net, (2, -2.48, 4), (90, -2.48, 8))
    steps = network(pts[:2], lambda x, y: [0 if x < 50 else 0.79])
    with pytest.raises(NoRoute, match="surface_step"):
        requested(steps, (2, -2.48), (90, -2.48))


def test_select_a_reachable_transfer_when_closest_road_is_isolated():
    pts = [(0, 0, 0), (80, 0, 0), (100, 0, 0), (120, 0, 0)]
    net = network(pts, edges=[(0, 1), (2, 3)])
    route = net.plan((10, -2.48), (117, -2.48), arrival_radius=40)
    assert route.transfer_m == pytest.approx(37)
    assert route.path.xyz[-1, :2] == pytest.approx([80, -2.48])
    with pytest.raises(NoRoute, match="disconnected"):
        net.plan((10, -2.48), (117, -2.48), arrival_radius=30)


def test_join_from_right_is_smooth_and_checked_at_the_actual_bay():
    net = network([(0, 0, 0), (100, 0, 0)])
    route = net.plan((5, -10), (90, -2.48), start_heading=0)
    assert route.ready and route.entry_gap_m == 0
    assert np.allclose(route.path.xyz[0, :2], [5, -10])
    assert np.all(np.diff(route.path.xyz[:, 1]) >= -1e-8)
    assert np.allclose(route.path.xyz[-12:, 1], -2.48)
    assert route.path.curvature.max() < 1 / 3.2
    missing = network([(0, 0, 0), (100, 0, 0)], lambda x, y: [0] if y > -5 else [])
    refused = missing.plan((5, -10), (90, -2.48), review=True)
    assert not refused.ready and refused.entry_gap_m == pytest.approx(7.52)
    with pytest.raises(NoRoute, match="unverified_entry"):
        missing.plan((5, -10), (90, -2.48))


def test_no_unchecked_crossing_or_abrupt_start_heading():
    net = network([(0, 0, 0), (100, 0, 0)])
    with pytest.raises(NoRoute, match="unverified_entry"):
        net.plan((5, 5), (90, -2.48))
    with pytest.raises(NoRoute, match="unverified_entry"):
        net.plan((5, -2.48), (90, -2.48), start_heading=90)
    with pytest.raises(NoRoute, match="no_arrival"):
        net.plan((5, -2.48), (90, -2.48), stop_heading=180)


def test_tangent_fillet_and_physical_speed_bounds_retain_a_small_neighbour():
    pts = [(0, 0, 0), (60, 0, 0), (64, 0, 0), (64, -63, 0), (129, -63, 0)]
    route = requested(network(pts), (5, -2.48), (122, -65.48))
    path = route.path
    v = path.kmh / 3.6
    accel = np.diff(v * v) / (2 * np.diff(path.along))
    assert math.isclose(v[0], 0) and math.isclose(v[-1], 0)
    assert path.curvature.max() < 1 / 3.2
    assert max(path.curvature * v * v) <= 2.4 + 1e-7
    assert accel.min() >= -2.2 - 1e-7 and accel.max() <= 1.7 + 1e-7
    assert 20 < path.kmh.max() <= 33.000001
    assert path.kmh[path.curvature.argmax()] < 19
    assert not path.xyz.flags.writeable


def test_long_routes_split_into_contiguous_course_sized_legs():
    net = network([(i * 130, 0, 0) for i in range(20)])
    route = requested(net, (5, -2.48), (2450, -2.48))
    legs = route.legs()
    assert len(legs) == 3
    assert all(a[-1] == b[0] for a, b in zip(legs, legs[1:]))
    assert sum(Course(x, vehicle=True).length for x in legs) == pytest.approx(2445)


@pytest.mark.parametrize(
    "bad", [(1, math.nan), (1, 2, math.inf), (1,), ("3", 2), (False, 2), (4000, 0)]
)
def test_bad_input_never_selects_an_endpoint(bad):
    net = network([(0, 0, 0), (80, 0, 0)])
    with pytest.raises(ValueError, match="invalid_coordinates"):
        net.plan(bad, (65, -2.48))


@pytest.mark.parametrize(
    "option",
    [
        dict(cruise=40),
        dict(cruise=np.nan),
        dict(departure_radius=0),
        dict(arrival_radius=301),
        dict(review=1),
        dict(start_heading=math.inf),
        dict(stop_heading=True),
    ],
)
def test_invalid_budgets_and_headings(option):
    net = network([(0, 0, 0), (80, 0, 0)])
    with pytest.raises(ValueError):
        net.plan((5, -2.48), (65, -2.48), **option)


def test_reject_steep_duplicate_and_unresolved_links():
    for edges in [[(0, 1), (0, 1)], [(0, 2)], [(0, 1, 0.2)]]:
        with pytest.raises(ValueError):
            network([(0, 0, 0), (80, 0, 0)], edges=edges)
    with pytest.raises(ValueError, match="invalid_geometry"):
        network([(0, 0, 0), (40, 0, 12)])


def test_wide_road_must_support_the_whole_lane_change():
    def divided(x, y):
        if 52 <= x <= 59:
            return [0] if -9.0 <= y <= -5.3 else []
        return [0] if -9.0 <= y <= -1 else []

    net = network([(0, 0, 0), (120, 0, 0)], divided)
    r = requested(net, (5, -2.48), (115, -2.48))
    assert r.ready and min(r.path.xyz[:, 1]) < -5.3
    assert np.all(r.path.xyz[:, 1] < 0)
    assert max(abs(np.diff(r.path.xyz[:, 1]))) < 0.24

    def inaccessible(x, y):
        # The parallel carriageway has no entry or exit.
        if -5.2 < y < -4.1:
            return []
        return divided(x, y)

    blocked = network([(0, 0, 0), (120, 0, 0)], inaccessible)
    with pytest.raises(NoRoute, match="missing_surface"):
        requested(blocked, (5, -2.48), (115, -2.48))


def test_staggered_breaks_need_a_diagonal_pass_at_bounded_speed():
    def surface(x, y):
        if 59.72 < x < 60.25 and y > -5.55:
            return []
        if 62.4 < x < 62.95 and y < -5.35:
            return []
        return [0] if -8.5 <= y < -0.6 else []

    net = network([(0, 0, 0), (120, 0, 0)], surface)
    r = requested(net, (4, -2.48), (116, -2.48))
    p = r.path
    assert np.interp(60, p.xyz[:, 0], p.xyz[:, 1]) < -5.55
    assert np.interp(62.5, p.xyz[:, 0], p.xyz[:, 1]) > -5.35
    assert max(p.curvature * (p.kmh / 3.6) ** 2) <= 2.4 + 1e-8
    for x in np.linspace(5, 115, 2201):
        assert surface(x, np.interp(x, p.xyz[:, 0], p.xyz[:, 1]))


def test_short_final_link_cannot_substitute_a_different_parking_orientation():
    net = network([(0, 0, 0), (60, 0, 0), (60, -55, 0)])
    with pytest.raises(NoRoute, match="arrival_heading"):
        requested(net, (5, -2.48), (57.52, -2), stop_heading=-90)


def test_survey_rejects_graphless_shortcuts_and_inconsistent_layers():
    with pytest.raises(NoRoute, match="empty_network"):
        RoadNetwork.survey({0: (0, 0, 10), 1: (60, 0, 10)}, [(0, 1)], plane)
    with pytest.raises(NoRoute, match="empty_network"):
        RoadNetwork.survey({0: (0, 0, 0), 1: (60, 0, 0)}, [], plane, surveyed=[(0, 1)])


@pytest.mark.parametrize(
    "bad", [np.array(1.0), np.zeros((2, 2)), np.array([np.complex128(1 + 2j), 0])]
)
def test_malformed_numeric_arrays_fail_closed(bad):
    with pytest.raises(ValueError, match="invalid_coordinates"):
        network([(0, 0, 0), (80, 0, 0)]).plan(bad, (65, -2.48))


def test_final_surface_gate_catches_a_break_between_coarse_samples():
    # A 16 cm missing strip lies between the .0 and .5 m screening stations.
    def strip(x, y):
        return [] if 40.12 < x < 40.28 else [0]

    net = network([(0, 0, 0), (90, 0, 0)], strip)
    r = requested(net, (5, -2.48), (85, -2.48), review=True)
    assert not r.ready
    assert any(
        p.reason == "missing_surface" and p.start_m < 35.2 < p.end_m for p in r.path.problems
    )
    with pytest.raises(NoRoute, match="requires_review"):
        r.legs()
    with pytest.raises(NoRoute, match="missing_surface"):
        requested(net, (5, -2.48), (85, -2.48))


def test_a_thin_obstruction_can_be_rechecked_after_a_small_lane_shift():
    def strip(x, y):
        return [] if 40.12 < x < 40.28 and abs(y + 2.48) < 0.14 else [0]

    route = requested(network([(0, 0, 0), (90, 0, 0)], strip), (5, -2.48), (85, -2.48))
    assert route.ready
    assert abs(np.interp(40.2, route.path.xyz[:, 0], route.path.xyz[:, 1]) + 2.48) >= 0.14


def test_export_rechecks_a_different_sampling_phase_and_does_not_move_endpoints():
    # The per-chord stations miss this corner. A global 10 cm grid hits it.
    x0 = 5 + 310 * 80.37 / 804

    def graze(x, y):
        return [] if abs(x - x0) < 0.013 and abs(y + 2.48) < 0.12 else [0]

    net = network([(0, 0, 0), (100, 0, 0)], graze)
    first = requested(net, (5, -2.48), (85.37, -2.48))
    assert first.ready
    result = net.for_export(first)
    assert np.array_equal(first.path.xyz[[0, 1, -2, -1]], result.path.xyz[[0, 1, -2, -1]])
    assert abs(np.interp(x0, result.path.xyz[:, 0], result.path.xyz[:, 1]) + 2.48) >= 0.12
    assert net.for_export(result) is result


def test_export_never_releases_an_unjoined_approach():
    net = network([(0, 0, 0), (110, 0, 0)])
    pending = net.plan((5, 11), (90, -2.48), review=True)
    with pytest.raises(NoRoute, match="requires_review"):
        net.for_export(pending)

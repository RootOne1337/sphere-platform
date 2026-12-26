"""Synthetic tests for offline replanning, including independent sampling phases."""

import math

import numpy as np
import pytest

from scripts.pilot.black_russia_network import NoRoute, Road, RoadNetwork
from scripts.pilot.black_russia_network_replan import SeamSurvey, fit_stop, phase_problems, replan


def flat(x, y):
    return [0.0]


def bypass(levels=flat):
    points = [(0, 0), (30, 0), (95, 0), (130, 0), (30, 42), (95, 42)]
    links = [(0, 1), (1, 2), (2, 3), (1, 4), (4, 5), (5, 2)]
    return RoadNetwork(
        {i: (x, y, 0) for i, (x, y) in enumerate(points)}, [Road(*e) for e in links], levels
    )


def route(net, **options):
    return replan(
        net, (5.0, -2.48), (125.0, -2.48), departure_radius=0.1, arrival_radius=0.1, **options
    )


@pytest.mark.parametrize(
    "excluded",
    [{"blocked_roads": [(1, 2)]}, {"blocked_turns": [(0, 1, 2)]}, {"blocked_turns": [(1, 2, 3)]}],
)
def test_query_local_closures_include_initial_and_final_transitions(excluded):
    net = bypass()
    assert [r.target for r in route(net, **excluded).roads] == [1, 4, 5, 2, 3]
    assert [r.target for r in route(net).roads] == [1, 2, 3]


def test_topology_errors_remain_closed():
    net = bypass()
    with pytest.raises(ValueError, match="unknown_road"):
        route(net, blocked_roads=[(2, 1)])
    with pytest.raises(ValueError, match="unknown_road"):
        route(net, blocked_turns=[(0, 1, 5)])
    with pytest.raises(NoRoute, match="no_departure"):
        route(net, blocked_roads=[(0, 1)])
    with pytest.raises(NoRoute, match="no_arrival"):
        route(net, blocked_roads=[(2, 3)])
    with pytest.raises(NoRoute, match="disconnected"):
        route(net, blocked_roads=[(1, 2)], blocked_turns=[(0, 1, 4)], review=True)


@pytest.mark.parametrize("value", [True, False, -1, 0, 17, 1.1])
def test_attempt_limit(value):
    with pytest.raises(ValueError, match="invalid_search_budget"):
        route(bypass(), max_attempts=value)


@pytest.mark.parametrize(
    "offset,reason", [(None, "missing_surface"), (0.76, "surface_step"), (9.0, "missing_surface")]
)
def test_only_measured_road_surface_passes_and_no_candidate_is_repeated(offset, reason):
    def levels(x, y):
        if 52 < x < 74 and abs(y) < 10:
            return [] if offset is None else [offset]
        return [0.0]

    net = bypass(levels)
    trace = []
    r = route(net, trace=trace)
    assert r.ready and [e.target for e in r.roads] == [1, 4, 5, 2, 3]
    assert [i.status for i in trace] == [reason, "ready"]
    assert trace[0].affected_edges == (1,)
    assert len({i.edges for i in trace}) == len(trace)
    assert not phase_problems(net.levels, r.path.xyz)
    with pytest.raises(NoRoute, match=reason):
        route(net, max_attempts=1)
    review = route(net, max_attempts=1, review=True)
    assert not review.ready and review.path.problems[0].reason == reason
    with pytest.raises(NoRoute, match="requires_review"):
        review.legs()


@pytest.mark.parametrize("height,reason", [(None, "phase_surface"), (0.68, "phase_step")])
def test_shifted_grid_failure_cannot_escape_through_export(height, reason):
    def levels(x, y):
        if abs(x - 58.05) < 0.002 and y < 12:
            return [] if height is None else [height]
        return [0.0]

    net = bypass(levels)
    old = net.plan((5.0, -2.48), (125.0, -2.48), departure_radius=0.1, arrival_radius=0.1)
    assert old.ready and net.for_export(old).ready
    assert phase_problems(levels, old.path.xyz)[0].reason == reason
    trace = []
    result = route(net, trace=trace)
    assert trace[0].status == reason
    assert result.ready and trace[-1].status == "ready"
    assert max(result.path.xyz[:, 1]) > 35
    assert not phase_problems(levels, result.path.xyz)


def test_second_phase_uses_rounded_positions_and_both_endpoints():
    points = np.array([[0.000004, 0, 0], [20.001004, 0, 0]])
    assert phase_problems(lambda x, y: [] if x in (0.0, 20.001) else [0.0], points)
    assert phase_problems(lambda x, y: [0.0] if abs(x - 8.05) > 0.000001 else [], points)
    assert not phase_problems(lambda x, y: [0.0] if abs(x - 8.050004) > 0.000001 else [], points)


def test_wrong_entry_angle_or_floor_cannot_be_substituted():
    net = bypass()
    with pytest.raises(NoRoute, match="unverified_entry"):
        route(net, start_heading=90)
    with pytest.raises(NoRoute, match="no_arrival"):
        route(net, stop_heading=180)
    with pytest.raises(NoRoute, match="no_departure"):
        replan(net, (5.0, -2.48, 5.0), (125.0, -2.48), departure_radius=0.1)
    review = route(net, start_heading=90, review=True)
    assert not review.joined and not review.ready


def test_hidden_origin_does_not_count_as_verified_entry():
    net = bypass(lambda x, y: [] if y < -5 else [0.0])
    with pytest.raises(NoRoute, match="unverified_entry"):
        replan(net, (5, -10), (125, -2.48))
    r = replan(net, (5, -10), (125, -2.48), review=True)
    assert not r.ready and r.entry_gap_m == pytest.approx(7.52)
    with pytest.raises(NoRoute):
        r.legs()


def test_detour_dynamics_and_headings_are_fully_checked():
    r = route(bypass(), blocked_roads=[(1, 2)], start_heading=0, stop_heading=0, cruise=31)
    p = r.path
    v = p.kmh / 3.6
    acc = np.diff(v * v) / (2 * np.diff(p.along))
    assert np.max(acc) <= 1.700001 and np.min(acc) >= -2.200001
    assert np.max(v * v * p.curvature) <= 2.400001 and np.max(p.curvature) <= 1 / 3.2
    assert np.max(p.kmh) <= 31.000001 and v[0] == 0 and v[-1] == 0
    assert r.entry_gap_m < 0.01 and r.transfer_m < 0.01
    assert r.legs() and not p.xyz.flags.writeable
    assert math.dist(p.xyz[0, :2], (5.0, -2.48)) < 1e-8


def divided(closure=False):
    def levels(x, y):
        if 100 < x < 140 and y > -6.3:
            return []
        if (x < 46 or x > 192) and y < -4.0:
            return []
        if closure and 51 < x < 100 and -6.3 < y < -3.1:
            return []
        return [0.0]

    pts = {i: (i * 10.0, 0.0, 0.0) for i in range(23)}
    return RoadNetwork(pts, [Road(i, i + 1, 7.65 if i == 10 else 2.48) for i in range(22)], levels)


def test_offset_spike_is_a_lane_choice_not_a_diagonal_through_a_median():
    net = divided()
    plan = replan(net, (3, -2.48), (217, -2.48), departure_radius=0.1, arrival_radius=0.1)
    x, y, z = plan.path.xyz.T
    assert np.all(y[(100 < x) & (x < 140)] < -6.3)
    assert np.all(y[(x < 45) | (x > 195)] == pytest.approx(-2.48))
    assert -8 <= min(y) < -6.3 and max(y) < -0.85
    assert max(abs(np.diff(y))) < 0.25
    assert max(plan.path.curvature) < 1 / 3.2 and not phase_problems(net.levels, plan.path.xyz)


def test_outer_lane_cannot_be_reached_by_jumping_a_verge():
    net = divided(True)
    with pytest.raises(NoRoute, match="missing_surface"):
        replan(net, (3, -2.48), (217, -2.48), departure_radius=0.1, arrival_radius=0.1)


def test_bad_turn_keeps_both_shared_roads_usable():
    # A missing inside corner. Eastbound straight and northbound straight
    # are still measured. The only alternative returns via a legal loop.
    def levels(x, y):
        return [] if 32 < x < 44.4 and -2.4 < y < 12 else [0.0]

    vertices = [(0, 0), (42, 0), (42, 62), (96, 0), (96, -42), (42, -42)]
    links = [(0, 1), (1, 2), (1, 3), (3, 4), (4, 5), (5, 1)]
    net = RoadNetwork(
        {i: (x, y, 0) for i, (x, y) in enumerate(vertices)}, [Road(*e) for e in links], levels
    )
    trace = []
    result = replan(
        net, (5, -2.48), (44.48, 55), departure_radius=0.1, arrival_radius=0.1, trace=trace
    )
    assert trace[0].affected_turns == ((0, 1),)
    assert result.ready and trace[-1].edges == (0, 2, 3, 4, 5, 1)
    assert all(
        r.target == s.source and r.source != s.target
        for r, s in zip(result.roads, result.roads[1:])
    )


def test_a_phase_only_graze_is_repaired_and_checked_again():
    def levels(x, y):
        return [] if abs(x - 58.05) < 0.002 and abs(y + 2.48) < 0.03 else [0.0]

    net = bypass(levels)
    result = route(net, max_attempts=1)
    assert result.ready and len(result.roads) == 3
    assert not phase_problems(net.levels, result.path.xyz)
    assert 0.03 < max(abs(result.path.xyz[:, 1] + 2.48)) < 1.0


def test_long_path_never_borrows_a_short_reverse_or_another_floor():
    n = 16
    v = {i: (i * 150.0, 0.0, 0.0) for i in range(n)}
    net = RoadNetwork(v, [Road(i, i + 1) for i in range(n - 1)], flat)
    r = replan(net, (1, -2.48), (2249, -2.48), arrival_radius=0.1)
    legs = r.legs()
    assert len(legs) == 3 and all(a[-1] == b[0] for a, b in zip(legs, legs[1:]))
    with pytest.raises(NoRoute, match="disconnected"):
        replan(net, (2249, -2.48), (1, -2.48), departure_radius=0.1, arrival_radius=0.1)
    net.levels = lambda x, y: [12.0] if 1367 < x < 1369 else [0.0]
    with pytest.raises(NoRoute, match="missing_surface"):
        replan(net, (1, -2.48), (2249, -2.48), arrival_radius=0.1)


def test_triangle_sampling_never_caches_a_previous_success():
    state = {"open": True}

    def levels(x, y):
        return [0.0] if state["open"] or x < 55 or x > 70 else []

    net = bypass(levels)
    assert route(net).ready
    state["open"] = False
    trace = []
    with pytest.raises(NoRoute, match="missing_surface"):
        route(net, trace=trace)
    assert len(trace) == 2 and len({step.edges for step in trace}) == 2
    state["open"] = True
    assert route(net).ready


@pytest.mark.parametrize("bend,span", [(100, 6), (110, 8), (120, 9), (129, 11)])
def test_room_to_expand_a_tight_fillet_is_verified(bend, span):
    def advance(p, d, angle):
        theta = math.radians(angle)
        return p[0] + d * math.cos(theta), p[1] - d * math.sin(theta), 0.0

    v = {0: (0.0, 0.0, 0.0), 1: (60.0, 0.0, 0.0)}
    v[2] = advance(v[1], span, bend)
    v[3] = advance(v[2], 40, bend + 8)
    net = RoadNetwork(v, [Road(i, i + 1) for i in range(3)], flat)
    start = (4.0, -2.48)
    end = net.edges[-1].at(35)
    opts = {"departure_radius": 0.1, "arrival_radius": 0.1}
    raw = net.plan(start, end, review=True, **opts)
    assert raw.path.curvature.max() > 1 / 3.2 and not raw.ready
    result = replan(net, start, end, **opts)
    assert result.ready and result.path.curvature.max() <= 1 / 3.2
    assert np.max(result.path.curvature * (result.path.kmh / 3.6) ** 2) <= 2.400001
    assert np.array_equal(result.path.xyz[[0, -1]], raw.path.xyz[[0, -1]])
    assert not phase_problems(net.levels, result.path.xyz)


def test_same_road_behind_requires_a_full_legal_loop():
    pts = [(0, 0), (60, 0), (60, 45), (0, 45)]
    net = RoadNetwork(
        {i: (x, y, 0) for i, (x, y) in enumerate(pts)},
        [Road(i, (i + 1) % 4) for i in range(4)],
        flat,
    )
    result = replan(net, (50, -2.48), (10, -2.48), departure_radius=0.1, arrival_radius=0.1)
    assert [r.source for r in result.roads] == [0, 1, 2, 3, 0]
    with pytest.raises(NoRoute, match="disconnected"):
        replan(
            net,
            (50, -2.48),
            (10, -2.48),
            departure_radius=0.1,
            arrival_radius=0.1,
            blocked_turns=[(3, 0, 1)],
        )


@pytest.mark.parametrize(
    "options,reason",
    [
        ({"trace": {}}, "invalid_search_budget"),
        ({"start_heading": float("inf")}, "invalid_heading"),
        ({"stop_heading": True}, "invalid_heading"),
        ({"review": 1}, "invalid_budget"),
        ({"cruise": 50}, "invalid_budget"),
        ({"blocked_roads": [(1, 5)]}, "unknown_road"),
    ],
)
def test_bad_request_does_not_reach_geometry(options, reason):
    with pytest.raises(ValueError, match=reason):
        route(bypass(), **options)


def measured(x, y):
    return [(0.04, (0.01, 0.01))]


def verified(**kwargs):
    levels = kwargs.pop("levels", lambda x, y: [0.0] if abs(x - 60) > 0.48 else [])
    net = bypass(levels)
    providers = {"floor": measured, "road": measured, "seam": measured, "clear": lambda *args: True}
    providers.update(kwargs)
    checked = SeamSurvey(net, **providers)
    net.levels = checked
    return net


def test_seam_uses_a_physical_height_and_matching_road_material():
    called = []

    def clear(x, y, h, slope, radius, headroom):
        called.append((x, y, h, radius, headroom))
        return True

    net = verified(clear=clear, seam=lambda x, y: [(0.12, (0.01, 0.02))])
    assert net.levels(60.0, -2.48) == (0.04,)
    assert called == [(60.0, -2.48, 0.04, 1.5, 2.0)]
    assert net.levels(61.0, -2.48) == (0.0,) and len(called) == 1
    r = route(net)
    assert r.ready and len(r.roads) == 3 and not phase_problems(net.levels, r.path.xyz)


@pytest.mark.parametrize(
    "providers",
    [
        {"floor": lambda x, y: []},
        {"road": lambda x, y: []},
        {"seam": lambda x, y: []},
        {"floor": lambda x, y: [(float("nan"), (0.0, 0.0))]},
        {"seam": lambda x, y: [(0.31, (0.01, 0.01))]},
        {"floor": lambda x, y: [(0.03, (0.26, 0.0))]},
        {"seam": lambda x, y: [(0.03, (0.0, 0.22))]},
        {"clear": lambda *args: False},
        {"clear": lambda *args: None},
        {"clear": lambda *args: 1},
        {"road": lambda x, y: [(7.0, (0.0, 0.0))]},
        {"levels": lambda x, y: [0.0] if x < 59.5 else []},
        {"levels": lambda x, y: [] if abs(x - 60) < 1.4 else [0.0]},
    ],
)
def test_evidence_cannot_be_substituted_or_extended_by_other_seams(providers):
    assert verified(**providers).levels(60.0, -2.48) == ()


def test_explicit_seam_survey_does_not_replace_a_different_level_or_supply_the_left_lane():
    net = verified(levels=lambda x, y: [9.0] if abs(x - 60) < 0.01 else [0.0])
    assert net.levels(60.0, -2.48) == (9.0,)
    assert verified().levels(60.0, 2.48) == ()
    assert verified().levels(60.0, -9.0) == ()
    assert verified().levels(60.0, -0.7) == ()
    with pytest.raises(ValueError, match="incomplete_survey"):
        verified(road=None)


def test_seam_does_not_guess_between_two_plausible_measured_floors():
    def overlap(x, y):
        return [(0.04, (0, 0)), (0.14, (0, 0))]

    assert verified(floor=overlap, seam=overlap).levels(60, -2.48) == ()


def test_chained_surveys_cannot_use_another_inferred_anchor():
    net = verified()
    with pytest.raises(ValueError, match="incomplete_survey"):
        SeamSurvey(net, floor=measured, seam=measured, road=measured, clear=lambda *a: True)


def test_native_first_survey_never_replaces_a_verified_route():
    net = verified(levels=lambda x, y: [] if abs(x - 60) < 0.48 and y < 12 else [0.0])
    survey = net.levels
    trace = []
    result = survey.plan(
        (5.0, -2.48), (125.0, -2.48), departure_radius=0.1, arrival_radius=0.1, trace=trace
    )
    # The bypass was already safe. A shorter one using seams must not displace it.
    assert result.ready and len(result.roads) == 5
    assert net.levels is survey and trace and not any(t.surveyed for t in trace)


@pytest.mark.parametrize("review", [True, False])
def test_survey_retries_only_with_original_closures_and_a_separate_budget(review):
    net = verified()
    survey = net.levels
    net.levels = survey.native
    trace = []
    result = survey.plan(
        (5.0, -2.48),
        (125.0, -2.48),
        departure_radius=0.1,
        arrival_radius=0.1,
        blocked_turns=[(0, 1, 4)],
        max_attempts=1,
        trace=trace,
        review=review,
    )
    assert result.ready and len(result.roads) == 3
    assert [t.surveyed for t in trace] == [False, True]
    assert [t.status for t in trace] == ["missing_surface", "ready"]
    assert net.levels is survey.native
    with pytest.raises(NoRoute, match="disconnected"):
        survey.plan(
            (5.0, -2.48),
            (125.0, -2.48),
            departure_radius=0.1,
            arrival_radius=0.1,
            blocked_roads=[(1, 2)],
            blocked_turns=[(0, 1, 4)],
        )


def test_swapped_surface_requires_new_survey():
    net = verified()
    survey = net.levels
    net.levels = flat
    with pytest.raises(ValueError, match="stale_survey"):
        survey.plan((5.0, -2.48), (125.0, -2.48))


def test_single_use_closures_are_applied_to_both_searches():
    survey = verified().levels
    with pytest.raises(NoRoute, match="disconnected"):
        survey.plan(
            (5.0, -2.48),
            (125.0, -2.48),
            departure_radius=0.1,
            arrival_radius=0.1,
            blocked_roads=(iter(pair) for pair in [(1, 2)]),
            blocked_turns=(iter(triple) for triple in [(0, 1, 4)]),
        )


def test_fold_is_attributed_to_the_turn_not_the_unavoidable_first_link():
    vertices = [(0, 0), (40, 0), (41, 0), (41, -50), (40, 45), (85, 45), (85, 0)]
    links = [(0, 1), (1, 2), (2, 3), (1, 4), (4, 5), (5, 6), (6, 2)]
    net = RoadNetwork(
        {i: (x, y, 0) for i, (x, y) in enumerate(vertices)}, [Road(*e) for e in links], flat
    )
    trace = []
    result = replan(
        net,
        (5.0, -2.48),
        net.edges[2].at(47),
        departure_radius=0.1,
        arrival_radius=0.1,
        trace=trace,
    )
    assert result.ready and trace[0].status == "lane_fold"
    assert trace[0].affected_turns == ((1, 2),)
    assert trace[1].edges == (0, 3, 4, 5, 6, 2)


def test_overlapping_exclusions_do_not_recheck_the_same_geometric_candidate(monkeypatch):
    vertices = [(0, 0), (30, 0), (60, 0), (90, 0), (120, 0), (30, 45), (90, 45)]
    links = [(0, 1), (1, 2), (2, 3), (3, 4), (1, 5), (5, 6), (6, 3)]

    def levels(x, y):
        if 43 < x < 47 or (72 < x < 76 and y < 8):
            return []
        return [0.0]

    net = RoadNetwork(
        {i: (x, y, 0) for i, (x, y) in enumerate(vertices)}, [Road(*e) for e in links], levels
    )
    original = net._search
    offered = []

    def observed(*args, **kwargs):
        result = original(*args, **kwargs)
        offered.append(tuple(result[0]))
        return result

    monkeypatch.setattr(net, "_search", observed)
    trace = []
    with pytest.raises(NoRoute, match="missing_surface"):
        replan(
            net, (5.0, -2.48), (115.0, -2.48), departure_radius=0.1, arrival_radius=0.1, trace=trace
        )
    assert len(offered) > len(set(offered))
    assert len(trace) == len(set(offered)) == 2
    assert {t.edges for t in trace} == set(offered)


@pytest.mark.parametrize("height,passed", [(0.849999, True), (0.85, False), (-0.85, False)])
def test_height_threshold_remains_strict_for_single_pass_iterators(height, passed):
    net = bypass(lambda x, y: iter([10.0, height, 12.0]))
    if passed:
        assert route(net).ready
    else:
        with pytest.raises(NoRoute, match="no_departure"):
            route(net)


def approach(levels=flat, offset=2.48):
    net = RoadNetwork(
        {i: (90 * i, 0, 0) for i in range(4)},
        [Road(i, i + 1, offset) for i in range(3)],
        levels,
    )
    target = (260.0, -offset)
    ride = replan(net, (5.0, -offset), target, departure_radius=0.1, arrival_radius=0.1)
    return net, ride, target


def test_stop_keeps_the_entry_and_uses_a_smooth_inward_shift_before_parking():
    net, ride, target = approach(lambda x, y: [0.0] if y >= -2.65 else [])
    ref = ride.path.xyz.copy()
    result = fit_stop(
        net,
        ride,
        target,
        parking=lambda x, y, z, yaw: bool(x <= 256.5 and -2.0 < y < -1.0),
        margin=0.6,
        arrival_radius=12,
        stop_heading=0,
    )
    assert result.ready and result.roads == ride.roads
    assert np.array_equal(ride.path.xyz, ref)
    assert np.array_equal(result.path.xyz[:60], ref[:60])
    assert np.allclose(result.path.xyz[-1], [255.0, -1.83, 0.0])
    assert np.max(result.path.xyz[:, 1]) <= -0.85
    assert result.transfer_m == pytest.approx(math.hypot(5.0, 0.65))
    assert not phase_problems(net.levels, result.path.xyz)
    speed = result.path.kmh / 3.6
    acc = np.diff(speed**2) / (2 * np.diff(result.path.along))
    assert speed[0] == speed[-1] == 0.0
    assert acc.max() <= 1.700001 and acc.min() >= -2.200001


@pytest.mark.parametrize("height", [None, 0.6, 8.0])
def test_stop_rejects_an_unsupported_or_stepped_approach_even_with_a_clear_endpoint(height):
    def levels(x, y):
        if 160 < x < 166 and y < -2.56:
            return [] if height is None else [height]
        return [0.0]

    net, ride, target = approach(levels)
    with pytest.raises(NoRoute, match="no_verified_stop"):
        fit_stop(net, ride, target, parking=lambda *args: True, arrival_radius=0.1)
    adjusted = fit_stop(net, ride, target, parking=lambda *args: True)
    assert adjusted.transfer_m == pytest.approx(0.65)


@pytest.mark.parametrize("result", [None, 1, "yes", False])
def test_a_parking_provider_must_confirm_the_slot(result):
    net, ride, target = approach()
    with pytest.raises(NoRoute, match="no_verified_stop"):
        fit_stop(net, ride, target, parking=lambda *args: result)


def test_stop_respects_goal_elevation_heading_lane_and_last_edge():
    net, ride, target = approach(offset=1.0)
    with pytest.raises(NoRoute, match="no_verified_stop"):
        fit_stop(net, ride, (*target, 2.0), parking=lambda *args: True)
    with pytest.raises(NoRoute, match="no_verified_stop"):
        fit_stop(net, ride, target, stop_heading=180, parking=lambda *args: True)
    with pytest.raises(NoRoute, match="no_verified_stop"):
        fit_stop(net, ride, target, parking=lambda x, y, z, hd: bool(y > -0.85))
    # A shorter chain must not treat a preceding edge as its own parking extension.
    short = RoadNetwork(
        {0: (0.0, 0.0, 0.0), 1: (60.0, 0.0, 0.0), 2: (80.0, 0.0, 0.0)},
        [Road(0, 1), Road(1, 2)],
        flat,
    )
    goal = (61.0, -2.48)
    near = replan(short, (5.0, -2.48), goal, departure_radius=0.1, arrival_radius=0.1)
    with pytest.raises(NoRoute, match="no_verified_stop"):
        fit_stop(short, near, goal, parking=lambda x, y, z, hd: bool(x < 60))


def test_stop_rejects_unverified_entry_and_revalidates_the_entire_ride():
    net = bypass()
    with pytest.raises(NoRoute, match="requires_review"):
        fit_stop(
            net, route(net, start_heading=90, review=True), (125.0, -2.48), parking=lambda *a: True
        )
    net, ride, target = approach()
    net.levels = lambda x, y: [] if abs(x - 15.05) < 0.002 else [0.0]
    with pytest.raises(NoRoute, match="no_verified_stop"):
        fit_stop(net, ride, target, parking=lambda *a: True, arrival_radius=0.1)


@pytest.mark.parametrize(
    "kwargs",
    [
        dict(margin=0.19),
        dict(margin=1.6),
        dict(margin=True),
        dict(margin=math.nan),
        dict(arrival_radius=301),
        dict(arrival_radius=-1),
        dict(lookback=14),
        dict(lookback=161),
        dict(parking=False),
    ],
)
def test_stop_rejects_invalid_clearance_and_search_budgets(kwargs):
    net, ride, target = approach()
    params = dict(parking=lambda *args: True)
    params.update(kwargs)
    with pytest.raises(ValueError, match="invalid_stop_budget"):
        fit_stop(net, ride, target, **params)

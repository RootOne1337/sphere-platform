"""Synthetic two-floor ward. No game assets, screenshots or device access."""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import pytest

from scripts.pilot.black_russia_interior import WalkMap
from scripts.pilot.black_russia_ward import Evidence, Phase, advance
from scripts.pilot.black_russia_ward_route import Hospital, Obstacle


def _layer(site, floor):
    # Two disconnected rectangles, connected only by conditional door hints.
    cells = [(x, y) for x in (*range(11), *range(22, 33)) for y in range(17)]
    index = {cell: i for i, cell in enumerate(cells)}
    xyz = np.array([(x * 0.16, y * 0.16, floor) for x, y in cells])
    links = np.full((len(cells), 8), -1, dtype=np.int32)
    for i, (x, y) in enumerate(cells):
        for j, (dx, dy) in enumerate(((1, 0), (0, 1), (-1, 0), (0, -1))):
            links[i, j] = index.get((x + dx, y + dy), -1)
    graph = WalkMap(xyz, links, np.ones(len(xyz)), 0.16)
    return graph, {
        "site": site,
        "walker": {"radius": 0.36},
        "beds": [
            {"center": (-0.56, 0.64, floor + 0.31), "stop": index[4, 4]},
            {"center": (-0.56, 3.04, floor + 0.31), "stop": index[4, 16]},
        ],
        "doors": [
            {"threshold": (2.56, y * 0.16, floor), "stops": [index[10, y], index[22, y]]}
            for y in (4, 12)
        ],
    }


def _layers():
    return {
        "hospital": _layer("hospital", 2500),
        "hospital_upper": _layer("hospital_upper", 2505),
    }


@pytest.fixture(scope="module")
def ward():
    return Hospital(_layers())


_START = (0.64, 0.64, 2501.04)
_END = (4.8, 0.64, 2501.04)
_FREE = Evidence(arc=0.15, free=(940, 400), hand=True, ready=True)
_BUSY = Evidence(arc=0.17, occupied=(941, 400), hand=True, start_y=235)
_DIRECT = [Evidence(arc=0.17, ward=True), _FREE, _BUSY, replace(_BUSY, arc=0.50, start_y=50)]
_RELEASE = Evidence(arc=1, free=(940, 400), hand=True, discharge_y=235)


def test_same_xy_different_floor_requires_correct_standing_height(ward):
    low = ward.locate(_START)
    high = ward.locate((0.64, 0.64, 2506.04))
    assert low.site == "hospital" and high.site == "hospital_upper"
    assert low.error < 1e-8 and high.error < 1e-8
    assert high.foot[2] - low.foot[2] == pytest.approx(5)
    with pytest.raises(ValueError, match="floor"):
        ward.locate(_START, expected="hospital_upper")
    with pytest.raises(ValueError, match="floor"):
        ward.plan(_START, [(*_END[:2], 2506.04)])


@pytest.mark.parametrize(
    "point", [(1, 2), (1, 2, float("nan")), (1, 1, 2500), (1, 1, 2503.54), (2.56, 0.64, 2501.04)]
)
def test_wrong_dimensions_lying_height_and_unsupported_door_gap(ward, point):
    with pytest.raises(ValueError):
        ward.locate(point)


def test_unique_local_bed_and_no_inference_from_health_or_empty_room(ward):
    match = ward.bedside(_START, _FREE)
    assert match.distance_xy == pytest.approx(1.2)
    assert match.runner_up_xy > match.distance_xy
    assert match.approach == match.position.foot
    for invalid in (Evidence(), _RELEASE, replace(_FREE, hand=False), replace(_BUSY, start_y=None)):
        with pytest.raises(ValueError, match="evidence"):
            ward.bedside(_START, invalid)
    for unsupported in ((0.64, 1.84, 2501.04), _END):
        with pytest.raises(ValueError, match="unique"):
            ward.bedside(unsupported, _BUSY)


def test_confirm_direct_arrival_then_allow_exactly_one_discharge(ward):
    bed, state = ward.recover(_DIRECT, _START)
    assert state.phase == Phase.HEALING and not state.offer_respawn
    assert bed.position.site == "hospital"
    released = advance(state, _RELEASE)
    assert released.offer_respawn
    assert not advance(released, _RELEASE).offer_respawn


@pytest.mark.parametrize(
    "history",
    [
        [],
        _DIRECT[1:],
        _DIRECT[:2],
        [_DIRECT[0], _BUSY],
        _DIRECT + [_RELEASE],
        [_DIRECT[0], _RELEASE, _FREE, _BUSY],
        [replace(_DIRECT[0], start_y=235), _FREE, _BUSY],
        [Evidence(choice=True), *_DIRECT],
        [_DIRECT[0], _FREE, replace(_BUSY, occupied=(500, 500))],
    ],
)
def test_direct_arrival_cannot_fabricate_missing_evidence(ward, history):
    with pytest.raises(ValueError):
        ward.recover(history, _START)


def test_walks_stop_at_door_and_need_independent_far_side_pose(ward):
    plan = ward.plan(_START, [_END])
    assert len(plan.legs) == 2
    first, last = plan.legs
    door = first.door
    assert door.threshold == (2.56, 0.64, 2500)
    assert first.walk[-1] == door.before
    assert last.walk[0] == door.reacquire and last.door is None
    assert plan.gap_metres == pytest.approx(1.92)
    assert plan.walk_metres == pytest.approx(2.24)
    assert all(math.dist(a, b) < 0.17 for leg in plan.legs for a, b in zip(leg.walk, leg.walk[1:]))
    with pytest.raises(ValueError, match="not confirmed"):
        ward.reacquire(door, (3.52, 0.64, 2501.04), observed=False)
    for wrong in [(1.6, 0.64, 2501.04), (3.52, 1.92, 2501.04), (3.52, 0.64, 2506.04)]:
        with pytest.raises(ValueError):
            ward.reacquire(door, wrong, observed=True)
    fix = ward.reacquire(door, (3.62, 0.64, 2501.04), observed=True)
    assert fix.component == plan.goal.component
    assert ward.reacquire(door, (4.48, 0.96, 2501.04), observed=True).component == fix.component
    with pytest.raises(ValueError):
        ward.reacquire(door, (3.52, 1.12, 2501.04), observed=True)


def test_parallel_leaf_closure_and_blocked_gap_change_choice_without_changing_map(ward):
    first = (2.56, 0.64, 2500)
    second = (2.56, 1.92, 2500)
    assert ward.plan(_START, [_END], closed=[first]).legs[0].door.threshold == second
    # The disc lies in the unwritten gap, far enough from both walking stops.
    obstruction = Obstacle(first, 0.17)
    assert ward.plan(_START, [_END], obstacles=(obstruction,)).legs[0].door.threshold == second
    with pytest.raises(ValueError, match="No same-floor"):
        ward.plan(_START, [_END], obstacles=[obstruction], closed=[second])
    with pytest.raises(ValueError, match="active floor"):
        ward.plan(_START, [_END], closed=[(*first[:2], 2505)])
    assert ward.plan(_START, [_END]).legs[0].door.threshold == first


def test_choose_only_reachable_measured_destinations(ward):
    near = (1.44, 0.64, 2501.04)
    assert ward.plan(_START, [_END, near]).goal.avatar == near
    blocked = Obstacle((1.44, 0.64, 2500), 0.18)
    alternate = ward.plan(_START, [near, _END], obstacles=[blocked])
    assert alternate.goal.avatar == _END
    assert all(
        math.dist(p[:2], blocked.foot[:2]) > 0.54 for leg in alternate.legs for p in leg.walk
    )
    with pytest.raises(ValueError, match="current pose"):
        ward.plan(near, [_END], obstacles=[blocked])
    with pytest.raises(ValueError, match="destination"):
        ward.plan(_START, [])


@pytest.mark.parametrize(
    "obstacle",
    [
        Obstacle((2.56, 0.64, 2505), 0.2),
        Obstacle((1.2, 0.64, 2500), -0.1),
        Obstacle((1.2, 0.64, 2500), float("nan")),
    ],
)
def test_bad_obstacle_cannot_silently_affect_another_layer(ward, obstacle):
    with pytest.raises(ValueError, match="obstruction"):
        ward.plan(_START, [_END], obstacles=[obstacle])


def test_profile_layer_swaps_and_displaced_doors_rejected():
    layers = _layers()
    layers["hospital_upper"][1]["scene_fingerprint"] = "other"
    with pytest.raises(ValueError, match="geometry"):
        Hospital(layers)
    layers = _layers()
    layers["hospital_upper"] = layers["hospital"]
    with pytest.raises(ValueError, match="floor"):
        Hospital(layers)
    layers = _layers()
    layers["hospital"][1]["doors"][0]["threshold"] = (4.5, 0.64, 2500)
    with pytest.raises(ValueError, match="geometry"):
        Hospital(layers)

"""Small independent surfaces for the mine chord planner."""

import math
from dataclasses import replace

import numpy as np
import pytest

from scripts.pilot.black_russia_interior import WalkMap
from scripts.pilot.black_russia_mine_floor import MineFloor
from scripts.pilot.black_russia_radar import Uncertain


def grid(*, wall=False, gate=False):
    points = np.array([[x * 0.20, y * 0.20, 11.0] for x in range(53) for y in range(27)])
    links = np.full((len(points), 8), -1, dtype=np.int32)
    for i, pt in enumerate(points):
        x, y = divmod(i, 27)
        for k, (dx, dy) in enumerate(
            ((1, 0), (0, 1), (-1, 0), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))
        ):
            if not (0 <= x + dx < 53 and 0 <= y + dy < 27):
                continue
            if (wall or gate) and min(x, x + dx) == 23 and dx and (wall or min(y, y + dy) < 20):
                continue
            links[i, k] = i + dx * 27 + dy
    return WalkMap(points, links, np.ones(len(points)), 0.2)


def test_empty_hall_and_bounded_strides():
    floor = MineFloor(grid())
    a = floor.step((0.4, 0.4), (10.0, 0.4))
    assert 5 <= a.length <= 5.8 and abs(a.bearing) < 1 and not a.retreat
    assert a.route_length == pytest.approx(9.6)
    b = floor.step((0.4, 0.4), (10.0, 0.4), limit=2.3)
    assert 2 <= b.length <= 2.3
    assert floor.locate((0.40, 0.41, 12.04)) == 2 * 27 + 2


@pytest.mark.parametrize("p", [(0.4, 0.41, 11.0), (0.4, 0.41, 14.4), (-4.0, 2.0, 12.04)])
def test_wrong_support(p):
    with pytest.raises(Uncertain):
        MineFloor(grid()).locate(p)


def test_duplicated_xy_even_at_a_different_height():
    w = grid()
    w.xyz[-1] = w.xyz[2] + [0.0, 0.0, 3.0]
    with pytest.raises(ValueError):
        MineFloor(w)


def test_no_bridge_or_long_edge_even_when_close_in_xy():
    w = grid()
    w.links[1, 0] = 400
    with pytest.raises(ValueError):
        MineFloor(w)
    w = grid()
    w.xyz[9, 2] += 0.36
    with pytest.raises(ValueError):
        MineFloor(w)


def test_directed_wall_rejects_near_target_even_with_free_support_on_both_sides():
    f = MineFloor(grid(wall=True))
    with pytest.raises(Uncertain, match="closed_link"):
        f.chord((4, 1), (5, 1))
    with pytest.raises(Uncertain, match="disconnected_marker"):
        f.path((1, 1), (4.8, 1))


def test_turn_at_measured_gate():
    f = MineFloor(grid(gate=True))
    start = (1.2, 0.6)
    target = (9.2, 1.2)
    assert f.path(start, target)[:, 1].max() >= 4.0
    for _ in range(9):
        nxt = f.step(start, target)
        f.chord(start, nxt.point)
        if start[0] < 4.8 <= nxt.point[0]:
            assert max(start[1], nxt.point[1]) >= 4.0
        start = nxt.point
        if math.dist(start, target) < 1.5:
            break
    assert math.dist(start, target) < 1.5


def test_runtime_block_does_not_mutate_atlas():
    g = grid()
    open_route = MineFloor(g)
    f = MineFloor(g, closed=[((4, 2.4), 0.6)])
    with pytest.raises(Uncertain):
        f.chord((2.0, 2.4), (6.0, 2.4))
    assert open_route.chord((2.0, 2.4), (6.0, 2.4)) == (1.0, False)
    assert np.all(g.clearance == 1)
    assert abs(f.step((1.0, 2.4), (8.0, 2.4)).bearing) > 8


def test_narrow_start_can_only_improve_and_shorten():
    w = grid()
    w.clearance[w.xyz[:, 0] < 0.6] = 0.36
    f = MineFloor(w)
    s = f.step((0.0, 2.0), (8.0, 2.0))
    assert s.retreat and s.length <= 2.65 and s.minimum == 0.36
    with pytest.raises(Uncertain):
        f.chord((2.0, 2.0), (0.0, 2.0))
    w.clearance[w.xyz[:, 0] < 1] = 0.36
    with pytest.raises(Uncertain):
        MineFloor(w).chord((0.0, 2.0), (2.0, 2.0))
    w.clearance[w.xyz[:, 0] < 0.05] = 0.48
    with pytest.raises(Uncertain):
        MineFloor(w).chord((0.0, 2.0), (2.0, 2.0))


def test_end_of_stride_keeps_reserve_before_a_pinch_point():
    w = grid()
    # Entire corridor is connected. A pure distance objective would stop at
    # the constriction and make small lateral errors costly on the next step.
    w.clearance[(w.xyz[:, 0] >= 5.2) & (w.xyz[:, 0] <= 6.4)] = 0.52
    f = MineFloor(w)
    assert f.chord((0.4, 2.0), (6.2, 2.0))[0] == 0.52
    assert f.step((0.4, 2.0), (10.0, 2.0)).point[0] < 5.2


def test_decline_short_tight_or_unknown():
    f = MineFloor(grid())
    for p, q in [((0, 0), (0.2, 0.2)), ((-5.0, 2.0), (1.0, 1.0)), ((1.0, 1.0), (50.0, 1.0))]:
        with pytest.raises(Uncertain):
            f.step(p, q)
    with pytest.raises(ValueError):
        f.step((0, 0), (4, 2), limit=7)
    with pytest.raises(Uncertain):
        f.chord((0.4, 1.0), (9.4, 2.0))
    with pytest.raises(ValueError):
        MineFloor(grid(), closed=[((1.0, 1.0), -1)])
    with pytest.raises(ValueError):
        MineFloor(replace(grid(), cell=float("nan")))


@pytest.mark.parametrize("p", [(0,), (float("nan"), 1.0), (float("inf"), 2.0), (1.0, 2.0, 3.0)])
def test_bad_points(p):
    with pytest.raises(ValueError):
        MineFloor(grid()).path(p, (1.0, 1.0))

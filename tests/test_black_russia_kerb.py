import math

import pytest

from scripts.pilot.black_russia_kerb import approach, parked
from scripts.pilot.black_russia_radar import Uncertain


def road(x, y):
    return [21] if -10 <= x <= 10 else []


@pytest.mark.parametrize("sign", [1, -1])
def test_points_follow_right_edge_in_both_directions(sign):
    pts, k = approach(road, [sign * 4, 0], [sign * 4, sign * 42], 21)
    assert pts[0] == (sign * 4, 0)
    assert 8 < sign * pts[-1][0] < 9
    assert pts[-1][0] == pts[-2][0]
    assert max(math.dist(a, b) for a, b in zip(pts, pts[1:])) < 4
    assert k.inspect(k.endpoint, k.heading)["within"]
    assert not k.inspect([0, sign * 42], k.heading)["within"]


def test_stopping_in_the_road_is_not_arrival():
    pts, k = approach(road, [4, 0], [4, 40], 21)
    frame = dict(xy=pts[-1], ms=100, dir=91, source="fit", kmh=0)
    second = dict(frame, ms=670)
    assert parked(k, [frame, second])
    assert not parked(k, [frame])
    for change in [
        dict(source="gps"),
        dict(xy=[5.0, 40]),
        dict(dir=-91),
        dict(kmh=1),
        dict(kmh=None),
        dict(ms=101),
    ]:
        assert not parked(k, [frame, dict(second, **change)])


@pytest.mark.parametrize(
    "fn",
    [
        lambda x, y: [21] if 30 < y < 52 else road(x, y),
        lambda x, y: [] if 13 < y < 21 else road(x, y),
        lambda x, y: [21] if 25 < y < 28 and x < 13 else road(x, y),
        lambda x, y: [41] if 25 < y < 30 else road(x, y),
    ],
)
def test_no_guess_at_intersections_and_gaps(fn):
    with pytest.raises(Uncertain):
        approach(fn, [4, 0], [4, 40], 21)


def test_reject_oncoming_lane_and_short_runout():
    with pytest.raises(Uncertain):
        approach(road, [-4, 0], [-4, 42], 21)
    with pytest.raises(Uncertain):
        approach(road, [4, 0], [4, 10], 21)

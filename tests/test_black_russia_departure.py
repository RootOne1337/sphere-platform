"""Known right-angled scooter bays, without game assets."""

import math

import numpy as np
import pytest

from scripts.pilot.black_russia_departure import departure, exit_bay
from scripts.pilot.black_russia_radar import Uncertain

LANE = [[0, 0], [90, 0], [110, 5]]


@pytest.mark.parametrize("heading", [76, 80, 90, 97, 104])
def test_short_forward_then_tangent_for_different_parked_headings(heading):
    route = np.asarray(exit_bay([18, -9], heading, LANE))
    delta = np.diff(route, axis=0)
    lengths = np.linalg.norm(delta, axis=1)
    assert 0 < lengths.min() and lengths.max() <= 26.001
    assert np.allclose(route[0], [18, -9]) and np.allclose(route[-1], LANE[-1])
    bearings = np.degrees(np.arctan2(delta[:, 1], delta[:, 0]))
    assert bearings[0] == pytest.approx(heading)
    assert abs(np.diff(bearings[:-1])).max() < 10.01
    assert np.min(np.diff(route[:, 1])) >= -1e-8
    assert np.max(route[:-1, 1]) < 1e-7
    assert np.allclose(route[-2], LANE[1])


@pytest.mark.parametrize(
    "p,heading",
    [
        ([18, 9], 90),
        ([18, -2], 90),
        ([18, -9], 0),
        ([18, -9], -90),
        ([18, -9], 125),
        ([18, -9], float("nan")),
        ([82, -9], 90),
        ([-28, -9], 90),
    ],
)
def test_wrong_lane_heading_or_unverified_merge(p, heading):
    with pytest.raises(Uncertain):
        exit_bay(p, heading, LANE)


def test_actual_different_parking_spots_connect_to_one_road():
    lane = [[910.31, 831.44], [810.4, 869.8], [803.4, 872.5]]
    for x, y, angle in [
        (881.84, 851.32, -116.29),
        (896.05, 845.99, -116.27),
        (886.35, 848.91, -104.13),
    ]:
        path = exit_bay([x, y], angle, lane)
        lengths = [math.dist(a, b) for a, b in zip(path, path[1:])]
        assert max(lengths) < 26.1
        assert path[-1] == lane[-1] and lengths[0] > 1


def test_departure_is_measured_direct_displacement_not_summed_distance():
    def row(ms, x, y, power=0, source="fit"):
        return dict(ms=ms, x=x, y=y, power=power, v=0, source=source)

    trace = [
        row(500, 0, 0),
        row(700, 0, 0, 1),
        row(3400, 6, 6),
        row(3500, 99, 99, source="gps"),
        row(3600, 8, 7),
        row(4400, 12, 9),
    ]
    assert departure(trace, before_ms=1200) == {
        "first_gas_ms": 1400,
        "away_10_ms": 4300,
        "away_15_ms": 5100,
    }
    assert departure(trace[:-1])["away_15_ms"] is None
    with pytest.raises(ValueError):
        departure(trace + trace[-1:])
    assert departure([row(100, 0, 0), row(110, 25, 25)])["away_10_ms"] is None

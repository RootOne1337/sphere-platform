"""Synthetic arrows and pin records, no game assets or device dependencies."""

import math
from dataclasses import replace

import cv2
import numpy as np
import pytest

from scripts.pilot import black_russia_mine_heading as mh
from scripts.pilot.black_russia_mine_target import Target
from scripts.pilot.black_russia_radar import Uncertain, wrap


def synthetic(
    degrees=0, *, tip=13.0, back=14.0, wing=13.0, notch=9.0, colour=(86, 196, 230), scale=8
):
    frame = np.zeros((1080, 1920, 3), np.uint8)
    block = np.zeros((42 * scale, 42 * scale, 3), np.uint8)
    corners = np.array([[tip, 0], [-back, wing], [-notch, 0], [-back, -wing]])
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    pts = (corners @ np.array([[c, -s], [s, c]]) + 21.2) * scale
    cv2.fillPoly(block, [np.int32(np.round(pts))], colour)
    frame[138:180, 138:180] = cv2.resize(block, (42, 42), interpolation=cv2.INTER_AREA)
    return frame


def pin():
    return Target("belt", 1270, 400, 22, 0.96, 0.98, False, "pin")


@pytest.mark.parametrize("theta", [-178, -112, -47, 0, 39, 90, 150, 179])
def test_three_branches_are_unwrapped_from_the_current_shape(theta):
    a = mh.read_arrow(synthetic(theta))
    assert a and abs(wrap(a.degrees - theta)) < 0.45
    assert a.coarse is not None and not a.recovered


def test_neighbour_is_support_only_and_cannot_bridge_two_gaps(monkeypatch):
    prior = mh.read_arrow(synthetic(90))

    def unavailable(_):
        raise Uncertain("ambiguous_hud_arrow")

    monkeypatch.setattr(mh, "mini_angle", unavailable)
    image = synthetic(93)
    assert mh.read_arrow(image) is None
    obs = mh.read_arrow(image, previous=prior, elapsed_s=0.1)
    assert obs and obs.recovered and obs.coarse is None
    assert obs.degrees == pytest.approx(93, abs=0.4)
    assert mh.read_arrow(image, previous=obs, elapsed_s=0.1) is None
    assert mh.read_arrow(synthetic(112), previous=prior, elapsed_s=0.1) is None
    for gap in (0, -0.1, 0.3, True, math.nan):
        assert mh.read_arrow(image, previous=prior, elapsed_s=gap) is None
    cv2.circle(image, (127, 127), 8, (86, 196, 230), -1)
    assert mh.read_arrow(image, previous=prior, elapsed_s=0.1) is None


def test_no_guess_on_missing_or_malformed_arrow():
    prior = mh.read_arrow(synthetic())
    for bad in (
        None,
        np.zeros((100, 100, 3), np.uint8),
        synthetic().astype(np.int8),
        np.zeros_like(synthetic()),
    ):
        assert mh.read_arrow(bad, previous=prior, elapsed_s=0.1) is None
    clipped = synthetic()
    clipped[150:160, 140:185] = 0
    assert mh.read_arrow(clipped, previous=prior, elapsed_s=0.1) is None


def test_raw_heading_is_not_already_in_world_xy_convention():
    arrow = mh.read_arrow(synthetic(90))
    assert mh.camera_yaw(0, arrow) == pytest.approx(90, abs=0.4)
    assert mh.camera_yaw(270, arrow) == pytest.approx(0, abs=0.4)
    assert mh.camera_yaw(30, None) is None
    for heading in (-0.1, 361, True, math.inf, math.nan):
        assert mh.camera_yaw(heading, arrow) is None


def test_pin_offset_is_left_positive_and_bounded():
    ref = pin()
    assert mh.marker_offset(replace(ref, x=960)) == pytest.approx(0)
    assert mh.marker_offset(ref) == pytest.approx(-18.91, abs=0.1)
    assert mh.marker_offset(replace(ref, x=650)) == pytest.approx(-mh.marker_offset(ref))
    assert mh.marker_offset(replace(ref, metres=15)) < mh.marker_offset(ref)
    for changes in (
        {"clipped": True},
        {"x": 1853},
        {"y": 979},
        {"score": 0.85},
        {"digit_score": 0.6},
        {"metres": None},
        {"metres": 6},
        {"metres": 29},
        {"evidence": "ore_zone"},
    ):
        assert mh.marker_offset(replace(ref, **changes)) is None


def test_turn_propagation_is_only_a_stationary_same_task_estimate():
    first = pin()
    second = replace(first)
    before = mh.read_arrow(synthetic(179))
    after = mh.read_arrow(synthetic(-178))

    def estimate(**changes):
        request = dict(
            first=first,
            second=second,
            before=before,
            after=after,
            expected="belt",
            stationary=True,
            elapsed_s=1.1,
        )
        return mh.turn_estimate(**(request | changes))

    hypothesis = estimate()
    assert hypothesis and hypothesis.carried_metres == 22
    assert hypothesis.offset_deg == pytest.approx(mh.marker_offset(first) + 3, abs=0.4)
    for changes in (
        {"stationary": False},
        {"elapsed_s": 9},
        {"expected": "ore"},
        {"after": None},
        {"second": first},
        {"second": replace(second, x=1200)},
        {"before": replace(before, recovered=True)},
    ):
        assert estimate(**changes) is None


def test_edge_gives_metres_only_for_matching_observations():
    first = replace(pin(), x=1853, y=411, clipped=True)
    second = replace(first, x=1852, y=414, evidence="compressed_pin")
    assert mh.edge_metres(first, second) == 22
    assert mh.marker_offset(first) is None
    assert mh.check_pair(first, second) is None
    assert mh.edge_metres(first, first) is None
    assert mh.edge_metres(first, None) is None
    for changes in (
        {"clipped": False},
        {"x": 1857},
        {"y": 423},
        {"kind": "ore"},
        {"digit_score": 0.85},
        {"metres": 23},
    ):
        assert mh.edge_metres(first, replace(second, **changes)) is None
    bottom = replace(first, x=1320, y=979)
    assert mh.edge_metres(bottom, replace(bottom, x=1321)) == 22

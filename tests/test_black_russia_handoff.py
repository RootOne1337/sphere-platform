import math

import numpy as np
import pytest

from scripts.pilot.black_russia_course import Course
from scripts.pilot.black_russia_handoff import splice_preview
from scripts.pilot.black_russia_radar import Uncertain

START = [[-7, 0], [-4, 0], [0, 0]]
NEXT = [[0, 0], [0.44, 0.02], [3.0, 0.0], [6, 0]]


def test_requires_a_reviewed_continuation_and_an_explicit_through_marker():
    for tail, kwargs in [(NEXT, {}), (None, {"through": True}), ([], {"through": False})]:
        old = np.array(START, dtype=float)
        pts = splice_preview(old, tail, **kwargs)
        assert np.array_equal(pts, old)
        assert not np.shares_memory(pts, old)


def test_clip_exact_distance_and_keep_sampled_turn_without_moving_first_leg():
    pts = splice_preview(START, NEXT, through=True)
    assert np.array_equal(pts[:3], START)
    assert np.allclose(pts[3], NEXT[1])
    assert np.allclose(pts[4], Course(NEXT, vehicle=True).at(0.85))
    assert math.isclose(Course(pts, vehicle=True).length, 7.85, abs_tol=1e-8)


def test_coincident_endpoint_not_doubled():
    pts = splice_preview(START, [[0, 0], [0.85, 0], [4, 0], [8, 0]], through=True)
    assert np.allclose(pts, [*START, [0.85, 0]])


@pytest.mark.parametrize(
    "old,new,why",
    [
        (START, [[0.25, 0], [6, 0]], "gap"),
        (START, [[0, 0], [0, 7]], "bend"),
        (START, [[0, 0], [-7, 0]], "bend"),
        (START, [[0, 0], [0.2, 0.22], [1.5, 0], [6, 0]], "bend"),
        ([[-5, 0], [-0.2, 0.16], [0, 0]], NEXT, "bend"),
        ([[-6, 0], [-1.2, 0], [0, 0.5], [0, 0]], NEXT, "bend"),
    ],
)
def test_unreviewed_gap_reversal_or_short_kink(old, new, why):
    with pytest.raises(Uncertain, match=why):
        splice_preview(old, new, through=True)


@pytest.mark.parametrize("value", [False, 1.1, 0.0, -0.1, float("inf"), float("nan"), "1"])
def test_preview_is_positive_and_bounded(value):
    with pytest.raises(Uncertain, match="invalid_preview"):
        splice_preview(START, NEXT, through=True, length=value)


def test_invalid_through_is_not_truthy():
    with pytest.raises(Uncertain, match="invalid_handoff"):
        splice_preview(START, NEXT, through="yes")


def test_result_is_still_budgeted():
    with pytest.raises(Uncertain, match="polyline_budget"):
        splice_preview([[i, 0] for i in range(-1050, 1)], NEXT, through=True)

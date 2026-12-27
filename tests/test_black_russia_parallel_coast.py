import math
from dataclasses import replace

import numpy as np
import pytest

from scripts.pilot.black_russia_course import Course
from scripts.pilot.black_russia_parallel_coast import parallel_coast
from scripts.pilot.black_russia_radar import Uncertain
from scripts.pilot.black_russia_rejoin import AtRest, rejoin

LANE = Course([(x, 0) for x in range(0, 301, 20)], vehicle=True)
LAST = dict(
    source="fit",
    meter="ocr",
    score=0.874,
    fine=0.95,
    turn=10.4,
    x=37.0,
    y=1.27,
    s=37.0,
    dir=1.9,
    v=26,
    ms=9876543,
)
A = AtRest(3200, (47.30, 1.54), 1.93, 4.3, 0.79, 0.84, 0, True)
B = replace(A, ms=3368, xy=(47.30, 1.535), heading=1.94)
HISTORY = (
    (0.594, 21, False, True),
    (1.578, 10, False, True),
    (2.531, 0, False, True),
    (3.516, 0, False, True),
    (4.500, 0, False, True),
)


def plan(course=LANE, last=LAST, first=A, second=B, **options):
    kwargs = dict(
        now_ms=3480,
        stopped_ms=3100,
        coast_history=HISTORY,
        verify=lambda xy: all(abs(y) < 2 for _, y in xy),
    )
    return parallel_coast(course, last, first, second, **(kwargs | options))


def test_displaced_only_exact_measured_origin_and_untouched_suffix():
    with pytest.raises(Uncertain, match="displaced"):
        rejoin(LANE, LAST, A, B, coast_history=HISTORY)
    seen = []
    result = plan(
        verify=lambda xy: seen.append(xy) is None,
        highway=((20, 200), (210, 300)),
    )
    assert result.route[0] == B.xy
    assert result.lateral == pytest.approx(1.535)
    assert result.along == pytest.approx(47.30)
    assert result.coast == pytest.approx(math.dist(B.xy, (37, 1.27)))
    assert len(seen) == 1
    assert seen[0] == result.route[: len(seen[0])]
    assert seen[0][-1][0] >= result.along + 22
    assert result.route[20] == pytest.approx((63.30, 0))
    assert result.route[21:] == tuple((x, 0) for x in range(80, 301, 20))
    path = Course(result.route, vehicle=True)
    assert np.all(path.delta[:, 0] > 0)
    assert math.degrees(math.atan2(*path.delta[0][::-1])) == pytest.approx(B.heading, abs=1.3)
    assert path.at(result.highway[0][0]) == pytest.approx([67.30, 0])
    assert path.at(result.highway[0][1]) == pytest.approx([200, 0])
    assert path.at(result.highway[1][0]) == pytest.approx([210, 0])
    assert path.at(result.highway[1][1]) == pytest.approx([300, 0])


def test_mirrored_side_and_wrapped_heading_on_westbound_road():
    road = Course([(150 - x, 20) for x in range(0, 301, 10)], vehicle=True)
    old = dict(LAST, x=113, y=21.27, dir=178.1)
    first = replace(A, xy=(102.70, 21.54), heading=-181.93, yaw=175)
    second = replace(B, xy=(102.70, 21.535), heading=178.06, yaw=175)
    r = plan(road, old, first, second, verify=lambda p: all(y >= 20 for _, y in p))
    assert r.route[0] == second.xy
    assert r.route[20] == pytest.approx((86.70, 20))


@pytest.mark.parametrize(
    "change",
    [
        dict(speed=None),
        dict(speed=1),
        dict(speed=False),
        dict(idle=False),
        dict(score=0.669),
        dict(detail=0.619),
        dict(score=True),
        dict(heading=math.nan),
        dict(yaw=17),
        dict(xy=(47.30, math.inf)),
        dict(xy=(47.30,)),
        dict(ms=True),
    ],
)
@pytest.mark.parametrize("index", [0, 1])
def test_both_stop_fixes_must_be_measured(index, change):
    pair = [A, B]
    pair[index] = replace(pair[index], **change)
    with pytest.raises(Uncertain):
        plan(LANE, LAST, *pair, verify=lambda _: pytest.fail("untrusted fix"))


@pytest.mark.parametrize(
    "updates",
    [
        dict(stopped_ms=A.ms),
        dict(stopped_ms=A.ms + 5),
        dict(stopped_ms=True),
        dict(now_ms=B.ms - 1),
        dict(now_ms=B.ms + 501),
        dict(now_ms=math.inf),
        dict(first=replace(A, ms=B.ms - 74)),
        dict(first=replace(A, ms=B.ms)),
        dict(first=replace(A, ms=1200), stopped_ms=1199),
    ],
)
def test_freshness_barrier_and_distinct_captures(updates):
    with pytest.raises(Uncertain, match="stale_rest"):
        plan(**updates)


@pytest.mark.parametrize(
    "changes",
    [
        dict(source="gps"),
        dict(meter="radar"),
        dict(score=0.679),
        dict(fine=0.599),
        dict(v=None),
        dict(v=False),
        dict(v=26.0),
        dict(v=41),
        dict(v=17),
        dict(v=21),
        dict(x=math.inf),
        dict(y=1.86),
        dict(s=math.nan),
        dict(turn=math.nan),
    ],
)
def test_previous_gates_are_never_weakened(changes):
    with pytest.raises(Uncertain):
        plan(last=LAST | changes, verify=lambda _: pytest.fail("untrusted prior"))


@pytest.mark.parametrize(
    "history",
    [
        None,
        HISTORY[:3],
        (HISTORY[0], (1.578, None, False, True), *HISTORY[2:]),
        (HISTORY[0], (1.578, 10, True, True), *HISTORY[2:]),
        (*HISTORY[:-1], (4.5, 0, False, False)),
        (HISTORY[0], (1.578, 22, False, True), *HISTORY[2:]),
        (
            (0.35, 20, False, True),
            (0.95, 9, False, True),
            (1.6, 0, False, True),
            (2.3, 0, False, True),
        ),
        (
            (1.0, 26, False, True),
            (2.0, 20, False, True),
            (3.0, 8, False, True),
            (4.0, 0, False, True),
            (5.0, 0, False, True),
        ),
    ],
)
def test_release_is_required_even_inside_ordinary_braking_distance(history):
    with pytest.raises(Uncertain):
        plan(coast_history=history)


@pytest.mark.parametrize(
    "changes",
    [dict(y=-1.10), dict(y=0.20), dict(y=1.08), dict(dir=-1.2), dict(turn=12.1)],
)
def test_pushes_and_crossings_are_separate_from_displaced(changes):
    with pytest.raises(Uncertain, match="parallel_push"):
        plan(last=LAST | changes)


def test_side_impact_outside_the_original_reach_keeps_that_refusal():
    with pytest.raises(Uncertain, match="outside_carry"):
        plan(last=LAST | dict(y=-1.24))


def test_one_stop_position_moved_or_rotated_even_if_stationary_pair_gate_passes():
    with pytest.raises(Uncertain, match="parallel_push"):
        plan(first=replace(A, xy=(47.3, 1.74)))
    with pytest.raises(Uncertain, match="parallel_push"):
        plan(first=replace(A, heading=6.42))


@pytest.mark.parametrize(
    "offset,reason", [(1.25, "not_parallel_coast"), (1.801, "outside_parallel")]
)
def test_narrow_scope(offset, reason):
    xy = (47.3, offset)
    with pytest.raises(Uncertain, match=reason):
        plan(first=replace(A, xy=xy), second=replace(B, xy=xy))


def test_original_turn_and_revisited_street_cannot_be_shortcut():
    bent = Course(
        [(0, 0), (35, 0), (53, 0), (53.2, 0.06), (53.5, 0), (80, 0), (110, 0)], vehicle=True
    )
    with pytest.raises(Uncertain, match="curved_carry"):
        plan(course=bent)
    revisit = Course([(0, 0), (35, 0), (65, 0), (85, 0), (85, 3), (45, 3), (25, 3)], vehicle=True)
    with pytest.raises(Uncertain, match="parallel_ambiguous"):
        plan(course=revisit)


def test_short_tail_and_invalid_highway_fail_before_survey():
    with pytest.raises(Uncertain, match="outside_parallel"):
        plan(course=Course([(0, 0), (35, 0), (67, 0)], vehicle=True))
    with pytest.raises(Uncertain, match="highway_range"):
        plan(highway=((10, 106), (90, 190)), verify=lambda _: pytest.fail("bad highway"))


@pytest.mark.parametrize("verdict", [False, None, 1, "yes", np.bool_(True)])
def test_exact_positive_verification_is_mandatory(verdict):
    with pytest.raises(Uncertain, match="parallel_unverified"):
        plan(verify=lambda _: verdict)
    with pytest.raises(Uncertain, match="parallel_unverified"):
        plan(verify=None)


def test_block_in_unchanged_review_buffer_rejects_the_whole_merge():
    with pytest.raises(Uncertain, match="parallel_unverified"):
        plan(verify=lambda xy: not any(x0 < 67 < x1 for (x0, _), (x1, _) in zip(xy, xy[1:])))

import math
from dataclasses import replace

import pytest

from scripts.pilot.black_russia_course import Course
from scripts.pilot.black_russia_radar import Uncertain
from scripts.pilot.black_russia_rejoin import AtRest, coast_distance, rejoin

LANE = Course([(x, 0) for x in range(0, 301, 20)], vehicle=True)
LAST = dict(
    x=37.0, y=0.22, s=37.0, dir=-0.5, v=30, meter="ocr", source="fit", score=0.84, fine=0.78
)
A = AtRest(3200, (49.1, 0.14), 0.2, 0.3, 0.81, 0.82, 0, True)
B = replace(A, ms=3460, xy=(49.2, 0.13))


def test_coast_merges_and_keeps_right_of_waypoints():
    r = rejoin(LANE, LAST, A, B, highway=((55.0, 255.0),))
    assert r.along == pytest.approx(49.2)
    assert r.lateral == pytest.approx(0.13)
    assert 12.1 < r.coast < 12.3
    assert r.route[0] == B.xy
    assert r.route[1] == pytest.approx((53.2, 0))
    assert r.route[-1] == (300, 0)
    assert len(r.highway) == 1
    q = Course(r.route, vehicle=True)
    lo, hi = r.highway[0]
    assert q.at(lo) == pytest.approx([55.0, 0])
    assert q.at(hi) == pytest.approx([255.0, 0])


@pytest.mark.parametrize(
    "change",
    [
        dict(ms=3200),
        dict(ms=3200 + 2101),
        dict(speed=None),
        dict(speed=1),
        dict(speed=False),
        dict(idle=False),
        dict(detail=0.4),
        dict(score=0.4),
        dict(heading=5.0),
        dict(yaw=-6.0),
        dict(xy=(50.0, 0.14)),
        dict(xy=(math.nan, 0.5)),
    ],
)
def test_never_resume_without_two_distinct_clear_rest_frames(change):
    with pytest.raises(Uncertain):
        rejoin(LANE, LAST, A, replace(B, **change))


@pytest.mark.parametrize(
    "change",
    [
        dict(source="gps"),
        dict(meter="radar"),
        dict(v=4),
        dict(s=302),
        dict(v=None),
        dict(v=48),
        dict(fine=0.45),
        dict(dir=16.0),
        dict(y=2.1),
        dict(score=float("nan")),
    ],
)
def test_disallow_long_drift_on_weak_or_incompatible_previous(change):
    with pytest.raises(Uncertain):
        rejoin(LANE, dict(LAST, **change), A, B)


def test_too_far_to_side_and_backwards():
    for xy in [(49.0, 2.15), (34.6, 0.0), (57.0, 0.0), (49.2, 1.56)]:
        with pytest.raises(Uncertain):
            rejoin(LANE, LAST, replace(A, xy=xy), replace(B, xy=xy))


def test_shortened_highway_falls_back_to_local_speed():
    r = rejoin(LANE, LAST, A, B, highway=((12.0, 112.0), (160.0, 243.0)))
    assert len(r.highway) == 1
    assert r.highway[0][1] - r.highway[0][0] == pytest.approx(83.0)
    with pytest.raises(Uncertain):
        rejoin(LANE, LAST, A, B, highway=((180.0, 299.0), (30.0, 148.0)))


def test_long_run_out_on_curve_cannot_cut_across_return():
    p = Course([(20, 0), (39, 0), (43, 1.4), (47, 0), (65, 0)], vehicle=True)
    with pytest.raises(Uncertain, match="curved_carry"):
        rejoin(p, dict(LAST, s=17), A, B)


def test_exit_starts_in_bend():
    p = Course([(30, 0), (50, 0), (50, 20), (70, 20)], vehicle=True)
    with pytest.raises(Uncertain):
        rejoin(p, dict(LAST, s=17, x=47), A, B)


def test_short_drift_with_low_detail_needs_two_good_new_locks():
    r = rejoin(LANE, dict(LAST, s=46, x=46, meter="radar", fine=0.4), A, B)
    assert r.along == pytest.approx(49.2)


MEASURED = (
    (0.50, 29, False, True),
    (1.422, 21, False, True),
    (2.328, 12, False, True),
    (3.219, 3, False, True),
    (4.157, 0, False, True),
    (5.047, 0, False, True),
    (6.000, 0, False, True),
)


def resume(extra=19.716, *, samples=MEASURED, end=None, **changes):
    last = dict(LAST, v=27, turn=-3.81)
    last.update(changes)
    position = replace(A, xy=(37 + extra, 0.22))
    second = replace(position, ms=B.ms) if end is None else end
    return rejoin(LANE, last, position, second, coast_history=samples)


def test_integrated_run_out_when_braking_is_slow():
    assert coast_distance(27, MEASURED) == pytest.approx(16.69, abs=0.01)
    assert resume().coast == pytest.approx(19.716)
    with pytest.raises(Uncertain, match="outside_carry"):
        resume(samples=None)
    with pytest.raises(Uncertain, match="outside_carry"):
        resume(20.3)
    with pytest.raises(Uncertain, match="outside_carry"):
        resume(14.1)


@pytest.mark.parametrize(
    "change",
    [
        dict(v=17),
        dict(v=41),
        dict(meter="radar"),
        dict(score=0.61),
        dict(fine=0.38),
        dict(turn=7),
        dict(dir=7),
        dict(turn=math.nan),
        dict(source="gps"),
    ],
)
def test_integration_cannot_grant_a_weak_start(change):
    with pytest.raises(Uncertain):
        resume(19.74, **change)


@pytest.mark.parametrize(
    "index, replacement",
    [
        (0, (0.25, 50, False, True)),
        (0, (0.50, 31, False, True)),
        (0, (1.1, 25, False, True)),
        (1, (1.422, 21, True, True)),
        (1, (1.422, 21, False, False)),
        (1, (1.422, 30, False, True)),
        (1, (1.422, 2, False, True)),
        (2, (2.328, None, False, True)),
        (2, (2.328, True, False, True)),
        (2, (2.328, 12, 0, True)),
        (2, (2.328, 12, False, 1)),
        (2, (2.328, 12, False)),
        (2, (math.nan, 12, False, True)),
        (2, (1.422, 12, False, True)),
        (2, (2.85, 12, False, True)),
        (4, (4.157, -1, False, True)),
        (5, (5.047, 1, False, True)),
        (6, (6, 8, False, True)),
    ],
)
def test_untrusted_or_nonmonotonic_release_history(index, replacement):
    trace = list(MEASURED)
    trace[index] = replacement
    with pytest.raises(Uncertain, match="invalid_coast"):
        resume(samples=trace)


def test_integral_cannot_grant_an_unbounded_join_or_incomplete_stop():
    with pytest.raises(Uncertain, match="incomplete_coast"):
        resume(samples=MEASURED[:5])
    long = [(t, v, False, True) for t, v in zip(range(1, 8), [31, 29, 25, 12, 4, 0, 0])]
    with pytest.raises(Uncertain, match="outside_carry"):
        resume(25.1, samples=long, v=31)
    with pytest.raises(Uncertain, match="unstable_rest"):
        resume(end=B)
    assert resume(6, samples=[]).coast == pytest.approx(6)


def short_start(side=1):
    radius = 6.0
    points = [(-3.0, 0.0), (0.0, 0.0)]
    for i in range(1, 11):
        a = 0.05 * i
        points.append((radius * math.sin(a), side * radius * (1.0 - math.cos(a))))
    x, y = points[-1]
    points.append((x + 30 * math.cos(0.5), y + side * 30 * math.sin(0.5)))
    lane = Course(points, vehicle=True)
    ref = dict(LAST, x=0.0, y=-0.12 * side, s=3.0, dir=-11 * side, v=1, road="stop")
    first = replace(A, xy=(0.0, -0.12 * side), heading=-11 * side, yaw=-9 * side)
    second = replace(first, ms=first.ms + 200)
    return lane, ref, first, second


@pytest.mark.parametrize("side", [-1, 1])
def test_slow_arc_keeps_the_tail_and_no_extra_motorway(side):
    course, last, a, b = short_start(side)
    with pytest.raises(Uncertain, match="rejoin_angle"):
        rejoin(course, last, a, b)
    r = rejoin(course, last, a, b, recover_curve=True)
    assert r.join_m == 2.0
    assert r.route[1] == pytest.approx(course.at(5))
    assert r.route[-1] == pytest.approx(course.points[-1])
    assert len(r.route) > 3 and not r.highway


@pytest.mark.parametrize(
    "change",
    [
        dict(v=6),
        dict(road="watch"),
        dict(dir=0),
        dict(meter="radar"),
        dict(score=0.60),
        dict(fine=0.65),
        dict(x=-1.05),
    ],
)
def test_no_curve_exception_without_measured_slow_brake(change):
    course, last, a, b = short_start()
    with pytest.raises(Uncertain):
        rejoin(course, dict(last, **change), a, b, recover_curve=True)


def test_short_arc_needs_agreement_and_cannot_turn_across_sharp_corner():
    c, last, a, b = short_start()
    with pytest.raises(Uncertain):
        rejoin(c, last, replace(a, detail=0.65), b, recover_curve=True)
    with pytest.raises(Uncertain):
        rejoin(c, last, a, b, recover_curve=1)
    kink = Course([(-3.0, 0.0), (1.0, 0.0), (11.0, 5.0), (50.0, 24.5)], vehicle=True)
    with pytest.raises(Uncertain):
        rejoin(kink, last, a, b, recover_curve=True)
    with pytest.raises(Uncertain):
        rejoin(c, last, replace(a, xy=(0.0, -0.38)), b, recover_curve=True)

import math
from dataclasses import replace

import pytest

from scripts.pilot.black_russia_course import Course
from scripts.pilot.black_russia_radar import Uncertain
from scripts.pilot.black_russia_rejoin import AtRest, rejoin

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

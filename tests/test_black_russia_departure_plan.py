"""Synthetic corridors for scooter departure selection."""

from dataclasses import replace

import numpy as np
import pytest

from scripts.pilot.black_russia_clearance import ObjectBox
from scripts.pilot.black_russia_course import Course
from scripts.pilot.black_russia_departure_plan import assess_departure, prefer_exit
from scripts.pilot.black_russia_radar import Uncertain
from scripts.pilot.black_russia_ride import Envelope


def road(y=0.0):
    return Envelope(Course([(x, y * min(1, x / 20)) for x in range(0, 141, 5)], vehicle=True), 30)


def assess(env, **kwargs):
    return assess_departure(env, **(dict(distance=85, available=24, heading=0, camera=0) | kwargs))


def test_radial_plan_is_separate_from_elapsed_and_cap():
    first = road()
    untouched = first.cap.copy()
    normal = assess(first)
    assert 10 < normal.eta < 19 and normal.spare > 0 and normal.travel == 85
    assert np.array_equal(untouched, first.cap)
    first.cap[:] = np.minimum(first.cap, 11)
    slow = assess(first)
    assert slow.spare < 0 and slow.eta > normal.eta
    assert prefer_exit([slow, normal]) == 1
    with pytest.raises(Uncertain, match="budget"):
        prefer_exit([slow])
    with pytest.raises(Uncertain, match="budget"):
        prefer_exit([])


@pytest.mark.parametrize(
    "bad",
    [
        dict(camera=14),
        dict(camera=True),
        dict(heading=float("nan")),
        dict(distance=9),
        dict(distance=164),
        dict(available=0),
        dict(available=31),
        dict(available=False),
    ],
)
def test_bad_parameters(bad):
    with pytest.raises(Uncertain):
        assess(road(), **bad)


def test_fold_and_touch():
    p = Envelope(
        Course([(0, 0), (30, 0), (60, 0), (85, 0), (84, 1), (57, 1), (28, 1), (2, 1)], vehicle=True)
    )
    with pytest.raises(Uncertain, match="radius"):
        assess(p)
    with pytest.raises(Uncertain, match="direction"):
        assess(road(), heading=180, camera=180)


def test_cost_needs_evidence_in_both_views():
    b = ObjectBox(3, 0.8, 896, 380, 973, 466)
    clear = assess(road())
    one = assess(road(), observations=((b,), ()))
    straight = assess(road(), observations=((b,), (b,)))
    right = assess(road(-8.0), observations=((b,), (b,)))
    assert one.penalty == clear.penalty == 0
    assert right.penalty < straight.penalty and straight.side_conflicts > 0
    assert prefer_exit([straight, right]) == 1
    assert prefer_exit([one, straight]) == 0


@pytest.mark.parametrize(
    "obs",
    [
        [(), ()],
        ((None,), ()),
        ((ObjectBox(3, 0.99, 282, 360, 281, 610),), ()),
        ((ObjectBox(2, np.nan, 282, 360, 584, 610),), ()),
        ((),),
    ],
)
def test_broken_observation(obs):
    with pytest.raises(Uncertain):
        assess(road(), observations=obs)


def test_refuse_loop_even_if_quick():
    p = assess(road())
    assert prefer_exit([replace(p, max_retreat=4.2), p]) == 1
    for v in [replace(p, eta=float("nan")), None]:
        with pytest.raises(Uncertain):
            prefer_exit([v])


def test_crossing_can_penalize_a_trajectory_before_the_centre_is_covered():
    left = ObjectBox(3, 0.4, 598, 411, 667, 459)
    later = ObjectBox(3, 0.45, 681, 408, 748, 454)
    q = assess(road(), observations=((left,), (later,)))
    assert q.penalty > 0
    assert assess(road(), observations=((later,), (left,))).penalty == 0
    assert assess(road(), observations=((left, left), (later,))).penalty == 0


def test_do_not_mix_distances_or_lease_budgets():
    p = assess(road())
    for bad in [replace(p, distance=83.0), replace(p, available=26)]:
        with pytest.raises(Uncertain, match="comparison"):
            prefer_exit([p, bad])
    for bad in [
        replace(p, distance=96),
        replace(p, travel=50),
        replace(p, eta=0),
        replace(p, side_conflicts=True),
    ]:
        with pytest.raises(Uncertain, match="options"):
            prefer_exit([bad])


def test_no_observation_is_permission_to_accelerate():
    p = road()
    p.cap[9] = np.nan
    with pytest.raises(Uncertain, match="limits"):
        assess(p)

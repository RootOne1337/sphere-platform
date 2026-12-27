"""Neutral wait during a turn. Synthetic measurements in local metres."""

import math

import pytest

from scripts.pilot.black_russia_clearance import ObjectBox
from scripts.pilot.black_russia_course import Projection
from scripts.pilot.black_russia_field import Pose
from scripts.pilot.black_russia_scooter import Scooter

PERSON = ObjectBox(0, 0.81, 866, 381, 919, 554)
CROSS = ObjectBox(2, 0.3, 424, 408, 656, 546)


def path(side=1):
    return [(6 * math.sin(v * 0.05), side * 6 * (1 - math.cos(v * 0.05))) for v in range(31)] + [
        (6.1, side * 27)
    ]


def pose(s, angle=0, yaw=0, side=1, broad=False):
    return Pose(
        (6 * math.sin(s / 6), side * 6 * (1 - math.cos(s / 6))),
        side * yaw,
        0.90,
        0.86,
        angle * side - 90,
        broad,
    )


def stop_at_bend(side=1, wait=True):
    a = Scooter(None, path(side), pose(0), execute=True, road_model=object(), wait_for_clear=wait)
    for ms, s, v, angle, objects in [
        (0, 0, 0, 0, ()),
        (145, 0, 0, 0, ()),
        (283, 0, 0, 0, ()),
        (425, 0.3, 6, 0, ()),
        (570, 0.67, 9, 0, ()),
        (710, 1.1, 10, 3, ()),
        (846, 1.48, 10, 6, (PERSON,)),
        (1000, 1.86, 8, 7, (PERSON,)),
        (1160, 2.1, 0, 12, (PERSON,)),
    ]:
        boxes = (
            objects
            if side == 1
            else tuple(
                ObjectBox(b.label, b.score, 1920 - b.right, b.top, 1920 - b.left, b.bottom)
                for b in objects
            )
        )
        a.decide(ms, pose(s, angle, side=side), None, "fit", Projection(s, 0), v, boxes=boxes)
    return a


def sample(a, t, side=1, *, objects=(), speed=0, src="fit", s=2.1, angle=12, yaw=0, broad=False):
    return a.decide(
        t, pose(s, angle, yaw, side, broad), None, src, Projection(s, 0), speed, boxes=objects
    )


@pytest.mark.parametrize("side", [-1, 1])
def test_both_turns_keep_original_brake_and_require_independent_final_check(side):
    a = stop_at_bend(side)
    assert [r["road"] for r in a.rows[-3:]] == ["coast", "brake", "wait"]
    assert [r["power"] for r in a.rows[-3:]] == [0, -1, 0]
    for i in range(5):
        sample(a, 1320 + i * 160, side)
        assert a.rows[-1]["cmd"] == 0
    assert a.rows[-1]["bend_pause"] == "ready"
    sample(a, 2120, side)
    assert a.rows[-1]["bend_pause"] == "release"
    assert a.rows[-1]["target"] <= 17
    assert a.rows[-1]["power"] == 1 and not a.finished


def test_person_can_stay_or_cross_back_into_qualified_view():
    a = stop_at_bend()
    for i in range(5):
        sample(a, 1320 + i * 160)
    assert a.rows[-1]["bend_pause"] == "ready"
    sample(a, 2120, objects=(CROSS,))
    assert a.rows[-1]["bend_pause"] == "wait" and a.bend_pause.count == 0
    for t in range(2280, 5410, 160):
        sample(a, t, objects=(PERSON,))
    assert a.finished and a.status == "road_obstacle"
    assert all(r["cmd"] == 0 for r in a.rows if r["ms"] >= 1160)


@pytest.mark.parametrize(
    "change",
    [
        {"speed": 1},
        {"speed": None},
        {"src": "alignment"},
        {"s": 2.5},
        {"angle": 17},
        {"yaw": 6},
        {"broad": True},
        {"late": True},
    ],
)
def test_turn_pause_closes_on_drift_or_lost_evidence(change):
    a = stop_at_bend()
    sample(a, 1320)
    assert a.bend_pause is not None
    sample(
        a, 1690 if "late" in change else 1480, **{k: v for k, v in change.items() if k != "late"}
    )
    assert a.finished and a.status == "road_obstacle"
    assert a.rows[-1]["power"] == 0


def test_no_wait_opt_in_no_restart():
    a = stop_at_bend(wait=False)
    assert a.finished and a.status == "road_obstacle" and a.bend_pause is None

from types import SimpleNamespace as SN

import pytest

from scripts.pilot.black_russia_arc_view import _track, outside_walker
from scripts.pilot.black_russia_clearance import ObjectBox
from scripts.pilot.black_russia_course import Course


def scene(side=1):
    course = Course(
        [
            (x, side * y)
            for x, y in [
                (0, 0),
                (0.7, 0.8),
                (1.2, 1.8),
                (2.0, 3.8),
                (2.6, 7),
                (2.7, 11),
                (2.4, 15),
                (2.0, 22),
            ]
        ],
        vehicle=True,
    )
    p = SN(xy=(0.0, 0.0), yaw=0.0, luma=0.76, detail=0.8, broad=False)
    pr = SN(along=0.0, lateral=0.1)

    def rect(i):
        center = 960 - side * (270 + 19 * i)
        return (0, 0.85, center - 20, 386, center + 20, 506)

    nx, ny = _track(rect(0), p.xy, p.yaw)
    rows = []
    for i in range(4, 0, -1):
        yaw = -side * i * 3
        dx, dy = _track(rect(i), (0, 0), yaw)
        rows.append(
            dict(
                ms=1000 - 150 * i,
                road="watch",
                meter="ocr",
                source="fit",
                v=9,
                power=0,
                score=0.74,
                fine=0.76,
                off=0.2,
                s=-0.35 * i,
                turn=23 * side,
                objects=[rect(i)],
                x=nx - dx,
                y=ny - dy,
                yaw=yaw,
            )
        )
    return dict(
        course=course,
        rows=rows,
        t=1000,
        p=p,
        heading=33 * side,
        turn=24 * side,
        projection=pr,
        speed=8,
        boxes=[ObjectBox(*rect(0))],
    )


@pytest.mark.parametrize("side", [-1, 1])
def test_one_confirmed_flank_both_bends(side):
    data = scene(side)
    assert data["boxes"][0].risk(-33 * side)
    b, gap = outside_walker(**data)
    assert b is data["boxes"][0]
    assert 3.2 < gap < 3.4


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("speed", None),
        ("speed", 5),
        ("speed", 16),
        ("turn", -24),
        ("turn", 13),
        ("heading", 52),
        ("heading", 12),
        ("t", 1280),
    ],
)
def test_bad_speed_yaw_or_temporal_support(key, value):
    data = scene()
    data[key] = value
    assert outside_walker(**data) is None


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("x", 14.0),
        ("power", -1),
        ("v", 22),
        ("meter", "contrast"),
        ("road", "brake"),
        ("source", "flow"),
        ("turn", -15),
        ("off", 1.01),
        ("fine", 0.42),
        ("s", 0.6),
        ("ms", 590),
        ("objects", []),
    ],
)
def test_history_breaks(key, value):
    data = scene()
    data["rows"][-2][key] = value
    assert outside_walker(**data) is None


def test_competing_tracks_and_blocker():
    data = scene()
    data["rows"][0]["objects"] *= 2
    assert outside_walker(**data) is None
    data = scene()
    data["boxes"].append(ObjectBox(2, 0.98, 580, 310, 1340, 701))
    assert outside_walker(**data) is None


def test_unconfirmed_motion_and_no_bend():
    data = scene()
    data["rows"].pop()
    assert outside_walker(**data) is None
    data = scene()
    data["course"] = Course([(0.0, 0.0), (25.0, 0.0)], vehicle=True)
    assert outside_walker(**data) is None


@pytest.mark.parametrize("case", ["weak", "broad", "offset", "side", "low", "other"])
def test_pose_and_box_quality(case):
    data = scene()
    if case == "weak":
        data["p"].luma = 0.42
    if case == "broad":
        data["p"].broad = True
    if case == "offset":
        data["projection"].lateral = -1.24
    if case == "side":
        data["boxes"] = [ObjectBox(0, 0.85, 1210, 386, 1250, 506)]
    if case == "low":
        data["boxes"] = [ObjectBox(0, 0.59, 670, 386, 710, 506)]
    if case == "other":
        data["boxes"] = [ObjectBox(3, 0.85, 670, 386, 710, 506)]
    assert outside_walker(**data) is None


def turning():
    a = scene()
    a["course"] = Course(
        [
            (0, 0),
            (0.53, 0.87),
            (0.89, 1.84),
            (1.2, 2.77),
            (1.32, 3.8),
            (1.3, 4.78),
            (1.13, 5.75),
            (0.5, 8.7),
            (-1.0, 18.0),
        ],
        vehicle=True,
    )
    a.update(heading=49.9, turn=23.0, speed=5)
    a["rows"][-1].update(road="coast", objects=[(0, 0.84, 570, 377, 617, 494)])
    a["boxes"] = [ObjectBox(0, 0.6, 649, 377, 709, 494)]
    return a


def test_receding_turn_neutral_is_bounded():
    from scripts.pilot.black_russia_arc_view import receding_bend

    a = turning()
    a["pr"] = a.pop("projection")
    assert receding_bend(**a)
    a["rows"][-2]["arc_hold"] = True
    assert not receding_bend(**a)


@pytest.mark.parametrize(
    "case", ["stop", "fast", "low", "near", "two", "cross", "uncertain", "slow", "tracked"]
)
def test_never_defer_unverified_or_close(case):
    from scripts.pilot.black_russia_arc_view import receding_bend

    a = turning()
    a["pr"] = a.pop("projection")
    if case == "stop":
        a["rows"][-1]["road"] = "stop"
    if case == "fast":
        a["speed"] = 16
    if case == "low":
        a["p"].detail = 0.32
    if case == "near":
        a["boxes"] = [ObjectBox(0, 0.91, 649, 377, 709, 560)]
    if case == "two":
        a["boxes"] *= 2
    if case == "cross":
        a["boxes"].append(ObjectBox(2, 0.5, 516, 402, 594, 523))
    if case == "uncertain":
        a["rows"][-1]["objects"] = []
    if case == "slow":
        a["speed"] = 1
    if case == "tracked":
        a["turn"] = -23.0
    assert not receding_bend(**a)


def test_same_obstacle_still_stops_next_sample():
    from scripts.pilot.black_russia_clearance import Clearance

    boxes = turning()["boxes"]
    c = Clearance()
    assert c.update(800, boxes, 5, skew=-47.0).coast
    u = c.update(955, boxes, 5, skew=-49.0, bend_hold=True)
    assert u.coast and not u.stop and not u.braking
    assert c.update(1111, boxes, 5, skew=-49.0).stop
    assert c.update(1260, boxes, 5, skew=-49.0, bend_hold=True).stop


def test_crossing_keeps_brake_latch():
    from scripts.pilot.black_russia_clearance import Clearance

    boxes = turning()["boxes"]
    c = Clearance()
    c.update(800, boxes, 5, skew=-47.0)
    assert c.update(955, boxes, 5, skew=-49.0, bend_hold=True, crossing=boxes).stop

from types import SimpleNamespace

import pytest

from scripts.pilot.black_russia_bay import BayEdge
from scripts.pilot.black_russia_clearance import ObjectBox
from scripts.pilot.black_russia_course import Course
from scripts.pilot.black_russia_radar import Uncertain

edge = BayEdge((9.45, 3.08), (11.84, -5.38))
clear = Course([(0, 0), (2, 0.4), (5, 2.7), (7, 5.25), (11, 8.5), (19, 12)], vehicle=True)
box = ObjectBox(5, 0.83, 712, 280, 1261, 512)
pose = SimpleNamespace(xy=(0, 0), yaw=-2.17, luma=0.75, detail=0.83)


def check(boxes=(box,), **kw):
    args = dict(pose=pose, along=0, lateral=0.1, age=200, speed=0)
    args.update(kw)
    return edge.bind(clear).match(boxes, **args)


def test_both_rays_and_path_matter():
    assert box.risk()
    assert check() is box
    for end in [(20, 0), (20, 9), (20, -24)]:
        with pytest.raises(Uncertain):
            edge.bind(Course([(0, 0), end]))
    with pytest.raises(Uncertain):
        BayEdge((1, 2), (1, 3)).bind(clear)


@pytest.mark.parametrize(
    "kw",
    [
        dict(speed=None),
        dict(speed=20),
        dict(along=13),
        dict(age=8001),
        dict(lateral=1.2),
        dict(pose=SimpleNamespace(**vars(pose), broad=True)),
        dict(pose=SimpleNamespace(**{**vars(pose), "yaw": 9})),
    ],
)
def test_bad_context_reverts(kw):
    assert check(**kw) is None


def test_approach_must_clear_the_face_early_and_remain_on_the_open_side():
    case = BayEdge((29.45, 3.08), (31.84, -5.38), approach=True)
    passing = Course([(-1, 0), (7, 0), (12, 0), (18, 1), (24, 6), (29, 9), (48, 10)], vehicle=True)
    gate = case.bind(passing)
    assert 0 < gate.approach_from < 10
    p = SimpleNamespace(xy=(20.0, 0.0), yaw=-2.17, luma=0.75, detail=0.83)

    def judge(**kw):
        args = dict(pose=p, boxes=[box], along=20, lateral=0.45, speed=14, age=9100)
        args.update(kw)
        return gate.match(**args)

    assert judge() is box
    for changes in (
        dict(age=16501),
        dict(lateral=1.1),
        dict(speed=20),
        dict(along=1),
        dict(along=gate.end + 0.01),
        dict(boxes=[box, box]),
    ):
        assert judge(**changes) is None
    with pytest.raises(Uncertain):
        case.bind(Course([(0, 3), (20, 4), (30, 6), (50, 11)], vehicle=True))
    with pytest.raises(Uncertain):
        case.bind(Course([(0, -12), (26, -12), (43, -12)], vehicle=True))
    with pytest.raises(Uncertain):
        BayEdge((29.45, 3.08), (31.84, -5.38), approach=1).bind(passing)


def test_person_nearby_or_ambiguous_detection():
    person = ObjectBox(0, 0.8, 965, 312, 1100, 570)
    assert person.risk()
    assert check((box, person)) is box
    assert check((box, box)) is None
    for obj in [
        person,
        ObjectBox(2, 0.8, 712, 280, 1261, 512),
        ObjectBox(7, 0.81, 714, 280, 1110, 533),
        ObjectBox(7, 0.9, 715, 280, 1261, 710),
    ]:
        assert check((obj,)) is None

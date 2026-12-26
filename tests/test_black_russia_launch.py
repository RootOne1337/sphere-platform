import pytest

from scripts.pilot.black_russia_clearance import ObjectBox
from scripts.pilot.black_russia_course import Course, Projection
from scripts.pilot.black_russia_field import Pose
from scripts.pilot.black_russia_launch import LaunchSight

route = [(0, 0), (1.5, 0), (3, 0.24), (5, 1.55), (6.1, 3.8), (6.2, 5.2), (6.2, 20)]
p = Pose((0, 0), 0, 0.87, 0.91, -90)
pr = Projection(0, 0)
van = ObjectBox(7, 0.7, 1236, 411, 1503, 811)
walker = ObjectBox(0, 0.86, 1033, 371, 1088, 522)
black = ObjectBox(2, 0.84, 416, 421, 792, 591)
forward = ObjectBox(2, 0.9, 840, 414, 1114, 629)


def observe(s, t, items=(van, walker), v=0):
    return s.observe(t, items, p, pr, 0, v)


def test_release_only_stable_flanks_and_preserve_crossings():
    s = LaunchSight(Course(route, vehicle=True))
    for t in (0, 132, 260):
        assert not observe(s, t).outside
    q = observe(s, 403, (van, walker, black, forward))
    assert q.outside == (van, walker)
    assert q.crossing == (black,) and q.visible == (black, forward)
    assert observe(s, 530, v=6).outside == (van, walker)
    assert observe(s, 640, (walker,), v=7).outside == (walker,)
    assert not observe(s, 760, (van,), v=7).outside


@pytest.mark.parametrize(
    "new",
    [
        ObjectBox(7, 0.91, 1198, 412, 1503, 810),
        ObjectBox(7, 0.9, 1274, 416, 1503, 811),
        ObjectBox(0, 0.9, 1034, 410, 1114, 571),
    ],
)
def test_changing_geometry_does_not_count_as_stationary(new):
    s = LaunchSight(Course(route))
    for t in (0, 136, 253):
        observe(s, t)
    assert observe(s, 398, (new,)).visible == (new,)


def test_linear_path_or_stale_or_ambiguous_evidence_stays_blocked():
    for path in [route, [(0, 0), (22, 0)]]:
        s = LaunchSight(Course(path))
        for t in (0, 124, 244, 385):
            r = observe(s, t, (van, van) if path == route else (van,))
            assert not r.outside
        assert not observe(s, 744).outside
        assert not observe(s, 855, v=8).outside
        assert not s.observe(990, (van,), p, Projection(5, 0), 0, 11).outside
        assert s.closed

from types import SimpleNamespace

import numpy as np
import pytest

from scripts.pilot.black_russia_course import Course
from scripts.pilot.black_russia_radar import Uncertain
from scripts.pilot.black_russia_ride import Envelope
from scripts.pilot.black_russia_road_speeds import RoadSpeeds


def sample(length=180):
    s = np.arange(0.0, length + 0.5, 0.5)
    v = np.interp(s, [0, 8, 68, length - 12, length], [0, 17, 42, 42, 0])
    return np.column_stack((s, s * 0, s, v))


def line(x=0, end=180):
    m = np.linspace(x, end, 25)
    return Course(np.column_stack((m, m * 0)), vehicle=True)


def test_reduce_cap_ahead_without_raising_existing_speeds():
    a = sample()
    a[177, 3] = 11
    r = RoadSpeeds(a)
    c = line()
    e = Envelope(c, 32)
    previous = e.cap.copy()
    r.section(c, start=0.0).restrict(e)
    assert e.cap[0] == 7 and e.cap[-1] == 0
    assert np.all(e.cap <= previous)
    assert 8 < e.pace(86, 28).speed < 11
    assert 11 < e.pace(82, 20).speed < 25
    assert 25 < e.pace(72, 20).speed < 30
    assert e.pace(61, 20).speed == 32
    assert e.pace(102, 20).speed == 32
    assert e.pace(177, 3).speed > 3
    assert np.all(-np.diff(e.cap**2) <= 2 * 1.8 * 3.6**2 * np.diff(e.s) + 1.0e-6)


@pytest.mark.parametrize(
    "i,v", [(1, -1), (320, 48.2), (70, float("nan")), (14, float("inf")), (30, 0), (0, 3), (-1, 4)]
)
def test_bad_speed(i, v):
    a = sample()
    a[i, 3] = v
    with pytest.raises(Uncertain):
        RoadSpeeds(a)


def test_requires_continuous_arc_and_known_frame():
    for a in (
        sample()[::4],
        sample()[1:],
        sample()[:, 1:],
        sample()[:2],
        [[1], None],
        sample()[::-1],
    ):
        with pytest.raises(Uncertain):
            RoadSpeeds(a)
    a = sample()
    a[50, 2] += 0.01
    with pytest.raises(Uncertain, match="speed_arc"):
        RoadSpeeds(a)
    a = sample()
    a[200, 1] = 1
    with pytest.raises(Uncertain, match="speed_arc"):
        RoadSpeeds(a)


def test_export_and_original_require_review():
    a = sample()
    z = np.column_stack((a[:, :2], np.full(len(a), 11.0), a[:, 2:]))
    q = dict(
        samples=z.tolist(),
        columns=["x", "y", "z", "s", "kmh_ceiling"],
        geometry_pass=True,
        problems=[],
    )
    src = RoadSpeeds.from_review(q)
    path = SimpleNamespace(xyz=z[:, :3], along=z[:, 3], kmh=z[:, 4])
    ref = RoadSpeeds.from_route(SimpleNamespace(ready=True, path=path))
    assert np.array_equal(ref.samples, src.samples)
    assert not src.samples.flags.writeable
    for changes in (
        dict(geometry_pass=False),
        dict(problems=["steep"]),
        dict(columns=[]),
        dict(samples=[0]),
        dict(samples=[[1, 2]]),
        dict(samples="invalid"),
    ):
        with pytest.raises(Uncertain):
            RoadSpeeds.from_review({**q, **changes})
    with pytest.raises(Uncertain):
        RoadSpeeds.from_route(SimpleNamespace(ready=False))


def test_snapshot_independent_of_caller_and_no_cross_course():
    a = sample()
    src = RoadSpeeds(a)
    a[80, 3] = 0
    assert src.samples[80, 3] > 1
    here = line(18, 150)
    q = src.section(here, start=18.0)
    q.restrict(Envelope(here))
    with pytest.raises(Uncertain, match="wrong_speed_course"):
        q.restrict(Envelope(line()))


@pytest.mark.parametrize("start", [True, -1, 1.2, 400, float("nan"), None])
def test_bad_anchor(start):
    with pytest.raises(Uncertain):
        RoadSpeeds(sample()).section(line(), start=start)


def test_rejoin_can_ease_back_from_the_same_right_lane():
    a = sample()
    r = RoadSpeeds(a)
    c = Course(
        [(30.0, 1.65), (35.0, 1.36), (42.0, 0.4), (46.0, 0.0), (64.0, 0.0), (86.0, 0.0)],
        vehicle=True,
    )
    ref = r.section(c, start=30.0)
    assert -0.5 < ref.correction <= 0
    ref.restrict(Envelope(c))
    with pytest.raises(Uncertain):
        r.section(
            Course(
                [(30.0, 1.91), (35.0, 1.36), (42.0, 0.4), (46.0, 0.0), (64.0, 0.0), (86.0, 0.0)],
                vehicle=True,
            ),
            start=30.0,
        )


def test_curve_or_opposite_road_cannot_supply_a_limit():
    r = RoadSpeeds(sample())
    for p, s in [
        ([(40, 0), (60, 0), (67, 1), (70, 0), (90, 0)], 40.0),
        ([(95, 0), (60, 0)], 95.0),
        ([(12, 0), (36, 0), (48, 0)], 19.0),
    ]:
        with pytest.raises(Uncertain):
            r.section(Course(p, vehicle=True), start=s)


def test_foreground_scooter_applies_restriction_once_before_motion():
    from types import SimpleNamespace

    from scripts.pilot.black_russia_scooter import Scooter

    a = sample()
    a[177, 3] = 11
    r = RoadSpeeds(a)
    c = line()
    pose = SimpleNamespace(xy=c.points[0])

    def driver(**kw):
        return Scooter(None, c.points, pose, **kw)

    assert driver().envelope.pace(86, 28).speed == 33.0
    assert driver(speed_plan=r, speed_start=0).envelope.pace(86, 28).speed < 11.0
    for incomplete in [dict(speed_start=0), dict(speed_plan=r), dict(speed_plan=a, speed_start=0)]:
        with pytest.raises(Uncertain, match="incomplete_speed_plan"):
            driver(**incomplete)
    with pytest.raises(Uncertain):
        driver(speed_plan=r, speed_start=18.0)

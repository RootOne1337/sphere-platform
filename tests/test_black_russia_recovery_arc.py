"""Synthetic directed roads and exact encounter checks. No captures or device."""

import math
from dataclasses import replace

import numpy as np
import pytest

from scripts.pilot.black_russia_course import Course
from scripts.pilot.black_russia_network_geometry import NoRoute
from scripts.pilot.black_russia_radar import Uncertain
from scripts.pilot.black_russia_recovery_arc import (
    ArcTraffic,
    SweptContact,
    check_recovery_span,
    check_recovery_traffic,
    confirm_recovery_arc,
    plan_recovery_arc,
)
from scripts.pilot.black_russia_rejoin import AtRest
from scripts.pilot.black_russia_road_speeds import RoadSpeeds
from scripts.pilot.black_russia_shoulder import Pavement
from scripts.pilot.black_russia_walk import aim


def road():
    x = np.arange(151, dtype=float)
    kmh = np.full(x.shape, 32.0)
    kmh[[0, -1]] = 0
    return RoadSpeeds(np.column_stack([x, np.zeros_like(x), x, kmh]))


PAVED = Pavement(12.0, 12.0, 0.0, 3.0, 2.5)
START = (40.0, -2.5)
FIRST = AtRest(1000, START, -45.0, -43.0, 0.86, 0.81, 0, True)
SECOND = replace(FIRST, ms=1210, xy=(40.01, -2.50))


def plan(**changes):
    args = dict(
        source=road(),
        xy=START,
        heading=-45.0,
        station=40.0,
        floor_z=12.0,
        pavement=lambda x, y, z: PAVED,
        covered=lambda a, b, r: True,
    )
    return plan_recovery_arc(**{**args, **changes})


@pytest.fixture(scope="module")
def arc():
    return plan()


def view(obj, at=1210, contacts=()):
    return ArcTraffic(obj, at, at + 3000, obj.checked_m, True, contacts)


def confirm(obj, **changes):
    args = dict(
        first=FIRST,
        second=SECOND,
        before=view(obj, FIRST.ms),
        after=view(obj, SECOND.ms),
        now_ms=1230,
        healthy=True,
        released=True,
    )
    return confirm_recovery_arc(obj, **{**args, **changes})


@pytest.mark.parametrize("heading,side", [(-41.0, -1.0), (-49.0, 3.0), (41.0, 1.0), (49.0, -3.0)])
def test_new_origin_and_tangent_preserve_the_measured_exit(heading, side):
    point = (40.0, -side)
    original = road().samples
    result = plan(xy=point, heading=heading)
    q = result.speeds.samples
    assert np.array_equal(q[0, :2], point)
    assert result.side_m == pytest.approx(side)
    assert np.sign(result.turn_deg) == -np.sign(heading)
    assert np.all(np.diff(result.approach[:, 0]) > 0)
    assert abs(aim(point, Course(result.approach, vehicle=True).at(4), heading)) <= 24
    assert result.checked_m - result.merge_m >= 7.95
    join = np.searchsorted(q[:, 2], result.merge_m)
    old = len(original) - len(q) + join
    assert np.array_equal(q[join:, :2], original[old:, :2])
    assert np.allclose(q[join:, 2] + result.link_m, original[old:, 2])
    assert np.all(q[join:, 3] <= original[old:, 3])
    assert q[0, 3] == q[-1, 3] == 0
    assert max(q[: result.checked_index + 1, 3]) <= 21
    acceleration = np.diff((q[:, 3] / 3.6) ** 2) / (2 * np.diff(q[:, 2]))
    assert min(acceleration) >= -2.200001 and max(acceleration) <= 1.700001
    assert not q.flags.writeable
    result.speeds.section(Course(q[:, :2], vehicle=True), start=0.0)


def test_reflection_and_angle_wrap(arc):
    mirror = plan(xy=(40.0, 2.5), heading=45.0)
    assert np.allclose(arc.approach * [1, -1], mirror.approach)
    a = road().samples.copy()
    a[:, :2] *= -1
    reverse = plan(source=RoadSpeeds(a), xy=(-40.0, 2.5), heading=135.0)
    assert np.allclose(-arc.approach, reverse.approach)


def test_no_speed_increase_at_removed_sample_or_after_merge():
    a = road().samples.copy()
    a[48, 3] = 6.0
    a[70, 3] = 4.0
    result = plan(source=RoadSpeeds(a))
    q = result.speeds.samples
    assert np.max(q[q[:, 2] < result.merge_m, 3]) <= 6
    assert q[q[:, 0] == 70, 3].item() <= 4


@pytest.mark.parametrize(
    "changes",
    [
        dict(source=None),
        dict(xy=(44.0, 0.0)),
        dict(xy=(40.0, 6.0)),
        dict(xy=(40.0,)),
        dict(xy=None),
        dict(xy=(math.nan, 0)),
        dict(heading=0),
        dict(heading=-95.0),
        dict(heading=math.inf),
        dict(station=0.0),
        dict(station=123.0),
        dict(station=40.8),
        dict(floor_z=13.0),
        dict(floor_z=None),
        dict(pavement=None),
        dict(covered=None),
    ],
)
def test_never_extend_an_unknown_or_unrelated_origin(changes):
    with pytest.raises(NoRoute):
        plan(**changes)


def test_an_old_corner_cannot_disappear_in_the_new_merge():
    a = road().samples.copy()
    # Detour entirely within the replaced interval. Its exit has the original heading.
    a[48:51, 1] = 1.0
    a[:, 2] = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(a[:, :2], axis=0), axis=1))]
    with pytest.raises(NoRoute, match="no_recovery_arc"):
        plan(source=RoadSpeeds(a))


@pytest.mark.parametrize(
    "hit",
    [
        None,
        replace(PAVED, headroom=1.99),
        replace(PAVED, grade=0.25),
        replace(PAVED, road_z=11.8),
        replace(PAVED, clear_radius=1.69),
        replace(PAVED, clear_radius=math.nan),
    ],
)
def test_missing_or_unfit_floor_at_the_exit(hit):
    with pytest.raises(NoRoute):
        plan(pavement=lambda x, y, z: hit if 57 < x < 58 else PAVED)


def test_all_chords_checked_including_unsampled_seam_and_unmodified_exit(arc):
    seen = []

    def covered(a, b, r):
        seen.append((a, b, r))
        return True

    plan(covered=covered)
    assert len(seen) == arc.checked_index
    for (a, b, r), p, q in zip(seen, arc.approach, arc.approach[1:]):
        assert np.allclose(a[:2], p) and np.allclose(b[:2], q)
        assert r >= 1.68 + 0.025
    # Sub-sample slit. A second slit lies after the tangent join.
    for seam in (41.010003, 62.012345):
        with pytest.raises(NoRoute, match="arc_gap"):
            plan(covered=lambda a, b, r: not (a[0] <= seam <= b[0]))
    with pytest.raises(NoRoute, match="arc_gap"):
        plan(covered=lambda a, b, r: 1)


def test_a_rejected_chord_can_only_select_an_equally_surveyed_alternative(arc):
    # A blocked point on the proposed centreline is a static veto for every
    # candidate. A missing interval specific to one geometry triggers a new survey.
    q = arc.approach[2]
    attempts = []

    def covered(a, b, r):
        attempts.append(a)
        return bool(math.dist(b[:2], q) > 0.02)

    other = plan(covered=covered)
    assert other.radius_m != arc.radius_m and len(attempts) > other.checked_index
    assert all(math.dist(p, q) > 0.02 for p in other.approach)


def test_two_stopped_frames_and_new_view_each_time(arc):
    assert confirm(arc) is True
    with pytest.raises(Uncertain, match="arc_traffic_unknown"):
        check_recovery_traffic(arc, view(arc), now_ms=1461, healthy=True)


@pytest.mark.parametrize(
    "change",
    [
        dict(ms=1000),
        dict(ms=1900),
        dict(speed=None),
        dict(speed=False),
        dict(speed=1),
        dict(idle=False),
        dict(score=0.7),
        dict(detail=0.63),
        dict(heading=-42.0),
        dict(yaw=-25.0),
        dict(xy=(40.2, -2.5)),
        dict(xy=(40.0, math.nan)),
    ],
)
def test_stale_moving_or_unaligned_start_cannot_use_the_plan(arc, change):
    p = replace(SECOND, **change)
    with pytest.raises(Uncertain):
        confirm(arc, second=p, after=view(arc, p.ms), now_ms=p.ms + 10)


@pytest.mark.parametrize(
    "change",
    [
        dict(healthy=False),
        dict(healthy=1),
        dict(released=False),
        dict(released=1),
        dict(first=None),
        dict(now_ms=1110),
        dict(now_ms=1470),
        dict(before=None),
        dict(after=None),
    ],
)
def test_session_and_release_are_strict(arc, change):
    with pytest.raises(Uncertain):
        confirm(arc, **change)


@pytest.mark.parametrize(
    "change",
    [
        dict(complete=False),
        dict(complete=1),
        dict(ms=1200),
        dict(through_m=2.0),
        dict(through_m=math.nan),
        dict(valid_until_ms=3100),
        dict(contacts=None),
        dict(contacts=(None,)),
        dict(contacts=(SweptContact((0, 0), (0, 0), -0.1),)),
        dict(contacts=(SweptContact((math.inf, 3), (0, 0), 2.0),)),
    ],
)
def test_absent_stale_or_partial_obstacle_coverage_blocks_start(arc, change):
    with pytest.raises(Uncertain):
        confirm(arc, after=replace(view(arc), **change))


def test_approach_must_be_the_one_observed(arc):
    with pytest.raises(Uncertain, match="arc_traffic_unknown"):
        confirm(arc, before=view(plan(), FIRST.ms))


@pytest.mark.parametrize("sign", [-1, 1])
def test_a_swept_meeting_between_knots_blocks_either_frame(arc, sign):
    a, b = arc.approach[-3:-1]
    normal = (b - a)[::-1] * [1, -1] * sign / np.linalg.norm(b - a)
    mid = (a + b) / 2
    contact = SweptContact(tuple(mid + normal * 11), tuple(mid - normal * 11), 1.2)
    for name, p in (("before", FIRST), ("after", SECOND)):
        with pytest.raises(Uncertain, match="arc_encounter"):
            confirm(arc, **{name: view(arc, p.ms, (contact,))})
    # Both neighbouring samples are farther than the clearance threshold.
    # An obstacle only touching the middle of the chord must still be rejected.
    point = tuple(mid + normal * 1.904)
    assert min(math.dist(p, point) for p in (a, b)) > 1.905
    with pytest.raises(Uncertain, match="arc_encounter"):
        confirm(arc, after=view(arc, contacts=(SweptContact(point, point, 0.2),)))


def test_observed_departure_uses_the_measured_chord_and_checks_a_small_gap(arc):
    a, b = arc.approach[:2]
    moved = b + [0.0, -0.25]
    recorded = []

    def covered(u, v, radius):
        recorded.append((u, v))
        return True

    along = check_recovery_span(
        arc, a, moved, along_m=0.0, pavement=lambda *args: PAVED, covered=covered
    )
    assert 0 < along < 2
    assert len(recorded) == 1 and np.allclose(recorded[0][1][:2], moved)
    with pytest.raises(NoRoute, match="arc_gap"):
        check_recovery_span(
            arc, a, moved, along_m=0.0, pavement=lambda *args: PAVED, covered=lambda *args: False
        )
    with pytest.raises(NoRoute, match="arc_clearance"):
        check_recovery_span(
            arc,
            a,
            moved,
            along_m=0.0,
            pavement=lambda *args: replace(PAVED, clear_radius=1.595),
            covered=covered,
        )


@pytest.mark.parametrize(
    "along,xy",
    [
        (5.0, (40.0, -2.5)),
        (0.0, (44.0, -2.5)),
        (-1.0, (41.0, -2.5)),
        (0.0, (40.0, -0.5)),
        (0.0, (41.0, math.nan)),
    ],
)
def test_lost_or_incoherent_actual_motion_is_never_certified(arc, along, xy):
    with pytest.raises(Uncertain):
        check_recovery_span(
            arc, START, xy, along_m=along, pavement=lambda *args: PAVED, covered=lambda *args: True
        )


def test_multiple_contacts_and_oncoming_traffic_remain_visible(arc):
    outside = SweptContact((65, 11), (40, 12), 2.0)
    assert confirm(arc, after=view(arc, contacts=(outside,)))
    opposite = SweptContact((90, 0), (55, 0), 1.5)
    with pytest.raises(Uncertain, match="arc_encounter"):
        check_recovery_traffic(
            arc, view(arc, contacts=(outside, opposite)), now_ms=1220, healthy=True
        )

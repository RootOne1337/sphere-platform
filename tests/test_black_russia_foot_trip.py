"""Synthetic follow returns, raw HUD geometry and single-use pedestrian joins."""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import pytest

from scripts.pilot import black_russia_foot_resume as resume
from scripts.pilot import black_russia_foot_trip as ft
from scripts.pilot.black_russia_course import Course
from scripts.pilot.black_russia_field import Pose
from scripts.pilot.black_russia_radar import Uncertain, mini_angle, wrap
from scripts.pilot.black_russia_walk import aim
from tests.test_black_russia_parked_view import chart


def road(x=10, y=0, deg=0, length=10):
    t = math.radians(deg)
    return Course(
        [
            (x + d * math.cos(t), y + d * math.sin(t))
            for d in np.linspace(0, length, math.ceil(length / 32) + 1)
        ]
    )


def report(course=None, *, first_ms=1000):
    course = course or road(0)
    rows = []
    for i in range(math.ceil(course.length - 1.56) + 3):
        s = max(i - 2, 0)
        x, y = course.at(s)
        yaw = aim((x, y), course.at(s + 1), 0)
        row = dict(
            seq=i,
            ms=first_ms + i * 250,
            x=round(float(x), 3),
            y=round(float(y), 3),
            s=s,
            off=0,
            yaw=round(yaw, 3),
            score=0.88,
            fine=0.89,
        )
        if i >= 2 and course.length - s > 1.56:
            row.update(cmd=0, period=180)
        rows.append(row)
    leg = dict(
        status="arrived",
        route=course.points.tolist(),
        length=round(course.length, 3),
        test=dict(trial_state="released", frames=str(len(rows)), moves=str(len(rows) - 3)),
        final=tuple(course.points[-1]),
        error_m=0,
        trace=rows,
        missing=[],
        scene=[],
    )
    return dict(
        status="arrived", legs=[leg], transitions=[], refusal=None, seconds=len(rows) * 0.25 + 1
    )


def capture(deg=90, xy=(10.0, 0.0), *, dyaw=0):
    r, yaw = chart(deg, dyaw)
    f = np.zeros((1080, 1920, 3), np.uint8)
    f[43:277, 43:277] = r
    ang = np.deg2rad(np.arange(138, 196))[:, None]
    radius = np.arange(123, 132)[None, :]
    ys = np.rint(159.5 + radius * np.sin(ang)).astype(int)
    xs = np.rint(159.5 + radius * np.cos(ang)).astype(int)
    f[ys, xs] = (30, 30, 225)
    return f, Pose(xy, yaw, 0.85, 0.86, wrap(mini_angle(r) + yaw - 180))


def fix(i, deg=90, xy=(10.0, 0.0), stamp=None, **changes):
    frame, p = capture(deg, xy)
    opts = dict(world_hud=True, neutral=True, clear_path=True, capture_seq=i)
    opts.update(changes)
    return ft.read_walk(frame, p, ([1200, 1450, 2700, 2910][i] if stamp is None else stamp), **opts)


def opened(deg=0, *, evidence=None):
    trip = ft.FootTrip([road(0), road(deg=deg)], approved=True)
    ref = trip.arrived(evidence or report(), released_ms=1000, now_ms=1001)
    assert ref == ft.Anchor((10.0, 0.0), 0.0)
    return trip


def turn(deg=90):
    trip = opened(deg)
    plan = trip.prepare(fix(0), fix(1), now_ms=1500)
    assert isinstance(plan, ft.WalkTurn)
    return trip, plan


def after(trip, plan, *, pair=None, **kwargs):
    opts = dict(applied=plan.swipe, started_ms=1580, ended_ms=2230, now_ms=3000)
    opts.update(kwargs)
    return trip.turned(*(pair or (fix(2, 0), fix(3, 0))), **opts)


def test_ordered_straight_arrivals_and_terminal_close():
    legs = [road(0), road(), road(20, length=5.25)]
    trip = ft.FootTrip(legs, approved=True)
    a = trip.arrived(report(), released_ms=1000, now_ms=1000)
    assert a.xy == (10, 0)
    start = trip.prepare(fix(0), fix(1), now_ms=1500)
    assert isinstance(start, ft.WalkStart) and not start.last
    assert start.expires_ms == 1950 and start.anchor.xy == (10.0, 0.0)
    evidence = report(Course(start.route), first_ms=6000)
    b = trip.arrived(evidence, released_ms=5550, now_ms=5580)
    assert b.xy == (20, 0)
    pair = [fix(2, xy=b.xy, stamp=5800), fix(3, xy=b.xy, stamp=6000)]
    last = trip.prepare(*pair, now_ms=6100)
    assert last.last and np.array_equal(last.route, legs[2].points)
    final = report(Course(last.route), first_ms=11000)
    assert trip.arrived(final, released_ms=9000, now_ms=9050) is None
    with pytest.raises(Uncertain, match="sequence"):
        trip.arrived(final, released_ms=9000, now_ms=9050)


def test_snapshot_bounds_long_arm_and_unchanged_reviewed_vertices():
    first = road(-126.001, length=136.001)
    next_course = road()
    trip = ft.FootTrip([first, next_course], approved=True)
    next_course.points[-1] = (-145, 90)
    report1 = report(first)
    trip.arrived(report1, released_ms=1000, now_ms=1010)
    start = trip.prepare(fix(0), fix(1), now_ms=1500)
    assert start.route[-1] == (20.0, 0.0)


@pytest.mark.parametrize(
    "deg,after_deg", [(90, 0), (-90, 180), (45, 45), (-45, 133), (144, -54), (-143, 233)]
)
def test_single_proportional_turn_both_sides(deg, after_deg):
    trip, plan = turn(deg)
    x, y, end, y2, ms = plan.swipe
    dx = round((fix(1).pose.yaw - deg) / 0.292)
    assert (x, y, y2) == (1180 if dx > 0 else 1440, 510, 510)
    assert end - x == dx and ms == max(260, round(abs(dx) * 1.12))
    assert abs(wrap(plan.seed_yaw - deg)) < 0.15
    assert plan.settle_ms == 370 and plan.expires_ms == 1950
    pair = fix(2, after_deg), fix(3, after_deg)
    start = after(trip, plan, pair=pair)
    assert start.last and start.anchor.yaw == pair[1].pose.yaw
    assert start.anchor.yaw != plan.seed_yaw
    with pytest.raises(Uncertain, match="sequence"):
        after(trip, plan, pair=pair)


@pytest.mark.parametrize(
    "courses,approved",
    [
        ([road(0), road()], 1),
        ([road(0), road()], False),
        ([road(0)], True),
        ([road(0), road(10.47)], True),
        ([road(0), road(deg=180)], True),
        ([road(0), road(deg=90), road(10, 10, 180), road(0, 10, -90)], True),
        ([road(0), Course([(10, 0), (12, 4), (5, 5), (5, -1)])], True),
        ([road(0), road(10), road(0)], True),
        ([road(0), [(10, 0), (20, 0)]], True),
        ([road(i * 10) for i in range(9)], True),
    ],
)
def test_unapproved_or_looping_route(courses, approved):
    with pytest.raises(Uncertain):
        ft.FootTrip(courses, approved=approved)


def test_cannot_borrow_vehicle_length_budget():
    too_long = Course([(x, 0) for x in range(10, 510, 25)], vehicle=True)
    with pytest.raises(Uncertain):
        ft.FootTrip([road(0), too_long], approved=True)


@pytest.mark.parametrize(
    "field,invalid",
    [
        ("status", "at_rental"),
        ("status", "approaching_upright"),
        ("status", "braking"),
        ("refusal", "walk_history"),
        ("transitions", [{}]),
        ("legs", []),
        ("seconds", 0.6),
        ("seconds", float("nan")),
        ("seconds", 2.0),
        ("route", [[0, 0], [12, 0]]),
    ],
)
def test_bad_follow_envelope(field, invalid):
    d = report()
    d[field] = invalid
    with pytest.raises(Uncertain):
        opened(evidence=d)


@pytest.mark.parametrize(
    "key,value",
    [
        ("status", "at_dealership"),
        ("status", "off_target"),
        ("status", "lost_radar"),
        ("motion_status", "braking"),
        ("arrival_panel", "scooter_counter"),
        ("blocking_panel", "kiosk_empty"),
        ("length", 11),
        ("final", [float("nan"), 0]),
        ("final", None),
        ("final", ["10", 0]),
        ("final", [11.36, 0]),
        ("final", [9.8, 0]),
        ("error_m", 1.01),
        ("missing", [[4, 2000, "missing"]]),
        ("scene", [[5, 2250, 2]]),
        ("scene", [[10, 3500, 1]]),
        ("scene", [[4, 2100, 1]]),
        ("scene", None),
        ("test", dict(trial_state="pressed", frames="12", moves="9")),
        ("test", dict(trial_state="released", frames="12", moves="0")),
        ("trace", []),
        ("route", [[0, 0], [5, 1], [10, 0]]),
    ],
)
def test_bad_leg_prevents_and_closes_join(key, value):
    trip = ft.FootTrip([road(0), road()], approved=True)
    same = report()
    same["legs"][0][key] = value
    with pytest.raises(Uncertain):
        trip.arrived(same, released_ms=1000, now_ms=1000)
    with pytest.raises(Uncertain, match="sequence"):
        trip.arrived(report(), released_ms=1001, now_ms=1002)


@pytest.mark.parametrize(
    "index,patch",
    [
        (0, dict(cmd=0)),
        (1, dict(period=180)),
        (2, dict(cmd=1401)),
        (4, dict(cmd=361)),
        (5, dict(cmd=False)),
        (4, dict(seq=2)),
        (4, dict(ms=1750)),
        (5, dict(ms=4100)),
        (4, dict(period=360)),
        (5, dict(x=9, s=9)),
        (3, dict(y=4)),
        (8, dict(yaw=8)),
        (3, dict(score=float("nan"))),
        (4, dict(source="sky")),
        (-1, dict(cmd=0)),
        (-1, dict(fine=0.60)),
        (-1, dict(score=0.62)),
        (-1, dict(x=8.0, s=8.0)),
    ],
)
def test_telemetry_contradicts_arrival(index, patch):
    d = report()
    d["legs"][0]["trace"][index].update(patch)
    with pytest.raises(Uncertain):
        opened(evidence=d)


def test_old_low_scene_warning_is_not_a_terminal_obstacle():
    d = report()
    d["legs"][0]["scene"] = [[3, 1750, 1]]
    assert opened(evidence=d)


@pytest.mark.parametrize(
    "changes",
    [
        dict(world_hud=False),
        dict(world_hud=1),
        dict(neutral=None),
        dict(clear_path=False),
        dict(capture_seq=True),
        dict(stamp=-1),
    ],
)
def test_explicit_external_evidence_is_required(changes):
    with pytest.raises(Uncertain):
        fix(0, **changes)


@pytest.mark.parametrize(
    "changes",
    [
        dict(xy=(0, float("nan"))),
        dict(yaw=180),
        dict(luma=0.674),
        dict(detail=0.654),
        dict(broad=True),
        dict(arrow=-30),
    ],
)
def test_reject_weak_wrong_or_uncalibrated_pose(changes):
    f, p = capture()
    with pytest.raises(Uncertain):
        ft.read_walk(
            f,
            replace(p, **changes),
            1200,
            capture_seq=1,
            world_hud=True,
            neutral=True,
            clear_path=True,
        )


@pytest.mark.parametrize("change", ["no_health", "bad_size", "vehicle", "no_arrow"])
def test_frame_veto_even_if_claimed_clean(change):
    f, p = capture()
    if change == "no_health":
        f[:, :85] = 0
    if change == "bad_size":
        f = f[:700]
    if change == "vehicle":
        f[902:993, 1770:1806] = 255
        f[918:971, 1536:1628] = 255
    if change == "no_arrow":
        f[130:185, 130:185] = 0
    with pytest.raises(Uncertain):
        ft.read_walk(f, p, 1200, capture_seq=1, world_hud=True, neutral=True, clear_path=True)


@pytest.mark.parametrize("lit,admit", [(13, False), (14, True)])
def test_health_threshold_is_inclusive(lit, admit):
    f, p = capture()
    f[:, :85] = 0
    angles = np.deg2rad(np.arange(138, 138 + lit))[:, None]
    r = np.arange(123, 132)[None, :]
    f[
        np.rint(159.5 + r * np.sin(angles)).astype(int),
        np.rint(159.5 + r * np.cos(angles)).astype(int),
    ] = (30, 30, 225)
    kwargs = dict(capture_seq=1, world_hud=True, neutral=True, clear_path=True)
    if admit:
        assert ft.read_walk(f, p, 1200, **kwargs).health == 0.241
    else:
        with pytest.raises(Uncertain):
            ft.read_walk(f, p, 1200, **kwargs)


@pytest.mark.parametrize("released,now", [(1000, 999), (1000, 1501), (False, 200), (-1, 4)])
def test_stale_release(released, now):
    with pytest.raises(Uncertain):
        ft.FootTrip([road(0), road()], approved=True).arrived(
            report(), released_ms=released, now_ms=now
        )


@pytest.mark.parametrize(
    "first,second,now,seq",
    [
        (1001, 1450, 1500, 1),
        (1300, 1360, 1400, 1),
        (1200, 2450, 2500, 1),
        (1200, 1450, 1951, 1),
        (1200, 1450, 1400, 1),
        (1200, 1450, 1500, 2),
        (1200, 1450, 1500, 0),
        (4700, 5202, 5300, 1),
    ],
)
def test_require_fresh_adjacent_pair(first, second, now, seq):
    with pytest.raises(Uncertain):
        opened().prepare(fix(0, stamp=first), fix(1, stamp=second, capture_seq=seq), now_ms=now)


@pytest.mark.parametrize(
    "first,second", [((10, 0), (10, 0.5)), ((11, 0), (11, 0)), ((10, -2), (10, -2))]
)
def test_displaced_after_release(first, second):
    with pytest.raises(Uncertain):
        opened().prepare(fix(0, xy=first), fix(1, xy=second), now_ms=1500)


def test_initial_bearing_drift_and_too_sharp():
    for trip, deg in [(opened(), 80), (opened(-145), 90)]:
        with pytest.raises(Uncertain):
            trip.prepare(fix(0, deg), fix(1, deg), now_ms=1500)


def test_cannot_hide_moving_radar_behind_old_pose():
    a, b = fix(0), fix(1)
    roi = np.frombuffer(b.radar, np.uint8).reshape((234, 234, 3))
    moved = np.roll(roi, 3, axis=0)
    moved[94:138, 94:138] = roi[94:138, 94:138]
    with pytest.raises(Uncertain, match="moving_radar"):
        opened().prepare(a, replace(b, radar=moved.tobytes()), now_ms=1500)


@pytest.mark.parametrize(
    "opts",
    [
        dict(started_ms=1499),
        dict(started_ms=1951),
        dict(ended_ms=1650),
        dict(ended_ms=2340),
        dict(now_ms=3411),
        dict(applied=None),
        dict(applied=(1440, 510, 1135, 511, 340)),
    ],
)
def test_one_exact_gesture_or_stop(opts):
    trip, plan = turn()
    with pytest.raises(Uncertain):
        after(trip, plan, **opts)
    with pytest.raises(Uncertain, match="sequence"):
        after(trip, plan)


@pytest.mark.parametrize(
    "deg,xy,seq",
    [(90, (10, 0), 2), (180, (10, 0), 2), (15, (10, 0), 2), (0, (10.49, 0), 2), (0, (10.0, 0), 1)],
)
def test_turned_but_no_valid_remeasurement(deg, xy, seq):
    trip, plan = turn()
    pair = fix(2, deg, xy, capture_seq=seq), fix(3, deg, xy, capture_seq=seq + 1)
    with pytest.raises(Uncertain):
        after(trip, plan, pair=pair)


def test_recheck_heading_from_new_position_despite_good_camera_rotation():
    trip, plan = turn()
    # The pan is within tolerance of its seed, but lateral drift takes the
    # five-metre direction outside the stationary start limit.
    pair = fix(2, 10, (10.42, 0)), fix(3, 10, (10.42, 0))
    with pytest.raises(Uncertain, match="new_turn"):
        after(trip, plan, pair=pair)


def test_wrong_sequence_external_cancel_and_replayed_trace():
    trip = opened()
    trip.cancel()
    with pytest.raises(Uncertain, match="sequence"):
        trip.prepare(fix(0), fix(1), now_ms=1500)
    trip, _ = turn()
    with pytest.raises(Uncertain, match="sequence"):
        trip.prepare(fix(0), fix(1), now_ms=1500)
    trip = opened()
    start = trip.prepare(fix(0), fix(1), now_ms=1500)
    with pytest.raises(Uncertain, match="trace"):
        trip.arrived(report(Course(start.route)), released_ms=5550, now_ms=5600)


@pytest.mark.parametrize("stamp", [1700, 5952, 9800])
def test_elapsed_inconsistent_with_second_follow(stamp):
    trip = opened()
    start = trip.prepare(fix(0), fix(1), now_ms=1500)
    with pytest.raises(Uncertain, match="clock"):
        trip.arrived(report(Course(start.route), first_ms=6000), released_ms=stamp, now_ms=stamp)


@pytest.mark.parametrize("length", [4.0, 5.2685, 136.001, 450.0])
def test_real_driver_and_follow_schema_without_transport(monkeypatch, length):
    from scripts.pilot.black_russia_stride import Driver

    route = road(-length + 10, length=length)
    anchor = ft.Anchor(tuple(route.points[0]), 0.0)
    driver = Driver(None, route.points, anchor)
    for row in report(route)["legs"][0]["trace"]:
        pose = Pose((row["x"], row["y"]), row["yaw"], 0.93, 0.91, -90.0)
        driver.control(row["seq"], row["ms"], pose)
    assert driver.status == "braking"
    result = driver.report()
    n = len(result["trace"])
    result.update(
        status="arrived",
        final=tuple(route.points[-1]),
        error_m=0.0,
        test=dict(frames=str(n), moves=str(n - 3), trial_state="released"),
    )

    def fake_trial(*args, **kwargs):
        assert np.array_equal(args[3], route.points)
        assert kwargs["anchor"] == anchor
        return result

    monkeypatch.setattr(resume, "trial", fake_trial)
    clock = iter((0.0, 0.0, n * 0.25 + 1)).__next__
    evidence = resume.follow(
        None,
        None,
        None,
        route.points,
        anchor=anchor,
        clock=clock,
        limit=125,
        execute=True,
        rejoins=0,
    )
    trip = ft.FootTrip([route, road()], approved=True)
    assert trip.arrived(evidence, released_ms=999, now_ms=1000).xy == (10.0, 0.0)
    start = trip.prepare(fix(0), fix(1), now_ms=1500)
    assert isinstance(start, ft.WalkStart)
    Driver(None, start.route, start.anchor)

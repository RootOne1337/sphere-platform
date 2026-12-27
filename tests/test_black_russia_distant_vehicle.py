"""Synthetic scooter observations. No device, timestamps or recordings needed."""

from dataclasses import replace
from itertools import product

import pytest

from scripts.pilot.black_russia_clearance import Clearance, ObjectBox
from scripts.pilot.black_russia_distant_vehicle import DistantFrame, distant_vehicle


def car(gap, w, h, bottom, *, side=1):
    x = 960 + gap if side > 0 else 960 - gap - w
    return ObjectBox(2, 0.81, x, bottom - h, x + w, bottom)


def pair(side=1):
    a = DistantFrame(8, 1000, 18, 30, 30, 0, (car(56, 40, 24, 502, side=side),), True, False)
    b = replace(a, seq=9, ms=1120, speed_kmh=17, boxes=(car(65, 38, 23, 501, side=side),))
    return a, b


def check(frames, **changes):
    kwargs = dict(first_alert_ms=1000, now_ms=1130, gas_released=True, same_track=True)
    return distant_vehicle(frames, **(kwargs | changes))


def rejected(frames, **changes):
    result = check(frames, **changes)
    assert result.mode == "brake"
    assert result.until_ms is None


@pytest.mark.parametrize("side", [-1, 1])
def test_one_synthetic_case_each_side_is_only_a_bounded_shadow_suggestion(side):
    frames = pair(side)
    clearance = Clearance()
    a, b = [clearance.update(r.ms, r.boxes, r.speed_kmh) for r in frames]
    assert a.coast and not a.braking and b.braking
    review = check(frames)
    assert review.mode == "coast"
    assert review.until_ms == 1285
    assert check(frames, now_ms=1180) == review
    assert clearance.since == frames[1].ms
    assert not any(hasattr(review, x) for x in ("gas", "clear", "resume", "power", "cmd"))


def test_wall_clock_cap_and_earlier_observation_always_win():
    a, b = pair()
    b = replace(b, ms=1165)
    assert check((a, b), now_ms=1199).until_ms == 1300
    for now in (1164, 1226, 1299, 1300, 1301, True, 1180.5):
        rejected((a, b), now_ms=now)
    c = replace(b, seq=10, ms=1270)
    rejected((a, b, c), now_ms=c.ms)
    rejected((a, b, replace(c, boxes=())), now_ms=c.ms)
    rejected((b, c), now_ms=c.ms)
    rejected((a, b), now_ms=b.ms, first_alert_ms=999)


def test_no_sliding_pair_even_if_next_pair_would_pass_geometry():
    a, b = pair()
    b = replace(b, boxes=(car(63, 38, 23, 501),))
    c = replace(b, seq=10, ms=1240, boxes=(car(70, 36, 22, 500),))
    assert check((a, b)).mode == "coast"
    rejected((a, b, c), now_ms=c.ms)
    rejected((b, c), now_ms=c.ms)
    for frames in ((), (a,), (a, a), (b, a), (a, None), [a, b], None):
        rejected(frames)


@pytest.mark.parametrize("interval", [0, -5, 79, 166, 285, 300])
def test_nonconsecutive_or_stale(interval):
    a, b = pair()
    rejected((a, replace(b, ms=a.ms + interval)), now_ms=a.ms + interval)
    rejected((a, replace(b, seq=10)))
    rejected((a, replace(b, ms=True)))


@pytest.mark.parametrize("flag", ["same_track", "gas_released"])
def test_independent_assurance_is_mandatory(flag):
    for value in (False, None, 1, "yes"):
        rejected(pair(), **{flag: value})


@pytest.mark.parametrize(
    "field,values",
    [
        ("trusted", [0, 1, False, None]),
        ("crossing", [True, 0, None]),
        ("speed_kmh", [None, float("nan"), True, -1, 7, 25, 12, 21]),
        ("yaw", [float("inf"), None, -181, 30.6, 32]),
        ("heading", [True, None, float("nan"), 29.4, 33]),
        ("turn", [None, float("nan"), -0.1, 1.5, 4]),
    ],
)
def test_bad_speed_pose_turn_or_guard_in_either_frame(field, values):
    for i, value in product((0, 1), values):
        frames = list(pair())
        frames[i] = replace(frames[i], **{field: value})
        rejected(tuple(frames))


def test_dont_ignore_another_detection_or_low_confidence():
    a, b = pair()
    for i in range(2):
        frame = (a, b)[i]
        x = frame.boxes[0]
        for extra in (
            x,
            ObjectBox(7, 0.3, 425, 398, 590, 532),
            ObjectBox(0, 0.24, 1030, 450, 1045, 515),
        ):
            frames = [a, b]
            frames[i] = replace(frame, boxes=(x, extra))
            rejected(tuple(frames))
        for boxes in (
            None,
            (),
            (None,),
            (replace(x, score=0.64),),
            (replace(x, score=float("nan")),),
        ):
            frames = [a, b]
            frames[i] = replace(frame, boxes=boxes)
            rejected(tuple(frames))
    for label in (0, 1, 2.0, 3, 5, 6, 7, 100):
        rejected(tuple(replace(r, boxes=(replace(r.boxes[0], label=label),)) for r in (a, b)))


@pytest.mark.parametrize(
    "second",
    [
        car(56, 40, 24, 502),  # duplicate
        car(56, 37, 22, 499),  # shrinks toward the optical axis
        car(53, 38, 23, 501),
        car(65, 41, 22, 501),  # growth in width
        car(65, 38, 25, 501),  # growth in height
        car(65, 38, 22, 503),  # closer footpoint
        car(65, 40, 24, 501),  # unchanged scale
        car(65, 38, 22, 495),  # vertical jump
        car(65, 30, 18, 501),  # identity change
        car(65, 38, 22, 501, side=-1),
        car(62, 38, 22, 501),  # outer edge gain within endpoint uncertainty
        car(70, 38, 22, 501),  # excessive displacement
        car(78, 38, 22, 501),  # outside risk band
    ],
)
def test_shape_association_and_motion(second):
    a, b = pair()
    frames = (a, replace(b, boxes=(second,)))
    rejected(frames)


def test_large_or_central_car_and_different_heading_veto_even_if_opening():
    for gap, width, height in ((0, 40, 24), (45, 40, 24), (56, 53, 24), (56, 40, 33)):
        a, b = pair()
        rejected(
            (
                replace(a, boxes=(car(gap, width, height, 502),)),
                replace(b, boxes=(car(gap + 9, width - 2, height - 1, 501),)),
            )
        )
    for side in (-1, 1):
        a, b = pair(side)
        rejected(tuple(replace(r, heading=r.yaw - side * 0.5) for r in (a, b)))
        rejected(tuple(replace(r, turn=-side * 1.0) for r in (a, b)))
        rejected((a, replace(b, yaw=b.yaw + side * 0.2)))
        assert (
            check((replace(a, yaw=180, heading=180), replace(b, yaw=-180, heading=-180))).mode
            == "coast"
        )


def test_inward_motion_survives_bounded_endpoint_jitter_on_both_sides():
    for side, i, j in product((-1, 1), range(-2, 3), range(-2, 3)):
        a, b = pair(side)
        a = replace(a, boxes=(car(66 + i, 40, 24, 502, side=side),))
        b = replace(b, boxes=(car(63 + j, 38, 22, 501, side=side),))
        rejected((a, b))

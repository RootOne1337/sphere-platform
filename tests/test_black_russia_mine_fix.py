"""Synthetic third-person camera observations. No device or archived frames."""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import pytest

from scripts.pilot.black_russia_mine_fix import fix_observer, fix_target, observe
from scripts.pilot.black_russia_mine_target import Target
from scripts.pilot.black_russia_radar import Uncertain, wrap

ORIGINS = [(0.0, 0.0), (17.0, -8.0), (4.0, 14.0)]
MARK = (21.0, 9.0)


def sight(
    origin, mark, angle, pose="one", *, kind="belt", vertical=0.0, heading_bias=0.0, rounding=round
):
    dx, dy = np.subtract(mark, origin)
    distance = math.hypot(dx, dy)
    yaw = math.degrees(math.atan2(dy, dx)) - angle
    a = math.radians(angle)
    # Forward projection with the camera behind the player. The test does
    # not call the inverse formula to synthesize its own expected output.
    x = round(960 - 1015.24 * distance * math.sin(a) / (distance * math.cos(a) + 2.525))
    label = rounding(math.hypot(distance, vertical))
    first = Target(kind, x, 440, label, 0.97, 0.99, False, "pin")
    sample = observe(
        first, replace(first), track="shift-A", pose=pose, yaw_deg=wrap(yaw + heading_bias)
    )
    assert sample is not None
    return sample


def walk():
    return [
        sight(point, MARK, angle, str(i), vertical=2.3)
        for i, (point, angle) in enumerate(zip(ORIGINS, (23, -18, 11), strict=True))
    ]


def turn():
    return [sight((0, 0), MARK, angle, kind="ore") for angle in (24, -9, -24)]


def still_fix(views, **kwargs):
    config = dict(landmark_error_m=0.4, stationary=True)
    return fix_observer(views, MARK, **(config | kwargs))


@pytest.mark.parametrize("count", [2, 3])
def test_forward_and_reverse_crossing_with_measured_offsets(count):
    views = walk()[:count]
    points = ORIGINS[:count]
    forward = fix_target(views, points, position_error_m=0.1)
    assert math.dist(forward.xy, MARK) < 0.8 < forward.radius_m
    assert forward.cross_track_m > 10
    offsets = np.subtract(points, points[-1])
    inverse = fix_observer(
        views, MARK, landmark_error_m=0.5, stationary=False, offsets_xy=offsets, offset_error_m=0.1
    )
    assert math.dist(inverse.xy, points[-1]) < 0.9
    assert inverse.cross_track_m == pytest.approx(forward.cross_track_m)
    assert 0 < inverse.residual_m < inverse.radius_m


def test_turn_wraps_yaw_but_never_turns_into_a_position_baseline():
    mark = (-21, 0.05)
    views = [sight((0, 0), mark, a) for a in (-24, 18)]
    assert views[0].yaw_deg * views[1].yaw_deg < 0
    q = fix_observer(views, mark, landmark_error_m=0.7, stationary=True)
    assert math.hypot(q.x, q.y) < 0.15 and q.cross_track_m == 0
    with pytest.raises(Uncertain, match="repeated_pose"):
        fix_target(views, ORIGINS[:2], position_error_m=0.1)


def test_reference_error_is_shared_not_divided_by_sample_count():
    v = turn()
    a = still_fix(v, landmark_error_m=0)
    b = still_fix(v, landmark_error_m=1.5)
    assert b.radius_m - a.radius_m == pytest.approx(1.5)
    assert math.dist(a.xy, b.xy) < 1e-8
    with pytest.raises(Uncertain, match="uncertainty_too_large"):
        still_fix(v, landmark_error_m=1.5, max_radius_m=b.radius_m - 0.01)
    low = still_fix([replace(s, max_vertical_m=0) for s in v])
    high = still_fix([replace(s, max_vertical_m=4) for s in v])
    assert high.radius_m > low.radius_m


def test_assignment_change_and_disagreement_are_not_silently_discarded():
    a, b, c = walk()
    for changed in (replace(c, track="shift-B"), sight(ORIGINS[2], MARK, 11, "2", kind="ore")):
        with pytest.raises(Uncertain, match="changed_target"):
            fix_target([a, b, changed], ORIGINS, position_error_m=0.1)
    with pytest.raises(Uncertain, match="inconsistent_rays"):
        fix_target([a, b, replace(c, yaw_deg=c.yaw_deg + 28)], ORIGINS, position_error_m=0.1)
    with pytest.raises(Uncertain, match="reused_sample"):
        still_fix([a, a])
    with pytest.raises(Uncertain, match="invalid_mine_sight"):
        still_fix([a, None])


def test_stationary_turn_requires_external_confirmation_and_consistency():
    a, b, c = turn()
    for overrides, code in [
        ({"stationary": None}, "missing_motion_reference"),
        ({"stationary": False}, "missing_motion_reference"),
        ({"stationary": 1}, "missing_motion_reference"),
        ({"offset_error_m": 0.2}, "unverified_stationary_pose"),
        ({"offsets_xy": [(0, 0)] * 2}, "unverified_stationary_pose"),
    ]:
        with pytest.raises(Uncertain, match=code):
            still_fix([a, b], **overrides)
    for wrong, code in [
        (replace(c, pose="two"), "unverified_stationary_pose"),
        (replace(c, yaw_deg=c.yaw_deg + 6), "bearing_changed"),
        (sight((0, 0), MARK, 21, kind="ore"), "insufficient_turn"),
        (sight((0, 0), (20, 9), -24, kind="ore"), "range_changed"),
    ]:
        with pytest.raises(Uncertain, match=code):
            still_fix([a, wrong])


def test_unknown_motion_and_radial_approach_fail_closed():
    points = [(0, 0), (4, 0)]
    views = [
        sight(p, (24, 0), a, str(i)) for i, (p, a) in enumerate(zip(points, [21, -20], strict=True))
    ]
    with pytest.raises(Uncertain, match="insufficient_cross_track"):
        fix_target(views, points, position_error_m=0.1)
    with pytest.raises(Uncertain, match="insufficient_cross_track"):
        still_fix(views, stationary=False, offsets_xy=[(-4, 0), (0, 0)])
    with pytest.raises(Uncertain, match="last_offset_must_be_zero"):
        still_fix(views, stationary=False, offsets_xy=points)
    with pytest.raises(Uncertain, match="repeated_pose"):
        fix_target(views, [points[0]] * 2, position_error_m=0.1)


def test_observation_rejects_bad_pairs_bad_orientation_and_unusable_height():
    a = turn()[0]

    def make(first, second, **kwargs):
        config = dict(track=a.track, pose=a.pose, yaw_deg=a.yaw_deg)
        return observe(first, second, **(config | kwargs))

    assert make(a.first, a.first) is None
    assert make(None, a.second) is None
    for changes in [
        dict(clipped=True),
        dict(evidence="ore_label"),
        dict(x=212),
        dict(y=561),
        dict(score=0.89),
        dict(digit_score=0.91),
        dict(metres=13),
        dict(metres=True),
        dict(metres=29),
        dict(y=math.nan),
        dict(x=None),
        dict(x=np.uint64(1370)),
        dict(kind="other"),
    ]:
        pin = replace(a.first, **changes)
        assert make(pin, replace(pin)) is None
    for changes in [
        dict(track=" "),
        dict(pose=None),
        dict(yaw_deg=math.inf),
        dict(yaw_deg=False),
        dict(yaw_deg=None),
        dict(yaw_deg=361),
        dict(max_vertical_m=-1),
        dict(max_vertical_m=6),
        dict(yaw_error_deg=0),
        dict(yaw_error_deg=0.1),
    ]:
        assert make(a.first, a.second, **changes) is None


@pytest.mark.parametrize(
    "bad", [None, [], [(0, 1)], [(0, 1), [0, 1, 2]], [(0, 1), (1, math.inf)], np.array(1)]
)
def test_bad_observer_list_is_an_explicit_failure(bad):
    with pytest.raises(Uncertain):
        fix_target(walk()[:2], bad, position_error_m=0.2)


def test_invalid_bounds_and_counts():
    for bad in [None, True, math.nan, -0.1, 10]:
        with pytest.raises(Uncertain, match="invalid_position_error"):
            fix_target(walk(), ORIGINS, position_error_m=bad)
        with pytest.raises(Uncertain, match="invalid_reference_error"):
            still_fix(turn(), landmark_error_m=bad)
        with pytest.raises(Uncertain, match="invalid_radius_limit"):
            still_fix(turn(), max_radius_m=bad)
    for group in [[], turn()[:1], turn() * 2]:
        with pytest.raises(Uncertain, match="need_two_or_three"):
            still_fix(group)


def test_envelope_contains_synthetic_ground_truth_with_bounded_errors():
    rng = np.random.default_rng(26)
    successes = 0
    for _ in range(100):
        angles = rng.uniform(-180, 180) + np.array([0, 72, 150])
        angles = np.deg2rad(angles)
        exact = MARK - rng.uniform(15, 26, (3, 1)) * np.column_stack(
            [np.cos(angles), np.sin(angles)]
        )
        measured = exact + rng.uniform(-0.06, 0.06, (3, 2))
        views = [
            sight(
                origin,
                MARK,
                rng.uniform(-30, 30),
                str(i),
                vertical=rng.uniform(0, 2.5),
                heading_bias=rng.uniform(-1.5, 1.5),
                rounding=math.floor,
            )
            for i, origin in enumerate(exact)
        ]
        try:
            result = fix_target(views, measured, position_error_m=0.1)
        except Uncertain as exc:
            assert str(exc) == "inconsistent_rays"
            continue
        assert math.dist(result.xy, MARK) <= result.radius_m + 1e-9
        successes += 1
    assert successes >= 80


def test_last_metre_position_error_can_remove_a_short_baseline():
    origins = [(0, 0), (0, 2.4)]
    group = [
        sight(origin, (21, 0), angle, str(i))
        for i, (origin, angle) in enumerate(zip(origins, (8, -8), strict=True))
    ]
    narrow = fix_target(group, origins, position_error_m=0.1)
    assert narrow.cross_track_m > 2.3
    with pytest.raises(Uncertain, match="insufficient_cross_track"):
        fix_target(group, origins, position_error_m=1)
    with pytest.raises(Uncertain, match="insufficient_cross_track"):
        fix_observer(
            group,
            (21, 0),
            stationary=False,
            landmark_error_m=0.5,
            offset_error_m=1,
            offsets_xy=np.subtract(origins, origins[-1]),
        )


def test_a_shared_heading_bias_cannot_be_detected_from_one_landmark():
    views = turn()
    wrong = [replace(q, yaw_deg=wrap(q.yaw_deg + 11)) for q in views]
    displaced = still_fix(wrong)
    # This intentionally violates the yaw prior. The repeated rays agree,
    # illustrating why an independent north reference is required.
    assert math.hypot(*displaced.xy) > displaced.radius_m


def test_invalid_reference_and_motion_arrays():
    for value in (None, (), [(1, 2), 1], np.zeros((2, 1)), (2, math.nan), ("x", 2)):
        with pytest.raises(Uncertain, match="invalid_mine_xy"):
            fix_observer(turn(), value, landmark_error_m=0.5, stationary=True)
    with pytest.raises(Uncertain, match="missing_positions"):
        still_fix(walk(), stationary=False, offsets_xy=[(0, 0)])
    with pytest.raises(Uncertain, match="invalid_reference_error"):
        still_fix(walk(), stationary=False, offsets_xy=ORIGINS, offset_error_m=math.nan)

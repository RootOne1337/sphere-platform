"""Synthetic controlled corridors, range displays and independent XY observations."""

import math
from dataclasses import replace

import numpy as np
import pytest

from scripts.pilot.black_russia_interior import WalkMap
from scripts.pilot.black_russia_mine_fix import Fix
from scripts.pilot.black_russia_mine_floor import MineFloor, Step
from scripts.pilot.black_russia_mine_leg import View, assess_leg, compare_views
from scripts.pilot.black_russia_mine_target import Target


def corridor(*, wall=False, upper_wall=False, retreat=False):
    cell = 0.2
    nx, ny = 48, 13
    points = np.array([[cell * x, cell * y, 4.0] for x in range(nx) for y in range(ny)])
    links = np.full((nx * ny, 8), -1, dtype=np.int32)
    for i in range(len(points)):
        x, y = divmod(i, ny)
        for k, (dx, dy) in enumerate(
            ((1, 0), (0, 1), (-1, 0), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))
        ):
            if not (0 <= x + dx < nx and 0 <= y + dy < ny):
                continue
            if dx and min(x, x + dx) == 21 and (wall or upper_wall and y > 5):
                continue
            links[i, k] = i + dx * ny + dy
    gaps = np.ones(len(points))
    if retreat:
        gaps[5 * ny + 5] = 0.36
    return MineFloor(WalkMap(points, links, gaps, cell))


def view(m, t, x=960, *, y=420, clipped=False, kind="belt", evidence="pin"):
    first = Target(kind, x, y, m, 0.96, 0.98, clipped, evidence)
    return View(first, replace(first), "task", t, t + 0.3)


STEP = Step((5.0, 1.0), 0.0, 4.0, 1.0, False, 20.0)


@pytest.fixture(scope="module")
def floor():
    return corridor()


def assess(floor, **overrides):
    args = dict(start_xy=(1, 1), step=STEP, goal_xy=(21, 1), before=view(20, 0), after=view(16, 3))
    return assess_leg(floor, **(args | overrides))


def test_radial_gain_alone_never_confirms_the_walk(floor):
    result = assess(floor)
    assert result.progress.closer
    assert result.progress.lower_m < 2 < 4 < result.progress.upper_m
    assert result.expected_gain_m == 4 and result.progress.offset_deg == 0
    assert result.status == "needs_fix" and not result.complete and result.along_m is None
    measured = assess(floor, finish_xy=(5.02, 1.03), finish_error_m=0.05)
    assert measured.complete and measured.status == "measured"
    assert measured.along_m == pytest.approx(4.02)
    assert measured.cross_track_m == pytest.approx(0.03)
    assert measured.miss_m == pytest.approx(math.hypot(0.02, 0.03))


def test_stationary_and_transverse_motion_share_the_same_display(floor):
    # Both ends of the proposed chord lie on the same circle around the goal.
    args = dict(goal_xy=(3.0, 20.9), after=view(20, 3))
    ambiguous = assess(floor, **args)
    assert ambiguous.reason == "no_confirmed_closing" and not ambiguous.complete
    stationary = assess(floor, **args, finish_xy=(1.0, 1.0), finish_error_m=0.02)
    assert stationary.reason == "missed_waypoint" and stationary.along_m == 0
    transverse = assess(floor, **args, finish_xy=(5.0, 1.0), finish_error_m=0.02)
    assert transverse.complete and not transverse.progress.closer


def test_plausible_range_can_hide_a_metre_of_sideways_error(floor):
    wrong = assess(floor, finish_xy=(5.0, 2.0), finish_error_m=0.01)
    assert wrong.progress.closer and wrong.along_m == 4
    assert wrong.cross_track_m == 1 and wrong.reason == "missed_waypoint"
    blocked = assess(floor, after=view(20, 3))
    assert blocked.reason == "range_excludes_waypoint" and not blocked.complete


def test_clamped_pairs_and_unclipped_border_are_range_only(floor):
    edge = view(16, 3, 1853, clipped=True)
    for target in (
        edge,
        view(16, 3, 1830),
        view(16, 3, 67, clipped=True),
        view(16, 3, y=979, clipped=True),
    ):
        r = assess(floor, after=target)
        assert r.reason == "range_only" and r.progress.offset_deg is None
        assert r.progress.closer and not r.complete
    # Position is independent of the clipped marker. No heading comes from it.
    measured = assess(floor, after=edge, finish_xy=(5, 1), finish_error_m=0.05)
    assert measured.complete and measured.progress.offset_deg is None


def test_clipped_integer_change_is_not_certain_motion():
    progress = compare_views(view(19, 0, 1830), view(18, 3, 1853, clipped=True))
    assert progress.before_offset_deg is None and progress.offset_deg is None
    assert not progress.before_clipped and progress.after_clipped
    assert progress.lower_m < 0 < progress.upper_m and not progress.closer


def test_vertical_uncertainty_can_remove_apparent_progress():
    a, b = view(6, 0), view(3, 3)
    flat = compare_views(a, b, max_vertical_m=0.0)
    tall = compare_views(a, b, max_vertical_m=4.0)
    assert flat.lower_m == 1 and flat.closer
    assert tall.lower_m == -1 and not tall.closer
    assert tall.upper_m == 7


def test_reference_and_measurement_errors_are_not_averaged(floor):
    f = Fix(5.0, 1.0, 0.12, 0.1, 2.4)
    assert assess(floor, finish_xy=f).complete
    for extra in (dict(start_error_m=0.1), dict(finish_error_m=0.1)):
        result = assess(floor, finish_xy=f, **extra)
        assert not result.complete and result.reason == "position_uncertain"
    assert assess(floor, finish_xy=replace(f, radius_m=1.1)).status == "needs_fix"
    assert assess(floor, finish_xy=(5, 1)).reason == "invalid_measurement"
    assert assess(floor, finish_error_m=0.1).reason == "missing_measurement"


def test_recheck_links_on_approved_and_actual_chords():
    args = dict(finish_xy=(5.0, 1.15), finish_error_m=0.01)
    assert assess(corridor(), **args).complete
    assert assess(corridor(wall=True), **args).reason == "plan_closed_link"
    assert assess(corridor(upper_wall=True), **args).reason == "observed_closed_link"
    assert assess(corridor(retreat=True), **args).reason == "long_retreat"


def test_reject_long_stride_and_false_heading(floor):
    too_long = replace(STEP, length=6.6, point=(7.6, 1.0))
    assert assess(floor, step=too_long).reason == "long_stride"
    assert assess(floor, step=replace(STEP, length=4.8)).reason == "invalid_step"
    assert assess(floor, step=replace(STEP, bearing=15.0)).reason == "invalid_step"


@pytest.mark.parametrize(
    "change",
    [
        dict(score=0.89),
        dict(digit_score=0.93),
        dict(x=1800, clipped=True),
        dict(y=985, clipped=True),
        dict(x=1853, clipped=False),
        dict(x=961.0),
        dict(metres=16.0),
        dict(metres=True),
        dict(metres=None),
        dict(kind="ore"),
        dict(evidence="digging"),
        dict(digit_score=math.nan),
    ],
)
def test_one_missing_or_conflicting_reading_blocks_the_leg(floor, change):
    v = view(16, 3)
    bad = replace(v, first=replace(v.first, **change))
    assert assess(floor, after=bad).reason == "unconfirmed_readings"


@pytest.mark.parametrize(
    "replacement",
    [
        dict(track="other"),
        dict(track=""),
        dict(first_s=0.2, second_s=0.5),
        dict(first_s=3.29),
        dict(second_s=5.0),
        dict(first_s=13.0, second_s=13.3),
        dict(second_s=math.nan),
        dict(first=None),
    ],
)
def test_reassignment_and_stale_or_reused_pairs(replacement):
    after = view(16, 3)
    assert compare_views(view(20, 0), replace(after, **replacement)) is None


def test_each_sample_is_distinct_and_phase_is_stable():
    a, b = view(20, 0), view(20, 3)
    for changed in (
        replace(b, first=b.second),
        replace(b, second=a.first),
        view(20, 3, kind="ore"),
        replace(b, second=replace(b.second, x=967)),
    ):
        assert compare_views(a, changed) is None
    assert (
        compare_views(
            view(5, 0, kind="ore", evidence="ore_label"),
            view(2, 2, kind="ore", evidence="ore_label"),
        ).offset_deg
        is None
    )


@pytest.mark.parametrize(
    "change",
    [
        dict(start_xy=(float("inf"), 1)),
        dict(goal_xy=(1,)),
        dict(start_error_m=-1),
        dict(max_vertical_m=True),
        dict(goal_error_m=math.nan),
        dict(finish_xy=(True, 1), finish_error_m=0),
    ],
)
def test_invalid_geometry_and_bounds(floor, change):
    assert assess(floor, **change).status == "blocked"


def test_range_jumps_and_wrong_origin_do_not_pass(floor):
    assert assess(floor, before=view(24, 0)).reason == "start_range_conflict"
    assert assess(floor, after=view(9, 3), goal_error_m=5).reason == "range_jump"
    assert assess(floor, finish_xy=(1.0, 1.0), finish_error_m=0).reason == "finish_range_conflict"


def test_native_floor_step_with_a_separate_position_measurement(floor):
    proposed = floor.step((1, 1), (9, 1), limit=4)
    remaining = round(math.dist(proposed.point, (9, 1)))
    measured = np.array([*proposed.point, 5.04])
    floor.locate(measured)
    result = assess(
        floor,
        step=proposed,
        goal_xy=Fix(9, 1, 0.3, 0.1, 3.2),
        before=view(8, 0),
        after=view(remaining, 3),
        finish_xy=measured[:2],
        finish_error_m=0.05,
    )
    assert result.complete and result.progress.offset_deg is None


@pytest.mark.parametrize("vertical", [0.0, 1.0, 2.5, 5.0])
def test_range_bounds_cover_horizontal_and_slant_rounding(vertical):
    for r0, r1 in ((25.98, 23.81), (18.2, 17.99), (5.5, 1.05), (7.2, 9.5)):
        for z0, z1 in ((vertical, 0.0), (0.0, vertical), (vertical, vertical)):
            for quantize in (round, math.floor, math.ceil):
                a = view(quantize(math.hypot(r0, z0)), 0)
                b = view(quantize(math.hypot(r1, z1)), 3)
                progress = compare_views(a, b, max_vertical_m=vertical)
                assert progress.lower_m <= r0 - r1 <= progress.upper_m


def test_no_mixed_clamped_and_unclamped_pair_even_at_the_boundary():
    v = view(17, 0, 1853, clipped=True)
    for change in (
        dict(x=1849),
        dict(x=1830, clipped=False),
        dict(x=1853, clipped=False),
        dict(x=1853, y=427),
        dict(metres=18),
    ):
        suspect = replace(v, second=replace(v.second, **change))
        assert compare_views(suspect, view(16, 3)) is None


def test_a_pose_with_a_bounded_but_too_large_fix_cannot_confirm_a_step(floor):
    # A two-view fix may be useful for planning but remain wider than a cell.
    old_fix = Fix(1, 1, 1.2, 0.4, 3.5)
    result = assess(floor, start_xy=old_fix, finish_xy=(5, 1), finish_error_m=0.04)
    assert result.reason == "position_uncertain" and not result.complete

"""Synthetic images only. No game assets or device connection."""

from dataclasses import replace

import cv2
import numpy as np
import pytest

from scripts.pilot.black_russia_meter import (
    MeterReference,
    Reading,
    meter_outcome,
    plan_meter,
    read_meter,
)

RED = (19, 40, 211)
GREEN = (14, 167, 13)


def meter(left=680, width=221, pointer=750, red_width=13):
    f = np.zeros((1080, 1920, 3), np.uint8)
    # Two distinct calibration patterns inside the fixed reference areas.
    cv2.rectangle(f, (1488, 632), (1599, 788), (231, 231, 231), 10)
    cv2.circle(f, (1819, 65), 14, (208, 208, 208), 4)
    f[332:390, left : left + width] = GREEN
    f[326:395, pointer : pointer + red_width] = RED
    return f


@pytest.fixture(scope="module")
def ref():
    return MeterReference.from_frame(meter())


def test_reference_copies_only_fixed_patches_and_rejects_flat_or_wrong_inputs(ref):
    raw = meter()
    copied = MeterReference.from_frame(raw)
    raw.fill(0)
    assert copied.fingerprint.shape == (208, 161) and copied.close.shape == (56, 48)
    assert not copied.close.flags.writeable
    assert read_meter(meter(), copied, t=0).zone == (680, 900)
    for bad in (raw, raw[::2], raw[:, :, 0], np.float32(raw)):
        with pytest.raises(ValueError, match="meter_reference"):
            MeterReference.from_frame(bad)
        assert read_meter(bad, ref, t=0) is None


@pytest.mark.parametrize("cut", [np.s_[38:94, 1796:1844], np.s_[606:814, 1465:1626]])
def test_both_window_markers_are_mandatory(ref, cut):
    f = meter()
    f[cut] = 0
    assert read_meter(f, ref, t=0) is None


@pytest.mark.parametrize("quality", [95, 75, 50])
def test_encoded_pointer_inside_green_zone_preserves_both_edges(ref, quality):
    f = meter()
    ok, compressed = cv2.imencode(".jpg", f, [cv2.IMWRITE_JPEG_QUALITY, quality])
    assert ok
    q = read_meter(cv2.imdecode(compressed, cv2.IMREAD_COLOR), ref, t=1.5)
    assert q is not None and q.t == 1.5 and q.score > 0.936
    assert abs(q.x - 756) <= 1
    assert abs(q.left - 680) <= 2 and abs(q.right - 900) <= 2


@pytest.mark.parametrize(
    "rw,gw,valid",
    [
        (9, 89, True),
        (21, 601, True),
        (8, 200, False),
        (22, 200, False),
        (13, 88, False),
        (13, 602, False),
    ],
)
def test_pixel_widths_are_inclusive(ref, rw, gw, valid):
    q = read_meter(meter(600, gw, 400, rw), ref, t=0)
    assert (q is not None) == valid
    if q:
        assert q.x == 400 + (rw - 1) / 2 and q.zone == (600, 599 + gw)


def test_vertical_support_and_strict_color_thresholds(ref):
    f = meter(pointer=500)
    f[326:395] = 0
    f[326:350, 500:513] = (95, 104, 140)
    f[326:342, 700:920] = (72, 85, 67)
    assert read_meter(f, ref, t=1).zone == (700, 919)
    for row, left, right in ((349, 500, 513), (341, 700, 920)):
        broken = f.copy()
        broken[row, left:right] = 0
        assert read_meter(broken, ref, t=1) is None


def test_only_the_red_pointer_can_split_the_green_zone(ref):
    for pointer in (672, 680, 885, 896, 901):
        assert read_meter(meter(pointer=pointer), ref, t=1) is None
    assert read_meter(meter(pointer=883), ref, t=1).zone == (680, 900)
    for patch, color in [
        (np.s_[326:395, 400:413], RED),
        (np.s_[326:395, 440:560], GREEN),
        (np.s_[326:395, 810:816], 0),
        (np.s_[326:395, 744:769], 0),
    ]:
        f = meter()
        f[patch] = color
        assert read_meter(f, ref, t=1) is None
    f = meter(pointer=520)
    f[326:395, 754:766] = 0
    assert read_meter(f, ref, t=1) is None


def test_ignore_only_a_tiny_compression_fringe(ref):
    f = meter()
    f[332:390, 677:679] = GREEN
    f[332:390, 902] = GREEN
    assert read_meter(f, ref, t=0).zone == (680, 900)
    f[332:390, 676] = GREEN
    assert read_meter(f, ref, t=0) is None


def test_pointer_must_cover_the_gap_and_cannot_bridge_more_than_24_columns(ref):
    f = meter(red_width=21)
    f[326:395, 748:750] = 0
    f[326:395, 771] = 0
    assert read_meter(f, ref, t=1).zone == (680, 900)
    f[326:395, 772] = 0
    assert read_meter(f, ref, t=1) is None


@pytest.mark.parametrize("bad", [None, -1, True, float("nan"), float("inf")])
def test_invalid_capture_times_are_not_observations(ref, bad):
    assert read_meter(meter(), ref, t=bad) is None


A = Reading(1.0, 500, 980, 1180, 0.98)
B = replace(A, t=1.5, x=743)


@pytest.mark.parametrize("speed", [402, 450, 486, 534, -402, -470, -486, -534])
def test_plan_projects_one_pass_in_the_observed_direction(speed):
    second = replace(B, x=800 if speed > 0 else 1360)
    first = replace(A, x=second.x - 0.5 * speed)
    plan = plan_meter(first, second, now=1.6)
    expected = (1 if speed > 0 else -1) * (0.41 * abs(speed) + 0.59 * 486)
    assert plan.speed == pytest.approx(expected)
    assert plan.target == 1080 and plan.sample == second
    assert plan.hit_at == pytest.approx(1.5 + (1080 - second.x) / expected)
    assert plan.send_at == pytest.approx(plan.hit_at - 0.156)


@pytest.mark.parametrize(
    "change",
    [
        dict(left=981),
        dict(right=1181),
        dict(left=981, right=1179),
        dict(score=0.936),
        dict(t=1),
        dict(t=1.199),
        dict(t=2.041),
        dict(t=float("nan")),
        dict(x=500),
        dict(x=700.5),
        dict(x=767.5),
        dict(x=260),
        dict(x=float("inf")),
    ],
)
def test_no_projection_for_a_changed_zone_bad_clock_bounce_or_implausible_speed(change):
    q = replace(B, **change)
    assert plan_meter(A, q, now=q.t) is None


def test_horizon_uses_decision_time_and_never_uses_a_stale_capture():
    p = plan_meter(A, B, now=1.6)
    assert plan_meter(A, B, now=p.send_at - 0.1039) is None
    assert plan_meter(A, B, now=p.send_at - 0.1041) is not None
    far = replace(B, left=1200, right=1400)
    first = replace(A, left=1200, right=1400)
    p = plan_meter(first, far, now=1.8)
    assert plan_meter(first, far, now=p.send_at - 0.9359) is not None
    assert plan_meter(first, far, now=p.send_at - 0.9361) is None
    for now in (1.49, 2.55, float("nan"), True):
        assert plan_meter(A, B, now=now) is None
    assert plan_meter(None, B, now=1.6) is None
    distant = replace(B, left=1400, right=1600)
    earlier = replace(A, left=1400, right=1600)
    assert plan_meter(earlier, distant, now=2.54) is not None
    assert plan_meter(earlier, distant, now=2.541) is None


@pytest.mark.parametrize("dt", [0.2, 1.04])
def test_sampling_window_includes_both_limits(dt):
    first = replace(A, x=740 - 480 * dt)
    second = replace(B, t=first.t + dt, x=740)
    assert plan_meter(first, second, now=second.t) is not None


def test_only_new_visual_evidence_can_describe_the_follow_up():
    p = plan_meter(A, B, now=1.6)
    later = replace(B, t=p.hit_at + 0.4, x=1200)
    assert meter_outcome(B, later, plan=p) == "unchanged"
    moved = replace(later, left=690, right=870)
    assert meter_outcome(B, moved, plan=p) == "zone_changed"
    for q in (
        None,
        B,
        replace(later, t=p.hit_at),
        replace(later, score=0.80),
        replace(later, left=992),
        replace(later, left=981, right=1179),
    ):
        assert meter_outcome(B, q, plan=p) == "unconfirmed"
    assert meter_outcome(A, moved, plan=p) == "unconfirmed"

"""Synthetic BGR road probes only."""

import cv2
import numpy as np
import pytest

from scripts.pilot.black_russia_front_silhouette import (
    FrontSilhouette,
    Silhouette,
    front_silhouette,
)


def probe(*, width=16, height=20, x=272, bottom=88, background=195, dark=72):
    view = np.full((320, 544, 3), background, np.uint8)
    view[bottom - height : bottom, x - width // 2 : x - width // 2 + width] = dark
    return view


def sample(i, *, side=1, **kwargs):
    return probe(width=14 + i // 2, height=12 + i, x=272 + side * (i - 20), **kwargs)


def observe(tracker, i, **changes):
    args = dict(seq=i, ms=1200 + 120 * i, yaw=30.0, heading=28.0, trusted=True, view=sample(i))
    return tracker.observe(**(args | changes))


@pytest.mark.parametrize("side", [-1, 1])
@pytest.mark.parametrize("brightness", [0.72, 1.0, 1.15])
def test_growing_shape_on_either_side_survives_lighting_and_jpeg(side, brightness):
    tracker = FrontSilhouette()
    for i in range(7):
        view = cv2.convertScaleAbs(sample(i, side=side), alpha=brightness)
        ok, data = cv2.imencode(".jpg", view, [cv2.IMWRITE_JPEG_QUALITY, 65])
        assert ok
        view = cv2.imdecode(data, cv2.IMREAD_COLOR)
        result = observe(tracker, i, view=view, yaw=30 + 0.15 * i, heading=28 + 0.15 * i)
        assert result.kind == ("growing" if i == 6 else "candidate")
    assert result.samples == 7 and result.span_ms == 720
    assert result.shape.height >= 34
    assert not any(hasattr(result, k) for k in ("safe", "clear", "power", "brake", "steer", "cmd"))
    assert observe(tracker, 7, view=None).kind == "unknown"
    assert observe(tracker, 8).samples == 1


def test_native_pixel_conversion_no_mutation_and_no_frame_retention():
    view = probe(x=256)
    expected = Silhouette(left=912, top=408, width=32)
    before = view.copy()
    assert front_silhouette(view) == expected
    tracker = FrontSilhouette()
    first = observe(tracker, 0, view=view)
    np.testing.assert_array_equal(view, before)
    view.fill(255)
    assert first.shape == expected and first.shape.centre == 928 and first.shape.height == 40
    assert observe(tracker, 1, view=view).kind == "unknown"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"width": 4},  # lamp post
        {"width": 8, "height": 40},
        {"width": 44, "height": 10},  # wide overhead sign
        {"width": 38, "bottom": 78},
        {"bottom": 87},  # object ends above the expected band
        {"height": 8},
        {"height": 80},
        {"width": 64, "height": 54},
        {"x": 232},  # outside central corridor
        {"dark": 174},  # one threshold but no stable support
    ],
)
def test_unsupported_silhouettes(kwargs):
    assert front_silhouette(probe(**kwargs)) is None


def test_ambiguous_shapes_and_unstable_edges_are_not_associated():
    pair = np.minimum(probe(x=250), probe(x=292))
    assert front_silhouette(pair) is None
    weak_edge = probe(width=30, dark=174)
    assert front_silhouette(np.minimum(probe(), weak_edge)) is None
    sparse = probe()
    sparse[69:87, 266:278] = 195
    assert front_silhouette(sparse) is None


def test_flat_images_unsupported_views_and_uncertain_inputs():
    malformed = [
        None,
        1,
        np.zeros((1080, 1920, 3), np.uint8),
        probe().astype(np.float32),
        probe()[:, :, 0],
    ]
    for value in (0, 15, 20, 255):
        malformed.append(np.full((320, 544, 3), value, np.uint8))
    for image in malformed:
        assert front_silhouette(image) is None
        assert observe(FrontSilhouette(), 1, view=image).kind == "unknown"


@pytest.mark.parametrize(
    "change",
    [
        {"trusted": False},
        {"trusted": 1},
        {"yaw": None},
        {"yaw": float("inf")},
        {"heading": float("nan")},
        {"heading": 23},
        {"heading": True},
        {"seq": True},
        {"ms": -1},
        {"ms": 1.2},
    ],
)
def test_missing_pose_or_trust_breaks_the_track(change):
    tracker = FrontSilhouette()
    for i in range(6):
        observe(tracker, i)
    assert observe(tracker, 6, **change).kind == "unknown"
    assert observe(tracker, 7).samples == 1


@pytest.mark.parametrize(
    "change",
    [
        {"seq": 5},
        {"seq": 7},
        {"ms": 1800},
        {"ms": 1879},
        {"ms": 2021},
        {"yaw": 31.1},
        {"heading": 26.9},
        {"view": probe(x=287)},
        {"view": probe(height=26)},
    ],
)
def test_drop_duplicate_time_gap_or_identity_change_starts_again(change):
    tracker = FrontSilhouette()
    for i in range(6):
        assert observe(tracker, i).kind == "candidate"
    result = observe(tracker, 6, **change)
    assert result.kind == "candidate" and result.samples == 1 and result.span_ms == 0


def test_motion_without_both_growth_cues_or_stable_camera_is_insufficient():
    sequences = [
        [probe() for _ in range(10)],
        [probe(width=22 - i, height=24 - i) for i in range(10)],
        [probe(width=16, height=12 + i) for i in range(10)],
        [probe(width=14 + i, height=20) for i in range(10)],
        [probe(width=14 + i, height=12 + 4 * (i >= 4)) for i in range(10)],
    ]
    for views in sequences:
        tracker = FrontSilhouette()
        for i, view in enumerate(views):
            assert observe(tracker, i, view=view).kind != "growing"
    for step, dt in ((0.5, 120), (0, 85), (0, 200)):
        tracker = FrontSilhouette()
        for i in range(9):
            assert (
                observe(tracker, i, yaw=30 + i * step, heading=30 + i * step, ms=i * dt).kind
                != "growing"
            )


def test_angle_wrap_and_fixed_window_with_a_later_loss_of_evidence():
    tracker = FrontSilhouette()
    for i in range(9):
        angle = 180 if i % 2 == 0 else -180
        result = observe(tracker, i, yaw=angle, heading=angle)
    assert result.kind == "growing" and result.samples == 7 and result.span_ms == 720
    result = observe(tracker, 9, view=np.full_like(sample(9), 200))
    assert result.kind == "unknown" and result.samples == 0


def test_fixed_size_marker_and_a_high_object_on_a_crest_are_not_confirmed():
    tracker = FrontSilhouette()
    for i in range(10):
        frame = probe(width=24, height=30, x=238 + 2 * i)
        assert observe(tracker, i, view=frame).kind == "candidate"
    for i in range(10, 17):
        frame = probe(width=25 + i, height=6 + i, x=274, bottom=50)
        assert observe(tracker, i, view=frame).kind == "unknown"


def test_a_growing_sign_can_mimic_a_vehicle_but_has_no_class_or_clearance():
    tracker = FrontSilhouette()
    for i in range(7):
        board = probe(width=16 + i, height=14 + i, x=270)
        observed = observe(tracker, i, view=board)
    assert observed.kind == "growing"
    assert not hasattr(observed, "vehicle") and not hasattr(observed, "clear")

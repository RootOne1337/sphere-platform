"""Image-only fixture transfer preserves row identity and fails closed."""
from dataclasses import replace
from hashlib import sha256

import cv2 as cv
import numpy as np
import pytest

from scripts.pilot.check_vehicle_assist_transfer import AssistTransfer
from scripts.pilot.check_vehicle_measured_provider import Anchor, Frame, Measurements


def scene(mask=None):
    noise = np.random.default_rng(61).integers(0, 256, (135, 240), np.uint8)
    gray = cv.resize(noise, (960, 540), interpolation=cv.INTER_CUBIC)
    if mask is None:
        mask = np.full_like(gray, 255)
    tracker = AssistTransfer({'mask': mask, 'native_ids': np.arange(1, 57)}, query_mask=np.full_like(mask, 255))
    coords = np.array([(x, y) for y in range(100, 410, 60) for x in range(210, 680, 60)], np.float32)
    indices = np.arange(len(coords))
    frames = []
    for i in range(3):
        xy = np.float32([[1, 0, 2 * i], [0, 1, -i]])
        image = cv.warpAffine(gray, xy, (960, 540), borderMode=cv.BORDER_REFLECT)
        frames.append(Frame(image, sha256(image.tobytes()).hexdigest(), i + 10, 1. + i * .033))
    anchor = Anchor(frames[0], Measurements(indices, coords))
    return tracker, frames, anchor


@pytest.mark.parametrize('method', ['dis_raw', 'dis_hp', 'lk_raw', 'lk_hp'])
def test_tracks_measured_pixels_to_the_newest_frame(method):
    tracker, frames, source = scene()
    result = tracker.transfer(frames, source, method=method)
    assert result is not None and result.stage == 'propagated'
    assert len(result.rows) >= 40
    expected = source.inliers.pixels[result.rows] + (4, -2)
    np.testing.assert_allclose(result.pixels, expected, atol=.5)
    assert not result.rows.flags.writeable
    assert not result.pixels.flags.writeable


def test_rejects_stale_misaligned_or_repeated_path(monkeypatch):
    tracker, frames, source = scene()

    def must_not_run(*args):
        raise AssertionError('invalid chain reached optical flow')

    monkeypatch.setattr(tracker, '_dense_pair', must_not_run)
    first, middle, end = frames
    assert tracker.transfer([middle, end], source) is None
    assert tracker.transfer([first, end, middle], source) is None
    assert tracker.transfer([first, replace(end, received_at=1.121)], source) is None
    assert tracker.transfer([first, replace(end, rgb_sha256=first.rgb_sha256)], source) is None
    late = [replace(end, receiver_sequence=20 + i, received_at=1.1 + i * .1,
                    rgb_sha256=f'{i + 1:064x}') for i in range(3)]
    assert tracker.transfer([first, *late], source) is None
    crowded = [replace(end, receiver_sequence=20 + i, received_at=1.01 + i * .01,
                       rgb_sha256=f'{i + 1:064x}') for i in range(9)]
    assert tracker.transfer([first, *crowded], source) is None


def test_rejects_duplicate_native_id_and_never_uses_masked_pixels(monkeypatch):
    mask = np.full((540, 960), 255, np.uint8)
    mask[:, :260] = 0
    tracker, frames, source = scene(mask)
    tracker.native_ids[1] = tracker.native_ids[0]
    assert tracker.transfer(frames, source) is None
    tracker.native_ids[1] = 2

    def moves_into_mask(_first, _current, pixels):
        shifted = pixels.copy()
        shifted[:, 0] = 252
        return shifted, np.ones(len(shifted), dtype=bool)

    monkeypatch.setattr(tracker, '_dense_pair', moves_into_mask)
    assert tracker.transfer(frames, source) is None


def test_drops_ambiguous_target_pixels_instead_of_reusing_them(monkeypatch):
    tracker, frames, source = scene()

    def collide(_first, _current, pixels):
        target = pixels.copy()
        target[1] = target[0]
        return target, np.ones(len(target), dtype=bool)

    monkeypatch.setattr(tracker, '_dense_pair', collide)
    result = tracker.transfer(frames[:2], source)
    assert result is not None
    np.testing.assert_array_equal(result.rows, source.inliers.rows[2:])


def test_partial_measurements_require_an_explicit_bounded_fusion_request(monkeypatch):
    tracker, frames, source = scene()

    def retain_eight(_first, _current, pixels):
        return pixels.copy(), np.arange(len(pixels)) < 8

    monkeypatch.setattr(tracker, '_dense_pair', retain_eight)
    assert tracker.transfer(frames, source) is None
    result = tracker.transfer(frames, source, min_rows=8)
    assert result is not None and len(result.rows) == 8
    with pytest.raises(ValueError, match='vehicle_assist_transfer_min_rows'):
        tracker.transfer(frames, source, min_rows=7)

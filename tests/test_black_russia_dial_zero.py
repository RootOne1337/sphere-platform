"""Synthetic analytical shapes only. No captures, calibration bank or control input."""

import cv2
import numpy as np
import pytest

from scripts.pilot import black_russia_gauge as gauge
from scripts.pilot.black_russia_dial_zero import zero_digit


def _oval():
    """Draw two independent tilted superellipses with a soft boundary."""
    y, x = np.ogrid[:40, :80]
    outer = abs((x - 39.8 + 0.15 * (y - 21)) / 9.6) ** 2.3 + abs((y - 21) / 12.6) ** 2.3
    inner = abs((x - 40 + 0.11 * (y - 20.7)) / 4.4) ** 2.3 + abs((y - 20.7) / 8) ** 2.3
    gray = np.full((40, 80), 110, np.uint8)
    gray[(outer <= 1.03) & (inner >= 0.965)] = 251
    gray[(outer <= 1) & (inner >= 1)] = 253
    return gray


def test_single_glyph_is_evidence_only_and_does_not_modify_input():
    gray = _oval()
    before = gray.copy()
    gray.flags.writeable = False
    assert gauge.speed(gray) is None
    assert zero_digit(gray) is True
    assert gauge.speed(gray) is None
    np.testing.assert_array_equal(gray, before)


def test_wrong_shape_or_type():
    gray = _oval()
    for test in (
        None,
        0,
        gray.tolist(),
        gray.T,
        gray[::2, ::2],
        gray[1:],
        gray[..., None],
        gray.astype(np.uint16),
        gray.astype(float),
        gray.astype(bool),
    ):
        assert zero_digit(test) is False


def test_empty_noise_and_unrelated_text():
    for value in range(256):
        assert zero_digit(np.full((40, 80), value, np.uint8)) is False
    rng = np.random.default_rng(907)
    for _ in range(32):
        assert not zero_digit(rng.integers(210, 256, (40, 80), dtype=np.uint8))
    for label in ("0", "O", "6", "8", "9", "10", "20", "30", "40", "00", "100", "KM/H"):
        gray = np.full((40, 80), 206, np.uint8)
        cv2.putText(gray, label, (30, 32), cv2.FONT_HERSHEY_SIMPLEX, 1, 253, 4)
        assert not zero_digit(gray)


@pytest.mark.parametrize("leading", ["1", "2", "3", "4"])
def test_clipped_tens_cannot_recenter_a_trailing_oval(leading):
    gray = np.roll(_oval(), 11, axis=1)
    cv2.putText(gray, leading, (17, 33), cv2.FONT_HERSHEY_SIMPLEX, 1, 253, 4)
    for cutoff in (0, 20, 29, 34, 41):
        for height in (16, 29, 40):
            for fill in (0, 110, 251, 253, 255):
                damaged = gray.copy()
                damaged[:height, :cutoff] = fill
                assert not zero_digit(damaged)


def test_displaced_occluded_broken_and_double_loops():
    for axis in (0, 1):
        for offset in (-11, -1, 1, 11):
            assert not zero_digit(np.roll(_oval(), offset, axis=axis))
    for y in (10, 14, 19, 24, 29):
        gray = _oval()
        gray[y : y + 3, 29:51] = 110
        assert not zero_digit(gray)
    for ink in (250, 253):
        gray = _oval()
        gray[20, 35:46] = ink
        assert not zero_digit(gray)
    gray = _oval()
    gray[9:15, 41] = 110
    assert not zero_digit(gray)
    gray = _oval()
    gray[16:25, 38:43] = 253
    assert not zero_digit(gray)


def test_soft_edge_must_shrink_the_hole():
    gray = _oval()
    gray[gray == 251] = 110
    assert not zero_digit(gray)
    gray = _oval()
    centre = gray[13:29, 36:45]
    centre[centre == 251] = 110
    assert not zero_digit(gray)


def test_only_small_local_flare_with_halo_is_permitted():
    gray = _oval()
    gray[36, 36:41] = 251
    gray[36, 37] = 254
    assert zero_digit(gray) is True
    gray[36, 38] = 255
    assert zero_digit(gray) is True
    gray[36, 23] = 255
    assert not zero_digit(gray)
    for level in (250, 253, 254, 255):
        remote = _oval()
        remote[16, 12] = level
        assert not zero_digit(remote)
    for region in [(slice(9, 34), slice(27, 29)), (slice(35, 38), slice(30, 34))]:
        noisy = _oval()
        noisy[region] = 255
        assert not zero_digit(noisy)
    for y, x in ((12, 31), (20, 39), (16, 51)):
        hot = _oval()
        hot[y, x] = 255
        assert not zero_digit(hot)


def test_old_reader_may_abstain_but_cannot_disagree(monkeypatch):
    passes = len(gauge.THRESHOLDS + gauge.SNOW)
    gray = _oval()
    for conflict in range(passes):
        votes = [None] * passes
        votes[:2] = [0.0, 0.0]
        votes[conflict] = 10.0
        values = iter(votes)
        monkeypatch.setattr(gauge, "_read_image", lambda _: (next(values), 92, ""))
        assert not zero_digit(gray)
    monkeypatch.setattr(gauge, "_read_image", lambda _: (None, 0, ""))
    assert zero_digit(gray) is True


@pytest.mark.parametrize("exc", [OSError, ValueError, KeyError, TypeError, cv2.error])
def test_unavailable_ocr_cannot_verify_a_zero(monkeypatch, exc):
    def broken(_):
        raise exc("unavailable")

    monkeypatch.setattr(gauge, "_read_image", broken)
    assert not zero_digit(_oval())

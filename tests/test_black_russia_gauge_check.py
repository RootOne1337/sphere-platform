"""Only invented glyphs. No native game frames, profiles or control loop."""

import cv2
import numpy as np
import pytest

from scripts.pilot import black_russia_gauge as gauge
from scripts.pilot.black_russia_gauge_check import read_nine


def _nine():
    """Invented block lettering with one counter and an antialiased edge."""
    gray = np.full((40, 80), 110, np.uint8)
    for y, inset in enumerate((6, 4, 2, 1), 9):
        gray[y, 30 + inset : 50 - inset] = 253
        gray[y, 29 + inset : 30 + inset] = 251
        gray[y, 50 - inset : 51 - inset] = 251
    gray[13:19, 30:50] = 253
    gray[13:19, 37:45] = 110
    for y in (13, 18):
        gray[y, (37, 44)] = 253
        gray[y, (38, 43)] = 251
    for y, width in enumerate((19, 17, 13, 9), 19):
        gray[y, 49 - width : 49] = 253
    gray[23:26, 43:48] = 253
    gray[26:29, 30:35] = 253
    gray[26:29, 41:47] = 253
    for y, inset in enumerate((0, 0, 2, 3, 5), 29):
        gray[y, 30 + inset : 43] = 253
    gray[29, 43:46] = 253
    return gray


def test_only_native_shape_and_no_mutation():
    gray = _nine()
    before = gray.copy()
    gray.flags.writeable = False
    assert gauge.speed(gray) is None
    assert read_nine(gray) == 9
    np.testing.assert_array_equal(gray, before)


def test_wrong_shape_type_and_missing_dial():
    gray = _nine()
    for invalid in (
        None,
        9,
        gray.tolist(),
        gray.T,
        gray[::2, ::2],
        gray[..., None],
        gray.astype(np.uint16),
        gray.astype(np.float32),
        gray.astype(bool),
    ):
        assert read_nine(invalid) is None


def test_blank_noise_or_service_label():
    for value in range(256):
        assert read_nine(np.full((40, 80), value, np.uint8)) is None
    rng = np.random.default_rng(625)
    for _ in range(8):
        assert read_nine(rng.integers(210, 254, (40, 80), dtype=np.uint8)) is None
    for label in ("9", "FPS 9", "TAXI", "x9", "KM/H", "1:09", "GPS", "WAIT", "CASH"):
        gray = np.full((40, 80), 210, np.uint8)
        cv2.putText(gray, label, (12, 31), cv2.FONT_HERSHEY_SIMPLEX, 0.9, 253, 2)
        assert read_nine(gray) is None


@pytest.mark.parametrize("leading", ["1", "2", "3"])
def test_occlusion_cannot_recenter_a_trailing_nine(leading):
    gray = np.roll(_nine(), 11, axis=1)
    cv2.putText(gray, leading, (17, 33), cv2.FONT_HERSHEY_SIMPLEX, 1, 253, 3)
    for cutoff in (0, 20, 27, 34, 41):
        for ink in (0, 110, 253):
            for height in (16, 26, 34, 40):
                damaged = gray.copy()
                damaged[:height, :cutoff] = ink
                assert read_nine(damaged) is None


def test_displaced_truncated_or_overwritten():
    for axis in (0, 1):
        for amount in (-1, 1):
            assert read_nine(np.roll(_nine(), amount, axis=axis)) is None
    for y in (8, 13, 19, 24, 29):
        gray = _nine()
        gray[y : y + 5, 29:52] = 110
        assert read_nine(gray) is None
    for ink in (250, 253, 254, 255):
        gray = _nine()
        gray[14, 11] = ink
        assert read_nine(gray) is None


def test_reject_extra_hole_broken_loop_or_wrong_tail():
    gray = _nine()
    gray[22:26, 34] = 253
    gray[22, 34:41] = 253
    assert read_nine(gray) is None
    gray = _nine()
    gray[9:14, 40] = 110
    assert read_nine(gray) is None
    gray = _nine()
    gray[29:34, :] = np.roll(gray[29:34, :], 2, axis=1)
    assert read_nine(gray) is None


def test_antialiasing_is_required_on_the_same_hole():
    gray = _nine()
    gray[gray == 251] = 110
    assert read_nine(gray) is None
    gray = _nine()
    gray[13:19, 37:45][gray[13:19, 37:45] == 251] = 110
    assert read_nine(gray) is None


def test_veto_even_one_conflict_in_any_normal_or_bright_pass(monkeypatch):
    for conflict in range(len(gauge.THRESHOLDS + gauge.SNOW)):
        readings = [None] * len(gauge.THRESHOLDS + gauge.SNOW)
        readings[0:2] = [9, 9]
        readings[conflict] = 19
        observations = iter(readings)
        monkeypatch.setattr(gauge, "_read_image", lambda _: (next(observations), 81, ""))
        assert read_nine(_nine()) is None


@pytest.mark.parametrize("error", [OSError, ValueError, KeyError, TypeError, cv2.error])
def test_missing_or_unverifiable_font_is_unknown(monkeypatch, error):
    def unavailable(_):
        raise error("font unavailable")

    monkeypatch.setattr(gauge, "_read_image", unavailable)
    assert read_nine(_nine()) is None


def test_confirmation_is_only_auxiliary_evidence(monkeypatch):
    # A saturated crop can pass this shape check while the normal reader
    # declines it. Do not feed this result into that reader as a native source.
    gray = _nine()
    gray[gray == 110] = 198
    monkeypatch.setattr(gauge, "_read_image", lambda _: (None, 0, ""))
    assert read_nine(gray) == 9
    assert gauge.speed(gray) is None

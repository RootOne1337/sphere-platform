"""Synthetic HUD examples only. No private captures or client assets are needed."""

from __future__ import annotations

from dataclasses import replace

import cv2
import numpy as np
import pytest

from scripts.pilot.black_russia_marker import MarkerReader, check_pair


def _draw_pin(frame, x, y, label):
    red = (65, 65, 254)
    cv2.circle(frame, (x, y - 8), 18, red, -1)
    points = np.array([(x - 17, y - 3), (x + 17, y - 3), (x, y + 27)], np.int32)
    cv2.fillConvexPoly(frame, points, red)
    cv2.circle(frame, (x, y - 8), 9, (50, 50, 50), -1)
    centres = (-26, -9, 20) if len(label) == 2 else (-17, 12)
    for symbol, centre in zip(label + "M", centres, strict=True):
        mask = np.zeros((40, 40), np.uint8)
        cv2.putText(mask, symbol, (4, 28), cv2.FONT_HERSHEY_SIMPLEX, 1, 255, 2)
        left, top, w, h = cv2.boundingRect(mask)
        width = 20 if symbol == "M" else 14
        glyph = cv2.resize(
            mask[top : top + h, left : left + w], (width, 21), interpolation=cv2.INTER_NEAREST
        )
        x0 = x + centre - width // 2
        frame[y + 40 : y + 61, x0 : x0 + width][glyph > 0] = 255
    return frame


def _example(label="28", x=960, y=550):
    return _draw_pin(np.full((1080, 1920, 3), 50, np.uint8), x, y, label)


def _samples():
    for value in (10, 23, 45, 67, 8, 9):
        yield _example(str(value)), 960, 550, value


@pytest.fixture(scope="module")
def reader():
    return MarkerReader.calibrate(_samples())


def test_calibration_roundtrip_and_unseen_combinations(tmp_path, reader):
    path = tmp_path / "references.npz"
    reader.save(path)
    restored = MarkerReader.load(path)
    for value in (1, 2, 3, 4, 5, 6, 7, 8, 9, 20, 39, 67, 84, 99):
        marker = restored(_example(str(value), 750, 375))
        assert (marker.x, marker.y, marker.metres) == (750, 375, value)
        assert not marker.clipped
        assert marker.score > 0.99
        assert marker.digit_score == 1


@pytest.mark.parametrize("x,y", [(67, 450), (1853, 500), (1100, 979), (900, 80)])
def test_edge_distance_does_not_authorise_aiming(reader, x, y):
    first = reader(_example("22", x, y))
    second = reader(_example("22", x, y))
    assert first.metres == 22 and first.clipped
    assert check_pair(first, second) is None


def test_pair_requires_stationary_agreement(reader):
    first = reader(_example())
    second = reader(_example("28", 963, 554))
    assert check_pair(first, second) is second
    assert check_pair(first, first) is None
    for bad in (
        None,
        replace(second, x=964),
        replace(second, clipped=True),
        replace(second, metres=None),
        replace(second, metres=27),
        replace(second, score=0.8),
        replace(second, digit_score=0.8),
        replace(second, digit_score=float("nan")),
    ):
        assert check_pair(first, bad) is None
        assert check_pair(bad, first) is None


def test_untrusted_or_missing_frame(reader):
    assert reader(None) is None
    assert reader(np.zeros((720, 1280, 3), np.uint8)) is None
    assert reader(np.zeros((1080, 1920, 4), np.uint8)) is None
    assert reader(np.zeros((1080, 1920, 3), np.float32)) is None
    assert reader(np.zeros((1080, 1920, 3), np.uint8)) is None
    assert reader(_example()[:, :, ::-1]) is None


def test_ambiguous_pin_and_occlusion_abstain(reader):
    assert reader(_draw_pin(_example(), 1100, 510, "14")) is None
    frame = _example("7")
    frame[540:551, 930:990] = (0, 230, 255)
    assert reader(frame) is None
    # Partial frame boundary, with legible complete text.
    assert reader(_example("2", y=18)) is None


@pytest.mark.parametrize("label", ["0", "03", "A", "A8"])
def test_bad_numbers_are_diagnostic_only(reader, label):
    obs = reader(_example(label))
    assert obs.metres is None and obs.digit_score == 0
    assert check_pair(obs, reader(_example(label))) is None


@pytest.mark.parametrize("left,right", [(-35, -18), (-17, 0), (9, 32)])
def test_missing_digit_or_unit_cannot_collapse_to_single_number(reader, left, right):
    frame = _example()
    frame[590:611, 960 + left : 960 + right] = 50
    assert reader(frame).metres is None


def test_only_white_text_on_the_expected_baseline(reader):
    frame = _example()
    frame[590:611, 923:993, 0] = 0
    assert reader(frame).metres is None
    frame = _example()
    frame[590:620] = np.roll(frame[590:620], 6, axis=0)
    assert reader(frame).metres is None


def test_one_pixel_extension_preserves_text_alignment(reader):
    frame = _example("27")
    # A thin extra column connected to the left edge of the second symbol.
    rows = np.flatnonzero(frame[590:611, 944, 0] == 255)
    assert rows.size
    frame[590 + rows[0], 943] = 255
    assert reader(frame).metres == 27


def test_read_distance_uses_independent_centre_without_asserting_pin(reader):
    frame = _example("6")
    frame[540:551, 930:990] = (0, 230, 255)
    assert reader(frame) is None
    assert reader.read_distance(frame, 960, 550) == (6, 1.0)
    assert reader.read_distance(frame, np.int32(960), np.uint16(550)) == (6, 1.0)
    assert reader.read_distance(frame, 950, 550) == (None, 0.0)
    frame[590:611, 960:990] = 50
    assert reader.read_distance(frame, 960, 550) == (None, 0.0)


def test_read_distance_rejects_bad_frames_and_coordinates(reader):
    frame = _example()
    for bad in (None, frame[:, :, 0], frame[:720], np.empty(frame.shape, np.float32)):
        assert reader.read_distance(bad, 960, 550) == (None, 0.0)
    for x, y in (
        (None, 550),
        ("960", 550),
        (960.0, 550),
        (960, float("nan")),
        (True, 550),
        (960, False),
        (-1, 550),
        (960, -1),
        (1920, 550),
        (960, 1080),
    ):
        assert reader.read_distance(frame, x, y) == (None, 0.0)


def test_invalid_or_incomplete_calibration():
    with pytest.raises(ValueError, match="coordinates"):
        MarkerReader.calibrate([(_example(), 960, 18, 28)])
    with pytest.raises(ValueError, match="Empty"):
        MarkerReader.calibrate([])
    with pytest.raises(ValueError, match="Invalid"):
        MarkerReader.calibrate([next(_samples())])
    with pytest.raises(ValueError, match="Missing"):
        MarkerReader.calibrate([(_example("2"), 960, 550, 21)])
    with pytest.raises(ValueError, match="complete pin"):
        first = _example()
        first[500:585] = 50
        MarkerReader.calibrate([(first, 960, 550, 28)])
    with pytest.raises(ValueError, match="Conflicting"):
        MarkerReader.calibrate([*_samples(), (_example("2"), 960, 550, 3)])


def test_refuse_unsupported_template_file(tmp_path):
    path = tmp_path / "bad.npz"
    np.savez(path, other=np.ones((4, 4)))
    with pytest.raises(ValueError, match="fields"):
        MarkerReader.load(path)
    np.savez(
        path,
        pin=np.zeros((68, 56), np.uint8),
        labels=np.arange(11),
        glyphs=np.zeros((11, 22, 22), np.uint8),
    )
    with pytest.raises(ValueError, match="Invalid"):
        MarkerReader.load(path)

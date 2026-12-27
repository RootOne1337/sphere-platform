"""Synthetic two-tone arrows on moving and static maps, without game assets."""

from dataclasses import replace

import cv2
import numpy as np
import pytest

from scripts.pilot.black_russia_arrow_pair import ArrowSample, parked_pair


def radar(seed, degrees=90, *, scale=1, bright=(96, 220, 255), dark=(77, 176, 211)):
    image = np.full((234, 234, 3), (112, 98, 96), np.uint8)
    image[45:85, 65:165] = (69 + seed, 56, 55)
    image[120:180, 80:185] = (168, 151 + seed, 150)
    block = np.full((672, 672, 3), (112, 98, 96), np.uint8)
    vertices = np.array([[13, 0], [-14, 14], [-9.5, 0], [-14, -14]])
    c, s = np.cos(np.deg2rad(degrees)), np.sin(np.deg2rad(degrees))
    pts = (scale * vertices @ np.array([[c, -s], [s, c]]) + 21.05) * 16
    corners = pts.round().astype(np.int32)
    cv2.fillPoly(block, [corners[[0, 1, 2]]], bright)
    cv2.fillPoly(block, [corners[[0, 2, 3]]], dark)
    image[95:137, 95:137] = cv2.resize(block, (42, 42), interpolation=cv2.INTER_AREA)
    return image


def sample(i, **kwargs):
    return ArrowSample(
        radar(i, **kwargs), 500 + i * 120, 25.0, 0, (1.0, 2.0), "ocr", "fit", 0.85, 0.84, 0, 0
    )


@pytest.mark.parametrize("degrees", [-179, -120, -30, 0, 55, 90, 110, 169, 179])
def test_stability_without_contours(degrees, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("contour call")

    monkeypatch.setattr(cv2, "findContours", forbidden)
    a, b = [sample(i, degrees=degrees) for i in range(2)]
    before = b.roi.copy()
    result = parked_pair((a, b))
    assert result is not None
    assert result.glyph_delta_deg == result.heading_delta_deg == 0
    assert result.glyph_span_deg == result.heading_span_deg == 0
    assert result.max_mask_difference_px == 0
    assert np.array_equal(before, b.roi)


def test_one_brightness_step_on_the_arrow_has_little_effect():
    a, b = sample(0), sample(1)
    a.roi[105, 116] = (70, 137, 156)
    b.roi[105, 116] = (70, 138, 157)
    result = parked_pair([a, b])
    assert result is not None
    assert abs(result.glyph_delta_deg) < 0.03
    assert 0 < result.max_mask_difference_px < 0.01


def test_signed_delta_across_north_and_pairwise_span():
    a, b, c = [replace(sample(i), yaw=yaw) for i, yaw in enumerate((179.96, -179.95, 179.94))]
    result = parked_pair([a, b, c])
    assert result is not None
    assert result.glyph_delta_deg == 0
    assert result.heading_delta_deg == pytest.approx(-0.02)
    assert result.heading_span_deg == pytest.approx(0.11)


@pytest.mark.parametrize("change", [0.5, 1.0, -2.0, 4.68, -15.0, 120.0, -120.0, 180.0])
def test_turn_even_with_false_zero_motion_inputs(change):
    assert parked_pair([sample(0), sample(1, degrees=90 + change)]) is None


@pytest.mark.parametrize("scale", [0.8, 0.95, 1.05, 1.2])
def test_wrong_size_even_if_both_frames_are_identical_in_scale(scale):
    assert parked_pair([sample(i, scale=scale) for i in range(2)]) is None


@pytest.mark.parametrize(
    "kwargs",
    [
        {"bright": (77, 176, 211), "dark": (96, 220, 255)},
        {"bright": (77, 176, 211)},
        {"bright": (106, 230, 255)},
        {"dark": (57, 156, 191)},
    ],
)
def test_wrong_palette_or_reversed_halves(kwargs):
    assert parked_pair([sample(i, **kwargs) for i in range(2)]) is None


def test_change_in_green_only_within_the_color_bands():
    tinted = sample(1, bright=(96, 222, 255), dark=(77, 178, 211))
    assert parked_pair([sample(0), tinted]) is None


@pytest.mark.parametrize(
    "bad",
    [
        {"source": "bridge"},
        {"meter": "contrast"},
        {"speed": None},
        {"speed": 1},
        {"speed": False},
        {"speed": np.nan},
        {"power": -1},
        {"steer": 1},
        {"power": 1},
        {"power": None},
        {"broad": True},
        {"glyphs": True},
        {"score": 0.719},
        {"fine": 0.679},
        {"score": np.inf},
        {"fine": np.nan},
        {"xy": (1.101, 2.0)},
        {"xy": (1.0, np.nan)},
        {"xy": [1.0, 2.0]},
        {"xy": (1.0,)},
        {"yaw": 25.16},
        {"yaw": np.nan},
        {"yaw": -335},
        {"ms": 500},
        {"ms": 499},
        {"ms": 559},
        {"ms": 676},
        {"ms": True},
        {"ms": 620.0},
        {"roi": np.zeros((233, 234, 3), np.uint8)},
        {"roi": np.zeros((234, 234, 3), np.float32)},
        {"roi": None},
        {"roi": np.zeros((234, 234, 3), np.uint8)},
    ],
)
def test_insufficient_evidence_in_any_observation(bad):
    a, b = sample(0), replace(sample(1), **bad)
    assert parked_pair([a, b]) is None
    assert parked_pair([a, b, sample(2)]) is None


def test_sequence_length_and_duplicates():
    a, b = sample(0), sample(1)
    for bad in (None, [], [a], [None, b], [a, b, sample(2), sample(3)]):
        assert parked_pair(bad) is None
    assert parked_pair([a, replace(b, roi=a.roi.copy())]) is None
    assert parked_pair([a, b, replace(sample(2), roi=a.roi.copy())]) is None


def test_small_steps_do_not_hide_accumulated_drift():
    steps = [replace(sample(i), xy=(1 + i * 0.08, 2.0)) for i in range(3)]
    assert parked_pair(steps[:2]) is not None
    assert parked_pair(steps[1:]) is not None
    assert parked_pair(steps) is None


def test_inconsistent_middle_and_missing_arrow_are_not_bridged():
    assert parked_pair([sample(0), sample(1, degrees=101), sample(2)]) is None
    b = sample(1)
    b.roi[116:136, 108:124] = 0
    assert parked_pair([sample(0), b]) is None


@pytest.mark.parametrize("rotation,dx", [(0, 1), (0, -0.5), (0.75, 0), (3.0, 0)])
def test_map_moves_while_arrow_and_reported_pose_are_frozen(rotation, dx):
    a, b = sample(0), sample(1)
    matrix = cv2.getRotationMatrix2D((116, 116), rotation, 1)
    matrix[0, 2] += dx
    moved = cv2.warpAffine(b.roi, matrix, (234, 234))
    moved[95:137, 95:137] = b.roi[95:137, 95:137]
    assert parked_pair([a, replace(b, roi=moved)]) is None


def test_ambiguous_texture_cannot_confirm_pose():
    seq = []
    for i in range(2):
        s = sample(i)
        flat = np.full_like(s.roi, (112 + i, 98 + i, 96 + i))
        flat[95:137, 95:137] = s.roi[95:137, 95:137]
        seq.append(replace(s, roi=flat))
    assert parked_pair(seq) is None

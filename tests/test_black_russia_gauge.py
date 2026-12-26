import numpy as np
import pytest

from scripts.pilot import black_russia_gauge as g


def test_missing_speed_is_not_zero():
    assert g.read_frame(None) is None
    assert g.read_frame(np.zeros((540, 960, 3), np.uint8)) is None
    assert g.speed(np.zeros((40, 80), np.uint8)) is None
    assert g.speed(np.zeros((80, 40), np.uint8)) is None


@pytest.mark.parametrize(
    "found,expected", [([0, 0], 0), ([12], None), ([12, 12, 17], None), ([12, None, 12], 12)]
)
def test_ocr_requires_agreement(monkeypatch, found, expected):
    it = iter(found)

    def read(bgr):
        assert bgr.shape == (540, 960, 3)
        return next(it, None), 0, None

    monkeypatch.setattr(g, "_read_image", read)
    assert g.read_frame(np.full((1080, 1920, 3), 100, np.uint8)) == expected


@pytest.mark.parametrize(
    "values,base,expected",
    [
        ([(0, 94), (0, 88), (0, 81)], [], 0),
        ([(14, 89), (14, 86), (14, 92)], [], 14),
        ([(7, 99), (7, 90)], [], None),
        ([(7, 88)] * 4, [], None),
        ([(7, 95)] * 4 + [(1, 81)], [], None),
        ([(7, 98)] * 3, [(17, 83)], None),
        ([(7, 98)] * 3, [(17, 83), (8, 92)], None),
    ],
)
def test_bright_dial_needs_stronger_support_and_no_conflicts(monkeypatch, values, base, expected):
    it = iter(base + [(None, 0)] * (len(g.THRESHOLDS) - len(base)) + values)
    monkeypatch.setattr(g, "_read_image", lambda _: (*next(it, (None, 0)), ""))
    image = np.full((40, 80), 212, np.uint8)
    image[14:28, 35:44] = 251
    assert g.speed(image) == expected


@pytest.mark.parametrize(
    "found,guess,expected",
    [
        ([], 15, 15),
        ([14], 15, None),
        ([14, 18], 14, None),
        ([], True, None),
        ([], 37, None),
        ([11, 11], 17, 11),
        ([0], 0, 0),
    ],
)
def test_native_ocr_never_overrules_an_existing_or_conflicting_reading(
    monkeypatch, found, guess, expected
):
    it = iter(found)
    monkeypatch.setattr(g, "_read_image", lambda _: (next(it, None), 0, None))
    img = np.full((40, 80), 221, np.uint8)
    img[11:29, 36:45] = 253
    assert g.speed(img, native=lambda _: guess) == expected


def test_bright_background_blank_or_noise_is_unknown():
    rng = np.random.default_rng(625)
    assert g.speed(np.full((40, 80), 255, np.uint8)) is None
    for _ in range(8):
        assert g.speed(rng.integers(210, 255, (40, 80), dtype=np.uint8)) is None


def test_magenta_front_line_signed_and_sparse():
    img = np.zeros((234, 234, 3), np.uint8)
    img[20:95, 109:116] = [224, 58, 214]
    assert g.line(img) == (0, -3.91)
    img[40:76] = 0
    assert g.line(img) is None


def test_reject_bend_two_lines_and_unsupported_geometry():
    img = np.zeros((234, 234, 3), np.uint8)
    for y in range(20, 96):
        x = 116 + round((y - 55) ** 2 / 55)
        img[y, x : x + 6] = [233, 31, 217]
    assert g.line(img) is None
    img[18:98, 92:99] = [252, 85, 244]
    assert g.line(img) is None
    assert g.line(img[1:]) is None

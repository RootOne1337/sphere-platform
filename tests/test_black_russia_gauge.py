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

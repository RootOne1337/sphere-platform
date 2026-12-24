"""No client files or GPU are needed for the sensor regression tests."""

import struct
import zipfile

import cv2
import numpy as np
import pytest

from scripts.pilot import black_russia_localizer as loc
from scripts.pilot.black_russia_radar import Uncertain


def make_tile():
    data = bytearray(349628)
    data[4:16] = b"\xabKTX 11\xbb\r\n\x1a\n"
    struct.pack_into(
        "<14I", data, 16, 0x04030201, 0x1401, 1, 6408, 32856, 32856, 256, 256, 0, 0, 1, 9, 0, 262144
    )
    data[72:76] = b"\xff\x00\x00\xff"
    return data


def test_tile_reader_checks_layout_and_skips_mip_levels(tmp_path):
    data = make_tile()
    y = loc.read_tile(data)
    assert y.shape == (256, 256) and 75 <= y[0, 0] <= 77 and not y[0, 1]
    for buf in (data[:71], data + b"x", b"\x00" * 349628):
        with pytest.raises(ValueError):
            loc.read_tile(buf)
    p = tmp_path / "fixture.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("Map/Images/MapTiles/radar0.btx", data)
    with pytest.raises(ValueError, match="Missing"):
        loc.load_atlas(p)


def test_relative_location_and_ambiguity():
    win = [0.88, 357, 1792 + 10.24, 1792 + 5.12, 0.91]
    same = [0.87, 358, 1803, 1798, 0.83]
    other = [0.55, 77, 500, 700, 0.62]
    hit = loc.select_ranked(np.array([win, same, other]))
    assert np.allclose(hit.xy, [20, -10]) and hit.yaw == -3
    for bad in (
        [win],
        [win, same],
        [win, [0.84, 33, 500, 700, 0.85]],
        [win, [float("nan"), 4, 2, 2, 0.75]],
    ):
        with pytest.raises(Uncertain):
            loc.select_ranked(np.array(bad))
    assert loc.agree(hit, hit) == hit
    for changed in (
        loc.Fix(hit.xy, hit.yaw, 0.9, 0.16, False),
        loc.Fix(hit.xy, 6, 0.99, 0.1, True),
        loc.Fix((23, -10), -3, 0.98, 0.3, True),
    ):
        with pytest.raises(Uncertain):
            loc.agree(hit, changed)


def test_neutral_colour_fallback_and_reject_flat():
    h = np.full((234, 234, 3), 80, np.uint8)
    with pytest.raises(Uncertain):
        loc.signal0(h)
    h[:, 100:] = 125
    signal, mask = loc.signal0(h)
    assert mask.sum() > 18000 and signal.std() > 0
    with pytest.raises(Uncertain):
        loc.signal0(h[1:])


def test_search_on_fresh_numeric_pattern_with_no_location_hint():
    rng = np.random.default_rng(42)
    # Geometric calibration fixture, independent of any captured screen.
    pattern = np.full((896, 896), 54, np.uint8)
    for x, y, size in rng.integers([5, 5, 5], [860, 860, 29], size=(390, 3)):
        cv2.rectangle(pattern, (x, y), (x + size, y + size // 2), int(rng.integers(93, 143)), -1)
    rot = cv2.getRotationMatrix2D((452, 468), 50, 2)
    rot[:, 2] += [116 - 452, 116 - 468]
    g = cv2.warpAffine(pattern, rot, (234, 234))
    h = np.stack([g + 20, g, g + 1], axis=2)
    proposals = loc.top_cpu(h, loc.atlas_grid(pattern, 4))
    best = loc.ref(h, pattern, proposals, limit=6)[0]
    assert np.linalg.norm(best[2:4] - [452, 468]) < 1.3
    assert abs(loc.wrap(best[1] - 40.0)) < 1.3


def test_no_shortcuts_on_invalid_local_prior():
    sensor = object.__new__(loc.RadarAtlas)
    sensor.raster = np.zeros((512, 512), dtype=np.uint8)
    with pytest.raises(Uncertain):
        sensor.local_fix(np.zeros((1080, 1920, 3), np.uint8), (0, 0), 0)

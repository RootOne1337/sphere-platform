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


def test_repeated_buildings_extend_search_before_choosing():
    # The first wrong choice in a sparse field had a lead over the eight
    # candidates that were rechecked. The true block was originally eleventh.
    crowded = np.zeros((120, 4))
    crowded[:, 0] = np.linspace(0.83, 0.67, len(crowded))
    assert loc.search_depth(crowded) == 24
    crowded[0, 0] = 0.97
    assert loc.search_depth(crowded) == 8
    for malformed in ([], [[0.9, 0, 0, 0]], [[0.92, 0, 0, 0], [0.6, 0, np.inf, 1]]):
        with pytest.raises(Uncertain):
            loc.search_depth(malformed)


def test_single_straight_road_is_unobservable_along_direction():
    h = np.full((234, 234, 3), 80, np.uint8)
    h[:, 100:151] = 140
    with pytest.raises(Uncertain, match="unobservable_axis"):
        loc.require_two_axes(h)
    h[46:78, :] = 140
    loc.require_two_axes(h)


def test_swapped_structural_match_rejects_even_with_clear_luma(monkeypatch):
    monkeypatch.setattr(loc, "require_two_axes", lambda x: None)
    ranks = np.array([[0.80, 90, 100, 100, 0.79], [0.72, 90, 222, 666, 0.70]])
    monkeypatch.setattr(loc, "ref", lambda *a, **k: ranks.copy())
    proposals = np.array([[0.79, 90, 100, 100], [0.70, 90, 222, 666]])
    for detail, why in (
        ([0.25, 0.25], "low_structural_support"),
        ([0.38, 0.95], "texture_contradiction"),
    ):
        monkeypatch.setattr(loc, "fine_texture", lambda *a, d=detail: np.array(d))
        with pytest.raises(Uncertain, match=why):
            loc.resolve_hud(None, None, proposals)
    with pytest.raises(Uncertain, match="crowded_coarse_matches"):
        loc.resolve_hud(None, None, np.tile(proposals[0], (35, 1)))


def test_dark_overlay_masks_icon_halo_without_using_a_location():
    h = np.full((234, 234, 3), (58, 42, 45), np.uint8)
    assert loc.dusk_signal(h) is None
    h[40:85, 37:203] = (106, 85, 87)
    h[97:199, 143:178] = (112, 95, 96)
    h[145:154, 54:67] = (192, 47, 197)
    h[156:162, 115:142] = (166, 156, 162)
    a, weight = loc.dusk_signal(h)
    assert weight[147, 53] == 0 and weight[157, 138] == 0
    assert weight[63, 86] and np.count_nonzero(weight) > 14500
    assert abs(float(a.mean())) < 0.001
    np.testing.assert_array_equal(loc.signal0(h)[1], weight)
    assert loc.dusk_signal(np.full_like(h, 84)) is None
    h[:] = (4, 5, 243)
    assert loc.dusk_signal(h) is None


def test_no_shortcuts_on_invalid_local_prior():
    sensor = object.__new__(loc.RadarAtlas)
    sensor.raster = np.zeros((512, 512), dtype=np.uint8)
    with pytest.raises(Uncertain):
        sensor.local_fix(np.zeros((1080, 1920, 3), np.uint8), (0, 0), 0)

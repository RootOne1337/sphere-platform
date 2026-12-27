"""Synthetic atlas and BGR layers only. No screenshots, clock or controls."""

import math
from dataclasses import replace

import cv2
import numpy as np
import pytest

from scripts.pilot import black_russia_sky_fit as sky
from scripts.pilot.black_russia_field import Pose, offset
from scripts.pilot.black_russia_localizer import ORIGIN, PXM
from scripts.pilot.black_russia_radar import Uncertain, wrap


def scene(angle=32.0, kind="blue", texture="tiles", edge=116):
    raster = np.full((int(2 * ORIGIN),) * 2, 49, np.uint8)
    rng = np.random.default_rng(413)
    if texture == "periodic":
        block = np.full((12, 8), 49, np.uint8)
        block[2:10, 1:6] = 95
        raster[1640:1940, 1640:1944] = np.tile(block, (25, 38))
    elif texture == "stripe":
        raster[:, 1770:1805] = 96
    elif texture == "tiles":
        for x, y in rng.integers(1700, 1860, (118, 2)):
            cv2.rectangle(raster, (x, y), (x + 11, y + 9), int(rng.integers(75, 102)), -1)
    u, v = ORIGIN + 0.17, ORIGIN - 0.29
    mat = cv2.getRotationMatrix2D((u, v), 90 - angle, 2.0)
    mat[:, 2] += [116 - u, 116 - v]
    value = cv2.warpAffine(raster, mat, (234, 234)).astype(np.int16)
    x = np.indices(value.shape)[1]
    sky = np.ones_like(value, bool) if kind == "blue" else x >= edge
    green = value + 42 * sky
    panel = np.stack((green + 12 + 8 * sky, green, green - 8 * sky), axis=2).astype(np.uint8)
    cv2.fillPoly(
        panel,
        [np.array([[116, 101], [105, 126], [116, 121], [127, 126]], np.int32)],
        (44, 193, 248),
    )
    here = np.array([(u - ORIGIN) / PXM, (ORIGIN - v) / PXM]) + offset(angle)
    return panel, raster, here


@pytest.fixture(scope="module")
def blue():
    return scene()


@pytest.mark.parametrize("kind", ["blue", "split"])
@pytest.mark.parametrize("yaw", [32.0, 89.8, -179.9, 0.0])
def test_local_consensus_across_the_angle_wrap(kind, yaw):
    h, m, xy = scene(yaw, kind)
    h.flags.writeable = False
    m.flags.writeable = False
    seed = xy + (0.36, -0.18)
    p = sky.sky_fit(h, m, seed, wrap(yaw + 0.37))
    assert isinstance(p, Pose) and not p.broad
    assert min(p.detail, p.luma) > 0.99
    assert math.dist(p.xy, xy) < 0.08 and abs(wrap(p.yaw - yaw)) < 0.08
    assert np.array_equal(seed, xy + (0.36, -0.18))


def test_split_estimates_background_from_the_image_before_fitting():
    h, _, _ = scene(kind="split")
    (full, mask), parts = sky._signals(h)
    assert len(parts) == 2 and not np.any(parts[0][1] * parts[1][1])
    assert np.isfinite(full).all() and np.count_nonzero(mask) > 20000
    assert all(w.sum() >= 9000 for _, w in parts)
    # The synthetic neutral layer is identical under the two backgrounds.
    expected = h[:, :, 1].astype(float)
    expected[:, 116:] -= 42
    expected = (expected - expected[mask > 0].mean()) * mask
    assert np.max(abs(full - expected)) < 0.001


def test_repeated_frame_never_changes_a_pure_measurement(blue):
    h, m, xy = blue
    first = sky.sky_fit(h, m, xy, 32)
    assert sky.sky_fit(h.copy(), m, tuple(xy), 32) == first


@pytest.mark.parametrize("kind", ["blue", "split"])
def test_periodic_neighbouring_patches_have_no_unique_pose(kind):
    h, m, xy = scene(90, kind, "periodic")
    with pytest.raises(Uncertain, match="alignment_ambiguous"):
        sky.sky_fit(h, m, xy, 90)


@pytest.mark.parametrize("texture", ["flat", "stripe"])
def test_flat_and_single_axis_rejected(texture):
    h, m, xy = scene(90, texture=texture)
    with pytest.raises(Uncertain):
        sky.sky_fit(h, m, xy, 90)


@pytest.mark.parametrize("shift", [(3, 0), (0, -4), (-5, 0), (-2, 3), (18, 6)])
def test_wrong_site(blue, shift):
    h, m, xy = blue
    with pytest.raises(Uncertain):
        sky.sky_fit(h, m, xy + shift, 32.0)


@pytest.mark.parametrize("angle", [-90, -15, -3, 3, 20, 90])
def test_wrong_heading(blue, angle):
    h, m, xy = blue
    with pytest.raises(Uncertain):
        sky.sky_fit(h, m, xy, 32 + angle)


def test_wrong_arrow_cannot_be_substituted(blue):
    h, m, xy = blue
    z = h.copy()
    z[97:135, 100:135] = (92, 74, 66)
    with pytest.raises(Uncertain, match="arrow"):
        sky.sky_fit(z, m, xy, 32)


def test_unsupported_boundary_never_uses_one_region():
    h, m, xy = scene(kind="split")
    h[:, 110:122] = 0
    with pytest.raises(Uncertain, match="sky_boundary"):
        sky.sky_fit(h, m, xy, 32)


def test_nearly_equal_areas_cannot_drop_the_second_region():
    h, m, xy = scene(kind="split", edge=85)
    with pytest.raises(Uncertain, match="sky_support"):
        sky.sky_fit(h, m, xy, 32)


def test_prefer_refusal_over_combining_misaligned_halves():
    h, m, xy = scene(kind="split")
    h[:, :105] = np.roll(h[:, :105], 6, axis=0)
    with pytest.raises(Uncertain):
        sky.sky_fit(h, m, xy, 32)


def test_even_a_strong_sky_must_agree_with_the_raw_gradients(blue):
    panel, m, xy = blue
    h = panel.copy()
    g = np.random.default_rng(16).integers(46, 125, (234, 96), dtype=np.uint8)
    h[:, :96] = np.stack([g + 12, g, g - 4], axis=2)
    data, _ = sky._signals(h)
    fit = sky.field._fit(h, m, xy, 32, False, lambda _: data)
    assert min(fit.detail, fit.luma) > 0.99
    with pytest.raises(Uncertain, match="sky_disagreement"):
        sky.sky_fit(h, m, xy, 32)


@pytest.mark.parametrize("what", ["bands", "unique"])
def test_last_region_can_veto_the_entire_fit(monkeypatch, what):
    h, m, xy = scene(kind="split")
    attr = "_verify_bands" if what == "bands" else "_require_unique"
    original = getattr(sky, attr)
    calls = []

    def verify(*a, **kw):
        calls.append(1)
        if len(calls) == 3:
            raise Uncertain("third_check")
        return original(*a, **kw)

    monkeypatch.setattr(sky, attr, verify)
    with pytest.raises(Uncertain, match="third_check"):
        sky.sky_fit(h, m, xy, 32)


@pytest.mark.parametrize(
    "change",
    [
        dict(luma=0.88),
        dict(detail=0.86),
        dict(broad=True),
        dict(yaw=34),
        dict(xy=(5, 4)),
        dict(arrow=math.nan),
    ],
)
def test_low_quality_or_unstable_fit_is_terminal(blue, monkeypatch, change):
    h, m, xy = blue
    original = sky.field._fit
    monkeypatch.setattr(sky.field, "_fit", lambda *a: replace(original(*a), **change))
    with pytest.raises(Uncertain, match="sky_quality"):
        sky.sky_fit(h, m, xy, 32)


@pytest.mark.parametrize(
    "xy,yaw",
    [
        ((0,), 32),
        ((0, 0, 0), 32),
        (np.asarray(0), 32),
        (np.zeros((2, 1)), 32),
        ((True, 0), 32),
        ((0, 0), math.nan),
        ((math.inf, 0), 32),
        ((0, 0), False),
        ((0, 0), 181),
        ((3550, 0), 0),
        ((0, "x"), 32),
    ],
)
def test_invalid_local_seed(blue, xy, yaw):
    h, m, _ = blue
    with pytest.raises(Uncertain, match="sky_seed"):
        sky.sky_fit(h, m, xy, yaw)


@pytest.mark.parametrize(
    "bad", [None, np.zeros((2, 2)), np.zeros((234, 234, 3)), np.zeros((234, 234), np.uint8)]
)
def test_wrong_crop_or_raster(blue, bad):
    h, m, xy = blue
    with pytest.raises(Uncertain, match="radar_shape"):
        sky.sky_fit(bad, m, xy, 32)
    with pytest.raises(Uncertain, match="sky_seed"):
        sky.sky_fit(h, bad, xy, 32)

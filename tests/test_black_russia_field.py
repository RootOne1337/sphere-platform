"""Numerical field registration on generated fixtures, independent of client files."""

import math

import cv2
import numpy as np
import pytest

from scripts.pilot.black_russia_field import ORIGIN, PXM, Uncertain, offset, refine_field, register


@pytest.mark.parametrize(
    "offset_m,delta_yaw,score,broad,ok",
    [
        (0.23, 0.2, 0.79, False, True),
        (0.56, 0.2, 0.79, False, False),
        (0.22, 1.0, 0.79, False, False),
        (0.22, 0.1, 0.71, False, False),
        (0.22, 0.1, 0.80, True, False),
    ],
)
def test_dark_sky_acquisition_requires_two_consistent_local_fits(
    monkeypatch, offset_m, delta_yaw, score, broad, ok
):
    from scripts.pilot import black_russia_field as field

    seen = []

    def fit(roi, raster, xy, yaw, acquire, signal):
        assert acquire
        seen.append(signal)
        if signal is field.signal0:
            raise Uncertain("weak_registration")
        if signal is field.winter_signal:
            return field.Pose((0.1, 0), 179.9, 0.8, 0.82, 8.0)
        return field.Pose((0.1 + offset_m, 0), -180.1 + delta_yaw, score, 0.76, 8.0, broad)

    monkeypatch.setattr(field, "_fit", fit)
    if ok:
        assert field.register(None, None, (0.0, 0.0), 179.0, acquire=True).xy == (0.1, 0)
    else:
        with pytest.raises(Uncertain, match="weak_registration"):
            field.register(None, None, (0.0, 0.0), 179.0, acquire=True)
    assert seen == [field.signal0, field.winter_signal, field.night_signal]


def make_field(yaw=39.0, seed=75):
    rng = np.random.default_rng(seed)
    atlas = np.full((2048, 2048), 61, np.uint8)
    for x, y in rng.integers(819, 981, size=(90, 2)):
        cv2.rectangle(atlas, (x, y), (x + 18, y + 8), int(rng.integers(90, 135)), -1)
    u, v = 903.3, 896.8
    mat = cv2.getRotationMatrix2D((u, v), 90 - yaw, 2)
    mat[:, 2] += [116 - u, 116 - v]
    g = cv2.warpAffine(atlas, mat, (234, 234))
    # Add low-frequency illumination behind the local radar.
    g = (g + np.linspace(0, 20, 234)).astype(np.uint8)
    h = np.stack([g + 13, g, g + 1], axis=2)
    cv2.fillPoly(
        h, [np.array([[116, 101], [105, 126], [116, 121], [127, 126]], np.int32)], (44, 193, 248)
    )
    here = np.asarray(((u - ORIGIN) / PXM, (ORIGIN - v) / PXM)) + offset(yaw)
    return atlas, h, here


@pytest.mark.parametrize("angle", [-125.0, -12.0, 46.0, 90.0, 179.8])
def test_local_match_estimates_translation_and_yaw(angle):
    atlas, h, xy = make_field(angle)
    for acquire in (True, False):
        pose = register(h, atlas, xy + [0.67, -0.71], angle + 0.55, acquire=acquire)
        assert math.dist(pose.xy, xy) < 0.24
        assert abs((pose.yaw - angle + 180) % 360 - 180) < 0.2
        assert pose.detail > 0.85


def test_bad_proposal_or_missing_minimap_is_not_feedback():
    atlas, h, xy = make_field()
    with pytest.raises(Uncertain):
        register(np.zeros_like(h), atlas, xy, 39)
    with pytest.raises(Uncertain):
        register(h, atlas, [0, np.nan], 39)
    with pytest.raises(Uncertain):
        register(h, atlas, [2000, 0], 39)
    with pytest.raises(Uncertain):
        refine_field(h, atlas, [0, 0, 0, 0, np.nan])
    with pytest.raises(Uncertain):
        register(h, make_field(seed=1)[0], xy, 39)


@pytest.mark.parametrize("acquire", [False, True])
def test_local_tracking_on_warm_translucent_radar(acquire):
    atlas, h, xy = make_field()
    # Point colours, the yellow arrow and icons are left alone.
    neutral = h[:, :, 1] < 165
    h[:, :, 0][neutral] = h[:, :, 1][neutral] - 19
    g = register(h, atlas, xy + [0.25, -0.53], 39.75, acquire=acquire)
    assert math.dist(g.xy, xy) < 0.24 and g.detail > 0.75
    with pytest.raises(Uncertain):
        register(h, make_field(seed=2026)[0], xy, 39, acquire=acquire)


def test_dark_local_mask_removes_grey_blips_and_rejects_flat_or_bright_background():
    from scripts.pilot.black_russia_field import night_signal

    h = np.full((234, 234, 3), [52, 37, 35], np.uint8)
    with pytest.raises(Uncertain):
        night_signal(h)
    h[40:190, 56:81] = [95, 73, 72]
    h[69:88, 62:73] = [154, 146, 145]
    h[94:102, 43:91] = [177, 76, 165]
    sig, mask = night_signal(h)
    assert mask[110, 65] and not mask[76, 64] and not mask[98, 72]
    assert sig[76, 64] == 0 and sig[110, 65] > 0
    with pytest.raises(Uncertain):
        night_signal(h.astype("f"))
    h[h[:, :, 1] < 60] = [115, 98, 93]
    with pytest.raises(Uncertain):
        night_signal(h)


@pytest.mark.parametrize("acquire", [False, True])
def test_local_match_recovers_fine_foreground_texture_without_moving_the_map(acquire):
    atlas, h, here = make_field(39, 67)
    # Simulate the branches behind the translucent map. Preserve the player arrow.
    source = np.random.default_rng(67).normal(0, 1, h.shape[:2])
    noise = cv2.GaussianBlur(source, (0, 0), 1.2)
    roi = np.clip(h.astype("f") + 24 * (noise / noise.std())[:, :, None], 0, 255).astype("B")
    roi[h[:, :, 1] >= 165] = h[h[:, :, 1] >= 165]
    pose = register(roi, atlas, here + [0.29, -0.25], 39.35, acquire=acquire)
    assert pose.broad and pose.luma > 0.65
    assert pose.wide_score >= 0.64 and pose.detail < 0.49
    assert math.dist(pose.xy, here) < 0.6
    assert abs(pose.yaw - 39) < 0.65
    assert not register(h, atlas, here, 39, acquire=acquire).broad
    with pytest.raises(Uncertain):
        register(roi, make_field(39, 19)[0], here, 39, acquire=acquire)


@pytest.mark.parametrize("bad", ["flat", "shift", "turn", "wrong_band", "nonfinite", "unstable"])
def test_wide_bands_cannot_replace_the_original_measurement(monkeypatch, bad):
    from scripts.pilot import black_russia_field as field

    seed = np.array([0.89, 39.0, 510.0, 842.0, 0.0])
    wide = seed.copy()
    if bad == "shift":
        wide[2] += 1.2 * field.PXM
    if bad == "turn":
        wide[1] += 1.3
    if bad == "nonfinite":
        wide[3] = np.nan
    monkeypatch.setattr(
        field,
        "refine_field",
        lambda *a, **k: (wide, 0.61 if bad == "flat" else 0.8, 0.86 if bad == "unstable" else 0.78),
    )
    signal = field.winter_signal if bad == "wrong_band" else field.signal0
    with pytest.raises(Uncertain, match="weak_registration"):
        field._broad_agreement(None, None, seed, seed, signal, 0.75, 0.41)

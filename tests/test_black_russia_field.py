"""Numerical field registration on generated fixtures, independent of client files."""

import math

import cv2
import numpy as np
import pytest

from scripts.pilot.black_russia_field import ORIGIN, PXM, Uncertain, offset, refine_field, register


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

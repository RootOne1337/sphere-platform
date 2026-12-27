"""Synthetic translucent panels only. No account, device or game assets."""

import math
from dataclasses import replace

import cv2
import numpy as np
import pytest

from scripts.pilot import black_russia_facade as fa
from scripts.pilot.black_russia_field import offset
from scripts.pilot.black_russia_localizer import ORIGIN, PXM
from scripts.pilot.black_russia_radar import Uncertain, wrap


def windows(yaw=17.0, periodic=False, tint=17):
    a = np.full((int(ORIGIN * 2),) * 2, 45, dtype=np.uint8)
    rng = np.random.default_rng(6927)
    if periodic:
        pattern = np.full((12, 8), 39, dtype=np.uint8)
        pattern[2:10, 2:6] = 120
        a[1640:1940, 1640:1944] = np.tile(pattern, (25, 38))
    else:
        for x, y in rng.integers(1700, 1860, (85, 2)):
            cv2.rectangle(a, (x, y), (x + 18, y + 11), int(rng.integers(70, 127)), -1)
    u = ORIGIN + 0.34
    v = ORIGIN - 0.15
    matrix = cv2.getRotationMatrix2D((u, v), 90 - yaw, 2)
    matrix[:, 2] += [116 - u, 116 - v]
    value = cv2.warpAffine(a, matrix, (234, 234)).astype("f")
    _, j = np.indices(value.shape)
    blue = np.where(j % 83 < 46, 8, tint)
    green = 0.58 * value + 2.7 * blue
    h = np.stack([green + blue, green, green], axis=2).astype("B")
    cv2.fillPoly(
        h, [np.array([[116, 101], [105, 126], [116, 121], [127, 126]], np.int32)], (44, 193, 248)
    )
    for x, y in [(51, 113), (64, 78), (42, 156)]:
        cv2.rectangle(h, (x - 8, y - 7), (x + 8, y + 7), (169, 164, 170), -1)
    xy = np.array([(u - ORIGIN) / PXM, (ORIGIN - v) / PXM]) + offset(yaw)
    return h, a, xy


@pytest.fixture(scope="module")
def view():
    return windows()


@pytest.mark.parametrize("heading", [17.0, -3.0, 89.0, -178.9])
def test_edge_alignment_in_front_of_windows(heading):
    r, a, xy = windows(heading)
    q = fa.facade_fit(r, a, xy + (0.18, -0.21), heading + 0.33)
    assert math.dist(q.xy, xy) < 0.21 and abs(wrap(q.yaw - heading)) < 0.21
    assert q.raw_gradient >= 0.67 and q.luma >= 0.87 and q.detail >= 0.8


@pytest.mark.parametrize(
    "bad", [None, np.zeros((8, 8, 3)), np.zeros((234, 234, 3), dtype=np.uint8)]
)
def test_bad_panel(bad):
    with pytest.raises(Uncertain):
        fa.facade_signal(bad)


@pytest.mark.parametrize("shift", [(0, 5), (21, 3), (13, -1), (-9, 6)])
def test_reject_distant_seed(view, shift):
    r, a, xy = view
    with pytest.raises(Uncertain):
        fa.facade_fit(r, a, xy + shift, 17.0)


def test_periodic():
    r, a, xy = windows(90.0, periodic=True)
    with pytest.raises(Uncertain):
        fa.facade_fit(r, a, xy, 90.0)


def test_stationary_warmup_and_motion(view):
    r, a, xy = view
    p = fa.facade_fit(r, a, xy, 17.0)
    q = fa.recover_facade(r, a, p, dt=0.28, speed=0, rate=0)
    assert math.dist(q.xy, p.xy) < 0.16
    prev = replace(p, xy=tuple(xy - [0.38, 0.13]))
    result = fa.recover_facade(r, a, prev, dt=0.12, speed=12.0, rate=0.0)
    assert math.dist(result.xy, p.xy) < 0.16


@pytest.mark.parametrize(
    "kwargs",
    [
        dict(dt=0.342),
        dict(dt=0.27, speed=3),
        dict(dt=-1),
        dict(speed=None),
        dict(rate=30),
        dict(rate=math.nan),
        dict(speed=40),
        dict(speed=True),
    ],
)
def test_no_stale_or_fast_extrapolation(view, kwargs):
    r, a, xy = view
    p = fa.facade_fit(r, a, xy, 17.0)
    with pytest.raises(Uncertain, match="history"):
        fa.recover_facade(r, a, p, **(dict(dt=0.08, speed=0, rate=0) | kwargs))


@pytest.mark.parametrize("heading", [17.0, -3.0, 89.0, -178.9])
def test_raw_alignment_vetoes_strong_blue_even_after_clean_projection(heading):
    r, a, xy = windows(heading, tint=24)
    p = fa.field._fit(r, a, xy, heading, False, fa.facade_signal)
    assert p.luma > 0.98 and p.detail > 0.96
    with pytest.raises(Uncertain, match="facade_disagreement"):
        fa.facade_fit(r, a, xy, heading)

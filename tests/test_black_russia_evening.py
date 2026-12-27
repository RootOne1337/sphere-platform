"""Synthetic translucent maps only. No screenshot fixtures or device access."""

import math
from dataclasses import replace

import cv2
import numpy as np
import pytest

from scripts.pilot import black_russia_evening as ev
from scripts.pilot.black_russia_field import offset
from scripts.pilot.black_russia_localizer import ORIGIN, PXM
from scripts.pilot.black_russia_radar import Uncertain, wrap


def example(angle=69.0, *, repeat=False, travel=0.0, across=0.0):
    rng = np.random.default_rng(128)
    atlas = np.full((int(ORIGIN * 2),) * 2, 66, np.uint8)
    if repeat:
        wall = np.full((12, 8), 66, np.uint8)
        wall[2:9, 2:6] = 112
        atlas[1640:1940, 1640:1944] = np.tile(wall, (25, 38))
    else:
        for x, y in rng.integers(1700, 1860, (69, 2)):
            cv2.rectangle(atlas, (x, y), (x + 18, y + 11), int(rng.integers(88, 124)), -1)
    direction = math.radians(angle)
    u = 1792.4 + PXM * (travel * math.cos(direction) - across * math.sin(direction))
    v = 1791.8 - PXM * (travel * math.sin(direction) + across * math.cos(direction))
    mat = cv2.getRotationMatrix2D((u, v), 90 - angle, 2)
    mat[:, 2] += [116 - u, 116 - v]
    g = cv2.warpAffine(atlas, mat, (234, 234)).astype("f")
    sky = np.indices(g.shape)[0] < 87
    g += np.where(sky, 5, 4)
    h = np.stack([g + np.where(sky, 11, 17), g, g + np.where(sky, 17, 11)], axis=2).astype("B")
    cv2.fillPoly(
        h, [np.array([[116, 101], [105, 126], [116, 121], [127, 126]], np.int32)], (44, 193, 248)
    )
    for x, y in [(51, 113), (64, 78), (42, 156)]:
        cv2.rectangle(h, (x - 8, y - 7), (x + 8, y + 7), (169, 164, 170), -1)
    return h, atlas, np.array([(u - ORIGIN) / PXM, (ORIGIN - v) / PXM]) + offset(angle)


@pytest.fixture(scope="module")
def mask_scene():
    return example()


@pytest.mark.parametrize("heading", [69.0, -179.9, 37.0, -88.2])
@pytest.mark.parametrize("static", [False, True])
def test_subpixel_lock_with_neutral_markers_and_tinted_sky(heading, static):
    h, a, here = example(heading)
    seed = here + (np.array([3.0, -4.0]) if static else np.array([0.25, -0.1]))
    p = ev.confirm_evening(h, a, seed, wrap(heading - 0.31), acquire=static)
    assert math.dist(here, p.xy) < 0.16 and abs(wrap(p.yaw - heading)) < 0.22
    assert min(p.detail, p.luma) > 0.96 and not p.broad


def test_native_mask_excludes_markers_and_keeps_streets(mask_scene):
    h, _, _ = mask_scene
    z, m = ev.evening_signal(h)
    assert m.dtype == z.dtype == np.float32
    assert not m[104:122, 41:62].any()
    assert m[:86].sum() > 7000 and m[90:].sum() > 13000


@pytest.mark.parametrize(
    "v",
    [
        None,
        np.zeros((234, 234), np.uint8),
        np.zeros((234, 234, 3), float),
        np.zeros((234, 234, 3), np.uint8),
        np.full((234, 234, 3), 180, np.uint8),
    ],
)
def test_wrong_or_unsupported_signal(v):
    with pytest.raises(Uncertain):
        ev.evening_signal(v)


@pytest.mark.parametrize("shift", [(4, 0), (0, 6), (0, -5), (-8, 8), (10, -10)])
def test_motion_fit_must_not_relocate_a_displaced_seed(mask_scene, shift):
    h, a, here = mask_scene
    with pytest.raises(Uncertain):
        ev.confirm_evening(h, a, here + shift, 69.0)


def test_periodic_texture_has_no_unique_peak():
    h, a, here = example(repeat=True)
    with pytest.raises(Uncertain):
        ev.confirm_evening(h, a, here, 69.0)


@pytest.mark.parametrize(
    "changes",
    [
        dict(broad=True),
        dict(detail=0.57),
        dict(luma=0.60),
        dict(xy=(5, 4)),
        dict(yaw=71),
        dict(arrow=82),
    ],
)
def test_disagreement_with_unfiltered_pose_is_a_veto(mask_scene, monkeypatch, changes):
    h, a, here = mask_scene
    base = ev.field._fit

    def changed(*args):
        p = base(*args)
        return replace(p, **changes) if args[-1] is ev.field.winter_signal else p

    monkeypatch.setattr(ev.field, "_fit", changed)
    with pytest.raises(Uncertain, match="evening_disagreement"):
        ev.confirm_evening(h, a, here, 69.0)


@pytest.mark.parametrize(
    "yaw,seed,static",
    [
        (math.inf, (0, 0), True),
        (69.0, (0,), False),
        (2000.0, (0, 0), False),
        (0.0, (math.nan, 0), True),
        (0.0, (0, 0), 1),
    ],
)
def test_wrong_seeds(mask_scene, yaw, seed, static):
    h, a, _ = mask_scene
    with pytest.raises(Uncertain, match="invalid_seed"):
        ev.confirm_evening(h, a, seed, yaw, acquire=static)


@pytest.fixture(scope="module")
def rolling(mask_scene):
    h, a, here = mask_scene
    current, _, _ = example(travel=1.0)
    prior = ev.field.Pose(tuple(here), 69.0, 0.68, 0.65, -21.0)
    previous = dict(
        ms=1110,
        v=30,
        source="fit",
        meter="ocr",
        road="watch",
        turn=5.0,
        off=0.24,
        x=here[0],
        y=here[1],
        dir=69.0,
        yaw=69.0,
    )
    return (h, current, a, prior), dict(ms=1230, previous=previous, speed=30, rate=0.0)


def test_matching_frame_pair_uses_new_measurement(rolling):
    args, opts = rolling
    q = ev.evening_pair(*args, **opts)
    assert math.dist(q.xy, args[-1].xy) == pytest.approx(1.0, abs=0.08)
    assert q.luma > 0.95


@pytest.mark.parametrize(
    "changes",
    [
        dict(v=0),
        dict(v=22),
        dict(meter="radar"),
        dict(ms=1000),
        dict(source="alignment"),
        dict(road="coast"),
        dict(glyphs="native"),
        dict(off=1.7),
        dict(turn=12.0),
        dict(dir=72.0),
        dict(x=-5.0),
    ],
)
def test_new_measurement_cannot_extend_untrusted_history(rolling, changes):
    args, opts = rolling
    opts = dict(opts, previous={**opts["previous"], **changes})
    with pytest.raises(Uncertain, match="evening_history"):
        ev.evening_pair(*args, **opts)


@pytest.mark.parametrize("travel,across", [(0, 0), (0.2, 0), (1, 0.75), (1.72, 0.1)])
def test_wrong_measured_motion_rejected(rolling, travel, across):
    (h, _, a, p), opts = rolling
    bad, _, _ = example(travel=travel, across=across)
    with pytest.raises(Uncertain):
        ev.evening_pair(h, bad, a, p, **opts)


def test_ready_to_resume_needs_two_real_input_tiles(rolling):
    (h, c, a, p), opts = rolling
    for old in (None, c):
        with pytest.raises(Uncertain, match="evening_history"):
            ev.evening_pair(old, c, a, p, **opts)
    assert ev.stopped_fit(h, a, p.xy, p.yaw).detail > 0.6


def test_untrusted_rest_pose_cannot_be_substituted(rolling, monkeypatch):
    (h, _, a, p), opts = rolling
    monkeypatch.setattr(ev.field, "register", lambda *a, **kw: replace(p, luma=0.57, xy=(3.0, 1.0)))
    with pytest.raises(Uncertain, match="evening_disagreement"):
        ev.stopped_fit(h, a, p.xy, p.yaw)

    def invalid(*a, **kw):
        raise Uncertain("ambiguous_hud_arrow")

    monkeypatch.setattr(ev.field, "register", invalid)
    with pytest.raises(Uncertain, match="ambiguous_hud_arrow"):
        ev.stopped_fit(h, a, p.xy, p.yaw)

    def weak(*a, **kw):
        raise Uncertain("weak_acquisition")

    monkeypatch.setattr(ev.field, "register", weak)
    assert ev.stopped_fit(h, a, p.xy, p.yaw).luma > 0.95


def test_search_padding_must_cover_the_local_radius_and_be_bounded():
    for value in (0, -1, 12, 41, True, None):
        with pytest.raises(Uncertain, match="alignment_window"):
            ev._require_unique(None, ev.field.Pose((0.0, 0.0), 0.0, 1.0, 1.0, 0.0), None, pad=value)

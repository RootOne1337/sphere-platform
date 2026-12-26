import math
from dataclasses import replace

import cv2
import numpy as np
import pytest

from scripts.pilot import black_russia_alignment as alignment
from scripts.pilot.black_russia_field import Pose, offset
from scripts.pilot.black_russia_localizer import ORIGIN, PXM
from scripts.pilot.black_russia_radar import Uncertain, wrap
from scripts.pilot.black_russia_vehicle import relocate


def scene(angle=90.0, seed=13, *, noise=True, stripe=False, dim=False, periodic=False):
    """Synthesize neutral cartography over a changing pink background."""
    rng = np.random.default_rng(seed)
    atlas = np.full((int(2 * ORIGIN), int(2 * ORIGIN)), 65, np.uint8)
    if periodic:
        block = np.full((300, 6), 65, np.uint8)
        for t in range(5, 290, 13):
            block[t : t + 9, :4] = 132
        atlas[1650:1950, 1650:1950] = np.tile(block, (1, 50))
    elif stripe:
        atlas[:, 1772:1808] = 132
    else:
        for x, y in rng.integers(1710, 1870, size=(95, 2)):
            cv2.rectangle(atlas, (x, y), (x + 18, y + 9), int(rng.integers(90, 142)), -1)
    u, v = 1791.4, 1792.2
    mat = cv2.getRotationMatrix2D((u, v), 90 - angle, 2)
    mat[:, 2] += [116 - u, 116 - v]
    patch = cv2.warpAffine(atlas, mat, (234, 234)).astype("f")
    # Only the noisy half meets the ordinary narrow colour mask.
    sky = np.random.default_rng(8)
    shade = cv2.GaussianBlur(sky.normal(size=patch.shape).astype("f"), (0, 0), 1.2)
    cloudy = np.arange(234)[None, :] < (88 if dim else 94)
    tint = (
        np.where(
            cloudy,
            np.clip(np.rint(18 * shade / shade.std()), -11, 7),
            sky.integers(-1, 2, size=patch.shape),
        )
        if noise
        else 0
    )
    if dim:
        patch = np.where(cloudy, patch * 0.5 + 41, patch)
    green = patch + 10 + (4 - 2 / 3) * tint
    blue = green + np.where(cloudy, 19, 9) + tint
    red = green + np.where(cloudy, 4, 14) + tint
    hud = np.rint(np.stack([blue, green, red], axis=2)).astype("B")
    cv2.fillPoly(
        hud, [np.array([[116, 101], [105, 126], [116, 121], [127, 126]], np.int32)], (44, 193, 248)
    )
    here = np.array([(u - ORIGIN) / PXM, (ORIGIN - v) / PXM]) + offset(angle)
    axis = np.array([math.cos(math.radians(angle)), math.sin(math.radians(angle))])
    prior = Pose(tuple(here - axis), angle, 0.79, 0.75, wrap(angle - 90))
    previous = dict(
        source="fit",
        meter="ocr",
        road="watch",
        v=30,
        ms=1000,
        x=round(prior.xy[0], 3),
        y=round(prior.xy[1], 3),
        yaw=round(angle, 2),
        dir=wrap(angle),
        turn=0.0,
        off=0.2,
    )
    kwargs = dict(reason="weak_registration", ms=1120, previous=previous, speed=30, rate=0.0)
    return hud, atlas, prior, kwargs, here


@pytest.fixture(scope="module")
def sample():
    return scene()


def test_repeated_buildings_can_pass_both_axes_but_not_the_peak_check():
    h, a, p, kw, _ = scene(periodic=True)
    with pytest.raises(Uncertain, match="alignment_ambiguous"):
        alignment.recover_alignment(h, a, p, **kw)


@pytest.mark.parametrize(
    "angle,dim,reason",
    [
        (90, False, "weak_registration"),
        (-179.9, False, "weak_registration"),
        (37.5, True, "low_align"),
    ],
)
def test_local_recovery_only_corroborates_unfiltered_pose(angle, dim, reason):
    hud, atlas, prior, kwargs, here = scene(angle, dim=dim)
    with pytest.raises(Uncertain, match=reason):
        relocate(hud, atlas, prior, 0.12, 30, 0)
    pose = alignment.recover_alignment(hud, atlas, prior, **{**kwargs, "reason": reason})
    assert math.dist(pose.xy, here) < 0.2
    assert abs(wrap(pose.yaw - angle)) < 0.20
    # The much stronger filtered scores must not be reported as raw measurements.
    assert 0.72 <= pose.luma < 0.84 and 0.55 <= pose.detail < 0.78 and not pose.broad


@pytest.mark.parametrize(
    "changes",
    [
        dict(reason="unstable_fit"),
        dict(reason="jump"),
        dict(reason="stale_measurement"),
        dict(speed=None),
        dict(speed=float("nan")),
        dict(speed=273),
        dict(speed=36),
        dict(rate=float("inf")),
        dict(rate=13),
        dict(ms=950),
        dict(ms=1000),
        dict(ms=1251),
        dict(previous=None),
    ],
)
def test_only_fresh_motion_with_a_live_gauge(sample, changes):
    h, a, p, kw, _ = sample
    with pytest.raises(Uncertain):
        alignment.recover_alignment(h, a, p, **{**kw, **changes})


def test_invalid_clock_rejected_even_with_plausible_difference(sample):
    h, a, p, kw, _ = sample
    with pytest.raises(Uncertain, match="alignment_history"):
        alignment.recover_alignment(
            h, a, p, **{**kw, "ms": -100, "previous": dict(kw["previous"], ms=-220)}
        )


@pytest.mark.parametrize(
    "changes",
    [
        dict(source="gps"),
        dict(source="alignment"),
        dict(road="brake"),
        dict(road="coast"),
        dict(meter="radar"),
        dict(meter="contrast"),
        dict(glyphs="native"),
        dict(broad=True),
        dict(x=200),
        dict(dir=40),
        dict(yaw=-90),
        dict(turn=-11),
        dict(off=2),
        dict(v=None),
    ],
)
def test_history_must_be_the_last_confirmed_straight_fit(sample, changes):
    h, a, p, kw, _ = sample
    kw = {**kw, "previous": {**kw["previous"], **changes}}
    with pytest.raises(Uncertain, match="alignment_history"):
        alignment.recover_alignment(h, a, p, **kw)


@pytest.mark.parametrize(
    "changes", [dict(luma=0.6), dict(detail=0.57), dict(broad=True), dict(yaw=float("nan"))]
)
def test_weak_prior_is_not_extended(sample, changes):
    h, a, p, kw, _ = sample
    with pytest.raises(Uncertain, match="alignment_history"):
        alignment.recover_alignment(h, a, replace(p, **changes), **kw)


@pytest.mark.parametrize(
    "dx,dy,rotation", [(0, 4, 0), (-4, 0, 0), (0, 0, 9), (0, -42, 0), (0, 1.3, 0)]
)
def test_wrong_prior_and_consistently_shifted_history_are_rejected(sample, dx, dy, rotation):
    h, a, p, kw, _ = sample
    xy = tuple(np.add(p.xy, [dx, dy]))
    wrong = replace(p, xy=xy, yaw=p.yaw + rotation, arrow=p.arrow + rotation)
    row = dict(kw["previous"], x=xy[0], y=xy[1], yaw=wrong.yaw, dir=wrong.arrow + 90)
    with pytest.raises(Uncertain):
        alignment.recover_alignment(h, a, wrong, **{**kw, "previous": row})


@pytest.mark.parametrize("case", ["stripe", "no_tint", "arrow", "shape", "wrong_map", "coverage"])
def test_missing_visual_evidence_fails_closed(case):
    h, a, p, kw, _ = scene(noise=case != "no_tint", stripe=case == "stripe")
    if case == "arrow":
        h[94:140, 94:140] = 0
    if case == "shape":
        h = h[:-1]
    if case == "wrong_map":
        a = scene(seed=81)[1]
    if case == "coverage":
        h[:, 124:] = 0
    with pytest.raises(Uncertain):
        alignment.recover_alignment(h, a, p, **kw)


@pytest.mark.parametrize(
    "which,changes",
    [
        (1, dict(luma=0.71)),
        (1, dict(detail=0.54)),
        (2, dict(luma=0.83)),
        (2, dict(detail=0.77)),
        (2, dict(broad=True)),
        (2, dict(yaw=91.0)),
        (2, dict(xy=(8.0, 12.0))),
    ],
)
def test_disagreement_and_weak_support_do_not_replace_raw_measurement(
    sample, monkeypatch, which, changes
):
    h, a, p, kw, _ = sample
    fit = alignment.field._fit
    calls = 0

    def changed(*args):
        nonlocal calls
        calls += 1
        z = fit(*args)
        return replace(z, **changes) if calls == which else z

    monkeypatch.setattr(alignment.field, "_fit", changed)
    with pytest.raises(Uncertain, match="alignment_pair"):
        alignment.recover_alignment(h, a, p, **kw)


@pytest.mark.parametrize("change", ["shift", "turn", "weak", "nonfinite", "worse"])
def test_scale_disagreement_is_a_refusal(sample, monkeypatch, change):
    h, a, p, kw, _ = sample
    refine = alignment.field.refine_field

    def changed(*args, **kwargs):
        row, score, start = refine(*args, **kwargs)
        if kwargs.get("broad"):
            if change == "shift":
                row[2] += 1
            if change == "turn":
                row[1] += 1.5
            if change == "weak":
                score = 0.79
            if change == "nonfinite":
                row[3] = np.nan
            if change == "worse":
                score, start = 0.85, 0.93
        return row, score, start

    monkeypatch.setattr(alignment.field, "refine_field", changed)
    with pytest.raises(Uncertain, match="alignment_bands"):
        alignment.recover_alignment(h, a, p, **kw)

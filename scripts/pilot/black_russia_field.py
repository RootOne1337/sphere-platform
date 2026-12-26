"""Fine local radar registration between observations of an inspected route.

Subpixel alignment is a local operation. It cannot disambiguate distant sites.
Use a trusted initial observation, never the requested destination, as a prior.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

from .black_russia_localizer import CLEAN, ORIGIN, PXM, ref, require_two_axes, signal0
from .black_russia_radar import Uncertain, mini_angle, wrap


@dataclass(frozen=True)
class Pose:
    xy: tuple[float, float]
    yaw: float
    luma: float
    detail: float
    arrow: float
    broad: bool = False
    wide_score: float | None = None


def offset(yaw):
    """Provisional build 1641 correction in metres, native size and default HUD only.

    The atlas has a half-texel shift. The centre of rotation is also fractional.
    Estimated on six stopped positions, including repeated views of some poses.
    """
    t = math.radians(yaw)
    c, s = math.cos(t), math.sin(t)
    return 1.061 + 0.363 * c - 0.354 * s, -1.087 + 0.363 * s + 0.354 * c


def winter_signal(h):
    """Recover neutral cartography tinted by the sky behind the translucent HUD."""
    if h.shape != (234, 234, 3) or h.dtype != np.uint8:
        raise Uncertain("radar_shape")
    b, g, r = cv2.split(h.astype("f"))
    mask = (b - g > -28) & (b - g < 40) & (abs(r - g) < 16) & CLEAN & (g < 184) & (g > 36)
    a = (b + r + g) / 3
    if mask.sum() < 14500 or a[mask].std() < 12:
        raise Uncertain("little_detail")
    return np.float32((a - np.mean(a[mask])) * mask), np.float32(mask)


def refine_field(h, raster, row, iterations=5, center=116.0, *, signal=signal0, broad=False):
    """Register a high-pass pair with robust translation, yaw and gain updates.

    The two Gaussian levels use the same validity mask. Bright icons and the
    background behind translucent cartography must not act as local landmarks.
    """
    if not np.isfinite(row).all() or not (1 <= iterations <= 8):
        raise Uncertain("invalid_seed")
    sc, theta, u, v, pre = row
    a, mask = signal(h)
    low, high = (2.7, 9.0) if broad else (1.05, 5.0)
    normals = [cv2.GaussianBlur(mask, (0, 0), s) for s in (low, high)]
    keep = (normals[0] > 0.82) & (normals[1] > 0.6) & (mask > 0)
    if keep.sum() < 4150:
        raise Uncertain("little_detail")
    yy, xx = np.nonzero(keep)
    xx = (xx.astype("f") - center) / 82
    yy = (yy.astype("f") - center) / 82

    def lap(img):
        a = cv2.GaussianBlur(img, (0, 0), low) / (normals[0] + 1e-4)
        b = cv2.GaussianBlur(img, (0, 0), high) / (normals[1] + 1e-4)
        return a - b

    y = np.clip(lap(a)[keep], -20, 20)
    for i in range(iterations + 1):
        mat = cv2.getRotationMatrix2D((float(u), float(v)), 90 - theta, 2)
        mat[:, 2] += [center - u, center - v]
        raw = cv2.warpAffine(raster, mat, (234, 234))
        band = lap((np.float32(raw) - 70) * mask)
        pred = np.clip(band[keep], -20, 20)
        d = (pred @ y) / (np.linalg.norm(pred) * np.linalg.norm(y) + 1e-5)
        if i == 0:
            initial = d
        if i == iterations:
            break
        gx = cv2.Sobel(band, cv2.CV_32F, 1, 0, scale=0.125)[keep]
        gy = cv2.Sobel(band, cv2.CV_32F, 0, 1, scale=0.125)[keep]
        rot = gx * yy - gy * xx
        gain = (pred @ y) / max(1.0, pred @ pred)
        res = y / max(0.35, gain) - pred
        # Third column is the small rotation about the HUD centre, scaled
        # to approximately one pixel of motion near the rim.
        design = np.stack([gx, gy, rot, pred])
        w = 1 / (1 + (res / (6.0 if i < 2 else 3.0)) ** 2)
        weighted = design * w
        M = weighted @ design.T
        if np.linalg.eigvalsh(M[:3, :3])[0] < 20:
            raise Uncertain("singular")
        dx, dy, dtheta, _ = np.linalg.solve(M + np.eye(4) * 10, weighted @ res)
        du, dv = mat[:, :2].T @ [dx, dy] / 4.0
        u += np.clip(du, -0.78, 0.78)
        v += np.clip(dv, -0.78, 0.78)
        theta += np.clip(np.rad2deg(dtheta / 82), -0.80, 0.80)
        if i > 0 and max(abs(du), abs(dv), abs(dtheta)) < 0.035:
            break
    return np.array([sc, theta, u, v, pre]), float(d), float(initial)


def night_signal(h):
    """Additional low-light mask for local motion only, never for a cold lock."""
    if h.shape != (234, 234, 3) or h.dtype != np.uint8:
        raise Uncertain("radar_shape")
    b, g, r = cv2.split(h.astype(np.float32))
    grey = (b + r + g) / 3
    # The square player icons are grey. At dusk these can be brighter
    # than all nearby streets and look like real buildings.
    invalid = (g < 20) | (g > 115) | (abs(r - g) > 15) | (b - g < 4) | (b - g > 36)
    keep = CLEAN & (cv2.dilate(np.uint8(invalid), np.ones((5, 5), np.uint8)) == 0)
    if keep.sum() < 12500 or (keep & (g < 61)).sum() < 7900 or grey[keep].std() < 6.5:
        raise Uncertain("little_detail")
    return np.float32((grey - np.mean(grey[keep])) * keep), np.float32(keep)


def register(roi, raster, xy, yaw, *, acquire=False):
    """Use a broader colour mask only for a local fit that lacks enough pixels."""
    try:
        return _fit(roi, raster, xy, yaw, acquire, signal0)
    except Uncertain as exc:
        if str(exc) == "weak_registration":
            # The white sky can selectively desaturate patches of the radar.
            # Accept a recovery only if *both* masks have independent support
            # over the local prior and agree tightly on translation and angle.
            try:
                pair = [
                    _fit(roi, raster, xy, yaw, acquire, signal)
                    for signal in (winter_signal, night_signal)
                ]
            except Uncertain:
                pair = []
            if (
                pair
                and all(
                    not q.broad
                    and q.luma >= 0.72
                    and q.detail >= 0.71
                    and math.dist(q.xy, xy) < 1.65
                    and abs(wrap(q.yaw - yaw)) < 4.0
                    for q in pair
                )
                and math.dist(pair[0].xy, pair[1].xy) <= 0.51
                and abs(wrap(pair[0].yaw - pair[1].yaw)) < 0.8
            ):
                return pair[0]
            if acquire:
                raise
            # Preserve the existing single low-light fallback in motion.
        if str(exc) not in ("too_little_map", "little_detail") and (
            acquire or str(exc) != "weak_registration"
        ):
            raise
        try:
            if str(exc) == "weak_registration":
                raise exc
            p = _fit(roi, raster, xy, yaw, acquire, winter_signal)
            if p.luma < 0.61 or p.detail < 0.62:
                raise exc
        except Uncertain:
            if acquire:
                raise exc from None
            try:
                p = _fit(roi, raster, xy, yaw, False, night_signal)
            except Uncertain:
                raise exc from None
            if p.luma < 0.68 or p.detail < 0.65:
                raise exc from None
            return p
        return p


def _broad_agreement(roi, raster, seed, adjusted, signal, score, detail):
    """Check a noisy local fit against wider bands without relaxing the map score.

    Fine features behind the translucent minimap (e.g. branches) can dominate
    the normal band. A broad band is only corroboration for the same pose.
    No alternative position, reprojection or heading is substituted here.
    """
    if not (
        signal is signal0
        and detail >= 0.32
        and (score >= 0.58 or (score >= 0.43 and detail >= 0.43))
    ):
        raise Uncertain("weak_registration")
    wide, value, initial = refine_field(roi, raster, seed, signal=signal, broad=True)
    if (
        not np.isfinite([*wide, value, initial]).all()
        or value < (0.74 if score < 0.58 else 0.64)
        or value < initial - 0.04
        or abs(wrap(wide[1] - adjusted[1])) > 1.25
        or math.hypot(wide[2] - adjusted[2], wide[3] - adjusted[3]) > 1.15 * PXM
        or math.hypot(wide[2] - seed[2], wide[3] - seed[3]) > 2.65
    ):
        raise Uncertain("weak_registration")
    return float(value)


def _low_pass_score(a, pred, mask):
    """Normalise both sides inside identical valid pixels before comparison."""
    weights = cv2.GaussianBlur(mask, (0, 0), 2.3)
    inside = (weights > 0.8) & (mask > 0)
    if np.count_nonzero(inside) < 8000:
        raise Uncertain("little_detail")

    def smooth(plane):
        values = cv2.GaussianBlur(plane, (0, 0), 2.3)[inside] / weights[inside]
        return values - values.mean()

    x, y = smooth(a), smooth(pred)
    return float((x @ y) / max(1.0, np.linalg.norm(x) * np.linalg.norm(y)))


def _fit(roi, raster, xy, yaw, acquire, signal):
    """One local step from the previous observation in corrected world metres."""
    if len(xy) != 2 or not (
        max(abs(v) for v in xy) < 3400 and math.isfinite(yaw) and np.isfinite(xy).all()
    ):
        raise Uncertain("invalid_seed")
    arrow = mini_angle(roi)
    x, y = np.asarray(xy) - offset(yaw)
    u = ORIGIN + x * PXM
    v = ORIGIN - y * PXM
    if not (85 <= u < raster.shape[1] - 85 and 85 <= v < raster.shape[0] - 85):
        raise Uncertain("edge_of_atlas")
    if acquire:
        require_two_axes(roi, signal=signal)
        seeds = ref(roi, raster, [(0.0, yaw, u, v)], signal=signal)
        if len(seeds) != 1:
            raise Uncertain("seed_missing")
        seed = seeds[0]
    else:
        seed = np.asarray([0.0, yaw, u, v, 0.0])
    adjusted, detail, initial = refine_field(roi, raster, seed, signal=signal)
    _, b, u, v, _ = adjusted
    if math.hypot(u - seed[2], v - seed[3]) > 2.65 or detail < initial - 0.04:
        raise Uncertain("unstable_fit")
    a, w = signal(roi)
    mat = cv2.getRotationMatrix2D((float(u), float(v)), 90 - b, 2.0)
    mat[:, 2] += [116 - u, 116 - v]
    pred = (cv2.warpAffine(raster, mat, (234, 234)).astype("f") - 65) * w
    pred -= w * pred.sum() / w.sum()
    sc = float((a.ravel() @ pred.ravel()) / max(1.0, np.linalg.norm(a) * np.linalg.norm(pred)))
    if not np.isfinite([*adjusted, sc, detail]).all():
        raise Uncertain("weak_registration")
    broad = detail < (0.55 if acquire else 0.49)
    score = sc
    if acquire and broad and sc < 0.58:
        raise Uncertain("weak_acquisition")
    if not acquire and signal is signal0 and 0.43 <= sc < 0.52 and detail >= 0.43:
        # Brightness gradients can obscure an otherwise sharp road edge.
        # Require correlation in two bands and retain weak luma for coasting.
        broad = True
    elif sc < 0.58 and broad and signal is signal0 and not acquire and sc >= 0.47:
        # Only for a known local position. Retain the raw luma for speed limits.
        soft = _low_pass_score(a, pred, w)
        if soft >= 0.65:
            score = soft
    wide_score = None
    if broad:
        wide_score = _broad_agreement(roi, raster, seed, adjusted, signal, score, detail)
    elif score < 0.52:
        raise Uncertain("weak_registration")
    if acquire and (seed[0] < 0.645 or (detail < 0.55 and not broad)):
        raise Uncertain("weak_acquisition")
    b = float(wrap(b))
    dx, dy = offset(b)
    here = (float((u - ORIGIN) / PXM + dx), float((ORIGIN - v) / PXM + dy))
    return Pose(here, b, sc, detail, float(wrap(arrow + b - 180)), broad, wide_score)

"""Absolute, no-prior localisation from the native HUD on a verified game frame.

Only the centre 234 x 234 pixels around the minimap are consumed. Coordinates
are derived from the client's unencrypted UI tiles. No textures are shipped or
written. World search uses one orientation plane at a time on the CPU.
"""

from __future__ import annotations

import math
import struct
import zipfile
from dataclasses import dataclass

import cv2
import numpy as np

from .black_russia_radar import CLEAN, Uncertain, mini_angle, tile, wrap

TILE = 256
COUNT = 14
PXM = 0.512
ORIGIN = COUNT * TILE / 2
RATIO = 2
ROI = 117
PLANE_STEP = 4
PLANE_SIDE = 27
ANGLE_STEP = 9
BASENAME = "Map/Images/MapTiles/radar"
ARCHIVE = "client-16.124.0/textures/gui_textures2.astc.bpc"


def read_tile(raw):
    header = (
        0x04030201,
        0x1401,
        1,
        0x1908,
        0x8058,
        0x8058,
        TILE,
        TILE,
        0,
        0,
        1,
        9,
        0,
        TILE * TILE * 4,
    )
    if (
        len(raw) != 349628
        or raw[4:16] != b"\xabKTX 11\xbb\r\n\x1a\n"
        or struct.unpack_from("<14I", raw, 16) != header
    ):
        raise ValueError("Unsupported tile format")
    data = np.frombuffer(raw, dtype=np.uint8, count=TILE * TILE * 4, offset=72).reshape(
        (TILE, TILE, 4)
    )
    return cv2.cvtColor(data, cv2.COLOR_RGBA2GRAY)


def load_atlas(archive):
    image = np.empty((COUNT * TILE, COUNT * TILE), np.uint8)
    with zipfile.ZipFile(archive) as z:
        names = z.namelist()
        for i in range(COUNT**2):
            name = f"{BASENAME}{i}.btx"
            if names.count(name) != 1 or z.getinfo(name).file_size != 349628:
                raise ValueError("Missing or repeated tile")
            col, row = i % COUNT, i // COUNT
            image[row * TILE : (row + 1) * TILE, col * TILE : (col + 1) * TILE] = read_tile(
                z.read(name)
            )
    return image


def dusk_signal(h):
    """Suppress bright floating labels on a dark, semi-transparent winter map.

    Only activate on genuinely dark neutral coverage. Reject crops where
    removing overlays leaves insufficient structure for a two-axis fit.
    """
    if h.shape != (234, 234, 3) or h.dtype != np.uint8:
        raise Uncertain("radar_shape")
    b, g, r = cv2.split(h.astype(np.float32))
    neutral = (b - g > -18) & (b - g < 37) & (abs(r - g) < 17) & CLEAN
    if np.count_nonzero(neutral & (g > 25) & (g <= 50)) < 11500:
        return None
    blocked = (g > 179) | (g < 26) | (np.abs(g - r) > 23) | (b - g > 37) | (g - b > 20)
    keep = (
        neutral
        & (g > 25)
        & (g < 144)
        & (cv2.dilate(np.uint8(blocked), np.ones((7, 7), np.uint8)) == 0)
    )
    if np.count_nonzero(keep) < 14500:
        return None
    a = (b + r + g) / 3
    if a[keep].std() < 10.5:
        return None
    return np.float32((a - np.mean(a[keep])) * keep), np.float32(keep)


def signal0(h):
    night = dusk_signal(h)
    if night is not None:
        return night
    if h.shape != (234, 234, 3) or h.dtype != np.uint8:
        raise Uncertain("radar_shape")
    b, g, r = cv2.split(h.astype(np.float32))
    neutral = (b - g < 40) & (abs(r - g) < 12) & CLEAN & (g < 184) & (g > 44)
    keep = (b - g > 4) & neutral
    # The translucent radar loses its blue cast over trees and dark buildings.
    # Recover neutral cartography only if both coverage and chroma indicate
    # that case. The map score and alternative-site gates stay unchanged.
    if np.count_nonzero(keep) < 12000 and np.count_nonzero(neutral) > 18000:
        if -11 <= np.median((b - g)[neutral]) <= 4:
            keep = (b - g > -11) & neutral
    a = (b + r + g) / 3
    if np.count_nonzero(keep) < 8800 or a[keep].std() < 9.0:
        raise Uncertain("too_little_map")
    return np.float32((a - np.mean(a[keep])) * keep), np.float32(keep)


def normalized(c, b, threshold):
    good = b > threshold
    if int(np.count_nonzero(good)) < 0.09 * good.size:
        raise Uncertain("insufficient_coverage")
    y = c[good] / b[good]
    y -= y.mean()
    magnitude = np.linalg.norm(y)
    if not (magnitude > 1e-4):
        raise Uncertain("flat_signature")
    arr = np.zeros_like(c)
    arr[good] = y / magnitude
    return arr, np.float32(good)


def score_map(source, squares, template, mask, minimum):
    cross = cv2.matchTemplate(source, template, cv2.TM_CCORR)
    mean = cv2.matchTemplate(source, mask, cv2.TM_CCORR)
    energy = cv2.matchTemplate(squares, mask, cv2.TM_CCORR)
    count = mask.sum()
    return cross / np.sqrt(np.maximum(energy - mean * mean / count, count * minimum**2))


def tile_scaled(a, z, width, skip, c=116):
    # output centre of cell index width//2 corresponds to c
    m = cv2.getRotationMatrix2D((c, c), z, 1 / skip)
    m[:, 2] += width // 2 - c
    return cv2.warpAffine(a, m, (width, width))


def orient(h, step, hs, w):
    a, m = signal0(h)
    denom = 2 * hs
    sig = max(0.84, 0.422 * denom)
    u = cv2.GaussianBlur(a, (0, 0), sig)
    v = cv2.GaussianBlur(m, (0, 0), sig)
    for z in np.arange(0, 360, step):
        c = tile_scaled(u, z, w, denom)
        b = tile_scaled(v, z, w, denom)
        yield z + 90, *normalized(c, b, 0.61)


def atlas_grid(source, hscale):
    a = cv2.resize(
        np.float32(source), (0, 0), fx=1 / hscale, fy=1 / hscale, interpolation=cv2.INTER_AREA
    )
    return cv2.GaussianBlur(a, (3, 3), 0.4)


def top_cpu(h, A, hs=PLANE_STEP, step=ANGLE_STEP, w=PLANE_SIDE):
    a = A - 55
    b = a * a
    cs = []
    for z, q, m in orient(h, step, hs, w):
        s = score_map(a, b, q, m, 8.5)
        for j in range(3):
            _, sc, _, (x, y) = cv2.minMaxLoc(s)
            cs.append([sc, z, (x + w // 2 + 0.5) * hs, (y + w // 2 + 0.5) * hs])
            s[max(0, y - 6) : y + 7, max(0, x - 6) : x + 7] = -1
    return np.array(sorted(cs, reverse=True))


def parabolic(a, b, c):
    d = a + c - 2.0 * b
    return float(np.clip((a - c) * 0.5 / d, -0.5, 0.5)) if d < -0.00001 else 0.0


def peak2(s):
    _, sc, _, (x, y) = cv2.minMaxLoc(s)
    if not (0 < x < s.shape[1] - 1 and 0 < y < s.shape[0] - 1):
        return sc - 1, x, y
    return sc, x + parabolic(*s[y, x - 1 : x + 2]), y + parabolic(*s[y - 1 : y + 2, x])


def ref(h, grid, proposals, limit=5, *, signal=signal0):
    a, m = signal(h)
    w = ROI
    half = w // 2
    sig = 0.957
    wa = cv2.GaussianBlur(a, (7, 7), sig)
    wm = cv2.GaussianBlur(m, (7, 7), sig)
    answers = []
    used = []
    for coarse, yaw, u, v in proposals:
        if any(np.hypot(u - x, v - y) < 10 and abs(wrap(yaw - d)) < 19 for x, y, d in used):
            continue
        if len(used) >= limit:
            break
        used.append((u, v, yaw))
        x = int(round(u))
        y = int(round(v))
        r = half + 9
        if x < r or y < r or x + r >= grid.shape[1] or y + r >= grid.shape[0]:
            continue
        src = np.float32(grid[y - r : y + r + 1, x - r : x + r + 1]) - 65
        sq = src * src

        def check(z):
            c = tile_scaled(wa, z - 90, w, RATIO)
            b = tile_scaled(wm, z - 90, w, RATIO)
            arr, weight = normalized(c, b, 0.78)
            s = score_map(src, sq, arr, weight, 7.5)
            val, dx, dy = peak2(s)
            return val, z, x + dx - 9, y + dy - 9

        co = max(check(z) for z in np.arange(yaw - 7.5, yaw + 7.61, 2.5))
        fine = max(check(z) for z in np.arange(co[1] - 1.9, co[1] + 1.91, 0.54))
        answers.append((*fine, coarse))
    return np.array(sorted(answers, reverse=True))


@dataclass(frozen=True)
class Fix:
    xy: tuple[float, float]
    yaw: float
    score: float
    margin: float
    global_search: bool


def select_ranked(rows):
    if len(rows) < 2 or not np.isfinite(rows).all():
        raise Uncertain("no_independent_runner_up")
    score, theta, u, v, initial = rows[0]
    # Adjacent proposals can refine to the same location. Keep alternatives
    # only if they imply a different position or bearing.
    alts = [
        s for s, t, x, y, _ in rows[1:] if math.hypot(u - x, v - y) > 4 or abs(wrap(t - theta)) > 11
    ]
    if not alts:
        raise Uncertain("no_independent_runner_up")
    margin = score - max(alts)
    if score < 0.645 or initial < 0.60 or margin < 0.067:
        raise Uncertain("ambiguous_site")
    return Fix(
        ((u - ORIGIN) / PXM, (ORIGIN - v) / PXM), wrap(theta), float(score), float(margin), True
    )


def fine_texture(im, raster, ranked):
    a, mask = signal0(im)

    def smooth(x, sig):
        return cv2.GaussianBlur(x, (0, 0), sig)

    den1 = smooth(mask, 1.05)
    den2 = smooth(mask, 5.0)
    inside = (den1 > 0.72) & (den2 > 0.52) & (mask > 0)
    if inside.sum() < 4150:
        raise Uncertain("little_detail")

    def lap(x):
        d = smooth(x, 1.05) / (den1 + 1e-5) - smooth(x, 5.0) / (den2 + 1e-5)
        v = np.clip(d[inside], -16.0, 16.0)
        return v / (np.linalg.norm(v) + 1e-6)

    q = lap(a)
    results = []
    for score, the, u, v, pre in ranked:
        mat = cv2.getRotationMatrix2D((float(u), float(v)), 90 - the, 2)
        mat[:, 2] += np.array([116 - u, 116 - v])
        patch = cv2.warpAffine(raster, mat, (234, 234))
        k = lap((np.float32(patch) - 70.0) * mask)
        results.append(float(np.dot(k, q)))
    return np.asarray(results)


def search_depth(proposals):
    """Expand the verification set when coarse search cannot separate sites.

    An isolated coarse maximum is cheap. Rows of identical streets can bury
    the correct fine match below the first eight. Bound the total CPU work.
    """
    if len(proposals) < 2 or not np.isfinite(proposals).all():
        raise Uncertain("invalid_candidates")
    scores = np.asarray(proposals)[:, 0]
    crowded = np.count_nonzero(scores >= np.max(scores) - 0.07)
    return min(24, max(8, int(crowded) + 4))


def require_two_axes(h, *, signal=signal0):
    """A straight stripe constrains cross-track distance but not progress along it."""
    a, mask = signal(h)
    inside = cv2.erode(mask, np.ones((9, 9), np.uint8))
    blurred = cv2.GaussianBlur(a, (7, 7), 1.2)
    dx = cv2.Sobel(blurred, cv2.CV_32F, 1, 0) * inside
    dy = cv2.Sobel(blurred, cv2.CV_32F, 0, 1) * inside
    field = np.stack((dx.ravel(), dy.ravel()))
    lo, hi = np.linalg.eigvalsh(field @ field.T)
    if lo < 0.045 * max(1.0, hi):
        raise Uncertain("unobservable_axis")


def resolve_hud(h, raster, proposals):
    # Broad building footprints can be almost interchangeable, especially near stations.
    # Require the leading luminance solution to survive an independent band-pass check.
    require_two_axes(h)
    depth = search_depth(proposals)
    rows = ref(h, raster, proposals, limit=depth)
    if len(rows) < 2 or not np.isfinite(rows).all():
        raise Uncertain("no_independent_runner_up")
    detail = fine_texture(h, raster, rows)
    if detail[0] < 0.30 or rows[0, 0] < 0.645:
        raise Uncertain("low_structural_support")
    if depth == 24 and (rows[0, 0] < 0.86 or detail[0] < 0.65):
        raise Uncertain("crowded_coarse_matches")
    scores = 0.80 * rows[:, 0] + 0.20 * detail
    if int(np.argmax(scores)) != 0:
        raise Uncertain("texture_contradiction")
    rows[:, 0] = scores
    return select_ranked(rows)


class RadarAtlas:
    def __init__(self, archive):
        self.raster = load_atlas(archive)
        self.plane = atlas_grid(self.raster, PLANE_STEP)

    def global_fix(self, frame, *, engine=None):
        h = tile(frame)
        mini_angle(h)
        proposals = top_cpu(h, self.plane) if engine is None else engine.search(h)
        return resolve_hud(h, self.raster, proposals)

    def local_fix(self, frame, xy, yaw):
        """Refine a short measured displacement. Never use a requested goal as the prior."""
        h = tile(frame)
        mini_angle(h)
        if not (math.isfinite(yaw) and len(xy) == 2 and all(abs(v) < 3500 for v in xy)):
            raise Uncertain("invalid_prediction")
        u, v = ORIGIN + xy[0] * PXM, ORIGIN - xy[1] * PXM
        candidates = ref(
            h, self.raster, [(0.0, yaw + offset, u, v) for offset in (0, -21, 21)], limit=3
        )
        if len(candidates) < 2 or not np.isfinite(candidates).all():
            raise Uncertain("outside_world")
        score, angle, x, y, _ = candidates[0]
        drift = math.hypot(x - u, y - v) / PXM
        if score < 0.66 or drift > 3.5 or abs(wrap(angle - yaw)) > 14:
            raise Uncertain("local_disagreement")
        return Fix(
            ((x - ORIGIN) / PXM, (ORIGIN - y) / PXM),
            wrap(angle),
            float(score),
            float(score - candidates[1, 0]),
            False,
        )


def agree(a, b, *, tolerance=1.3):
    if not (a.global_search and b.global_search):
        raise Uncertain("need_global_pair")
    if not (math.dist(a.xy, b.xy) <= tolerance and abs(wrap(a.yaw - b.yaw)) <= 2):
        raise Uncertain("moving_while_localizing")
    return b

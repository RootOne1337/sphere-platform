"""Offline right-lane geometry and kinematic checks. All distances are game metres."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np


class NoRoute(ValueError):
    """The supplied geometry cannot support the requested ride."""

    def __init__(self, reason, *, position=None):
        super().__init__(reason)
        self.position = position


def lengths(p):
    return np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(p[:, :2], axis=0), axis=1))]


def _at(p, s, q):
    return np.column_stack([np.interp(q, s, a) for a in p.T])


def _dense(p, step=1.0):
    s = lengths(p)
    if s[-1] < 4.0 or s[-1] > 30000:
        raise NoRoute("ride_length")
    return _at(p, s, np.linspace(0.0, s[-1], 1 + math.ceil(s[-1] / step)))


def _directions(p):
    d = np.diff(p[:, :2], axis=0)
    return d / np.linalg.norm(d, axis=1)[:, None]


def _turns(u):
    return np.diff(np.unwrap(np.arctan2(u[:, 1], u[:, 0])))


def _round(p):
    """Join the offset tangents by inscribed arcs without overlapping adjacent trims."""
    p = p[np.r_[True, np.diff(lengths(p)) > 1e-4]]
    if len(p) < 3:
        return p
    u = _directions(p)
    turn = _turns(u)
    if np.max(abs(turn)) > math.radians(136):
        raise NoRoute("lane_fold", position=tuple(p[1 + int(np.argmax(abs(turn)))]))
    half = np.tan(abs(turn) / 2)
    # Reserve space in proportion to both neighbours' actual tangent requests.
    want = np.r_[
        0,
        np.minimum(8.5, (np.where(turn < 0, 5.2, 7.0) + 13.0 * np.exp(-3.0 * abs(turn))) * half),
        0,
    ]
    ratio = np.minimum(1, 0.94 * np.diff(lengths(p)) / np.maximum(1e-8, want[:-1] + want[1:]))
    trim = want[1:-1] * np.minimum(ratio[1:], ratio[:-1])
    out = [p[:1]]
    for i, (angle, distance) in enumerate(zip(turn, trim), 1):
        if distance < 0.35:
            out.append(p[i : i + 1])
            continue
        radius = distance / half[i - 1]
        entry = p[i, :2] - distance * u[i - 1]
        radial = np.sign(angle) * radius * np.array([u[i - 1, 1], -u[i - 1, 0]])
        center = entry - radial
        a = np.linspace(0.0, angle, max(2, math.ceil(abs(angle) / 0.11)) + 1)
        arc = center + np.outer(np.cos(a), radial) + np.outer(np.sin(a), [-radial[1], radial[0]])
        z0 = p[i, 2] - distance * (p[i, 2] - p[i - 1, 2]) / math.dist(p[i, :2], p[i - 1, :2])
        z1 = p[i, 2] + distance * (p[i + 1, 2] - p[i, 2]) / math.dist(p[i + 1, :2], p[i, :2])
        out.append(np.column_stack([arc, np.linspace(z0, z1, len(a))]))
    out.append(p[-1:])
    return np.vstack(out)


def lane(vertices, widths, first, last):
    """Intersect the right offsets at each vertex, round, sample and smooth small kinks."""
    p = np.asarray(vertices, float)
    u = _directions(p)
    norm = u[:, ::-1] * [1, -1]
    normal = (norm[1:] + norm[:-1]) / (1 + (u[:-1] * u[1:]).sum(axis=1))[:, None]
    line = p.copy()
    line[1:-1, :2] += normal * ((widths[1:] + widths[:-1]) / 2)[:, None]
    line[0], line[-1] = first, last
    # A projection very close to a junction can already be beyond its miter.
    if len(line) > 2 and np.dot(line[1, :2] - line[0, :2], u[0]) < 0.2:
        line = np.delete(line, 1, axis=0)
    if len(line) > 2 and np.dot(line[-1, :2] - line[-2, :2], u[-1]) < 0.2:
        line = np.delete(line, -2, axis=0)
    # A very short straight sample beside a junction can consume the whole
    # tangent of a turn. Drop it only when the longer chord agrees in XYZ.
    if len(line) > 2:
        chord = line[2:] - line[:-2]
        length = np.linalg.norm(chord[:, :2], axis=1)
        frac = ((line[1:-1, :2] - line[:-2, :2]) * chord[:, :2]).sum(axis=1) / np.maximum(
            length**2, 1e-8
        )
        error = line[1:-1] - (line[:-2] + frac[:, None] * chord)
        redundant = (np.linalg.norm(error[:, :2], axis=1) < 0.20) & (abs(error[:, 2]) < 0.29)
        eligible = redundant & (frac > 0) & (frac < 1) & (np.minimum(frac, 1 - frac) * length < 8)
        corner = np.r_[False, abs(_turns(_directions(line))) > math.radians(22), False]
        eligible &= corner[:-2] | corner[2:]
        # Keep an original neighbour on either side of every removed vertex.
        line = line[np.r_[True, ~(eligible & ~np.r_[False, eligible[:-1]]), True]]
    base = _dense(_round(line))
    # Symmetric filtering with a linear continuation at each end preserves the endpoints.
    delta = np.diff(base, axis=0)
    pad = np.arange(1, 5)[:, None]
    extended = np.vstack([base[0] - pad[::-1] * delta[0], base, base[-1] + pad * delta[-1]])
    kernel = np.exp(-0.5 * (np.arange(-4, 5) / 1.4) ** 2)
    result = np.column_stack([np.convolve(x, kernel / kernel.sum(), "valid") for x in extended.T])
    result[0], result[-1] = first, last
    return result


def support(levels, p):
    """An overpass and its road below cannot confirm each other's surface."""
    return np.fromiter(
        (any(abs(h - z) < 0.85 for h in levels(x, y)) for x, y, z in p), bool, len(p)
    )


def _checked(levels, p, dense=False):
    """Check each output chord and mark both endpoints when the interior fails."""
    ok = support(levels, p)
    if dense:
        t = np.arange(1, 20)[:, None] / 20
        checks = p[:-1, None, :] + t * np.diff(p, axis=0)[:, None, :]
        mid = support(levels, checks.reshape(-1, 3)).reshape(len(p) - 1, -1).all(axis=1)
    else:
        mid = support(levels, 0.5 * (p[:-1] + p[1:]))
    ok[:-1] &= mid
    ok[1:] &= mid
    return ok


def _runs(mask):
    return np.flatnonzero(np.diff(np.r_[False, mask, False])).reshape(-1, 2)


def _groups(mask, spacing):
    """Combine nearby unsupported samples to avoid consecutive lane changes."""
    hits = np.flatnonzero(mask)
    if len(hits):
        for group in np.split(hits, np.flatnonzero(np.diff(hits) > spacing) + 1):
            yield int(group[0]), int(group[-1] + 1)


def _shift(levels, p, right, a, b, delta, dense):
    # A wider move needs a longer taper. Never jump across a verge in one chord.
    size = max(11, math.ceil(8 * abs(delta)))
    lo = max(a - size, 0)
    hi = min(b + size, len(p))
    if min(a - lo, hi - b) < max(5, 0.8 * size):
        return None
    if abs(delta) > 1.5:
        # A second lane can only be nominated along a through road. Probe
        # each entry and exit cross-section as well as the entire riding line.
        if np.max(abs(_turns(right[lo:hi]))) > math.radians(3.0):
            return None
        for pos in (lo + size // 2, hi - 1 - size // 2):
            across = p[pos] + np.outer(
                np.linspace(0, delta, 1 + math.ceil(abs(delta) / 0.5)), [*right[pos], 0]
            )
            if not support(levels, across).all():
                return None
    j = np.arange(lo, hi)
    phase = np.minimum(1, np.minimum((j - lo) / (a - lo), (hi - 1 - j) / (hi - b)))
    taper = 0.5 - 0.5 * np.cos(math.pi * phase)
    trial = p[lo:hi].copy()
    trial[:, :2] += (delta * taper)[:, None] * right[lo:hi]
    if (
        _checked(levels, trial[a - lo - 2 : b - lo + 2], dense).all()
        and _checked(levels, trial, dense).all()
    ):
        return lo, hi, trial
    return None


def _crossover(levels, p, right, a, b, limit):
    """Place a smooth lane change before or after a short gap on a through road.

    A pair of staggered interruptions may admit a diagonal pass but no fixed
    offset. Both cross-sections and the intervening curve need surface support.
    """
    if b - a > 5 or a < 32 or b + 32 > len(p):
        return None
    if np.max(abs(_turns(right[a - 32 : b + 32]))) > math.radians(3):
        return None
    mid = 0.5 * (a + b - 1)
    lo, hi = a - 31, b + 31
    j = np.arange(lo, hi)
    for shift in (3.35, 4.30, 5.17):
        if shift > limit:
            continue
        if not all(
            support(levels, p[pos] + np.outer(np.linspace(0, shift, 13), [*right[pos], 0])).all()
            for pos in (a - 20, b + 20)
        ):
            continue
        for radius in (21, 18, 15):
            for bias in (
                0.25,
                -0.25,
                0.33,
                -0.33,
                0.4,
                -0.4,
                0.375,
                -0.375,
                0.35,
                -0.35,
                0.31,
                -0.31,
            ):
                fraction = np.clip(abs((j - mid) / radius - bias), 0, 1)
                taper = 0.5 + 0.5 * np.cos(math.pi * fraction)
                trial = p[lo:hi].copy()
                trial[:, :2] += (shift * taper)[:, None] * right[lo:hi]
                if not _checked(levels, trial[a - lo - 3 : b - lo + 3], True).all():
                    continue
                s = lengths(trial)
                if support(
                    levels, _at(trial, s, np.linspace(0, s[-1], 1 + math.ceil(s[-1] / 0.15)))
                ).all():
                    return lo, hi, trial
    return None


def adjust(levels, p, vertices, *, dense=False, blocked=()):
    """Fit right-lane deviations only on a continuously sampled road surface."""
    ok = _checked(levels, p, dense)
    if len(blocked):
        ok[blocked] = False
    if ok.all():
        return p
    out = p.copy()
    vec = np.gradient(p[:, :2], axis=0)
    right = (vec / np.linalg.norm(vec, axis=1)[:, None])[:, ::-1] * [1, -1]
    ref = np.asarray(vertices, float)
    segment = np.diff(ref, axis=0)
    distance = np.linalg.norm(segment[:, :2], axis=1)
    unit = segment[:, :2] / distance[:, None]

    def offset(pos):
        # Estimate the inward limit from an aligned segment at the same height.
        t = np.clip(((p[pos, :2] - ref[:-1, :2]) * unit).sum(axis=1) / distance, 0, 1)
        error = p[pos] - (ref[:-1] + t[:, None] * segment)
        near = np.linalg.norm(error, axis=1)
        near[(unit[:, 1] * right[pos, 0] - unit[:, 0] * right[pos, 1]) < 0.44] = np.inf
        index = int(np.argmin(near))
        if not math.isfinite(near[index]) or abs(error[index, 2]) > 0.85:
            return math.nan
        return error[index, 0] * unit[index, 1] - error[index, 1] * unit[index, 0]

    small = tuple(
        sign * amount for amount in (0.15, 0.25, 0.45, 0.75, 1.05, 1.35, 1.5) for sign in (-1, 1)
    )
    seen = set()
    for spacing in (55, 16, 1):
        for a, b in _groups(~ok, spacing):
            if (a, b) in seen or b - a > 200 or not a or b == len(p):
                continue
            seen.add((a, b))
            offsets = [offset(i) for i in {a, (a + b - 1) // 2, b - 1}]
            if not all(map(math.isfinite, offsets)):
                continue
            for shift in (*small, 2.1, 2.55, 3.0, 3.35, 3.75, 4.15, 4.6, 5.17):
                if min(offsets) + shift < 0.85 or max(offsets) + shift > 8:
                    continue
                moved = _shift(levels, out, right, a, b, shift, dense)
                if moved is not None:
                    break
            else:
                moved = _crossover(levels, out, right, a, b, 8 - max(offsets))
            if moved is not None:
                lo, hi, trial = moved
                out[lo:hi] = trial
                ok[lo:hi] = True
    return out


def merge(levels, line, origin, heading, offset):
    """Cubic approach from the right, with a matching lane tangent and a checked surface."""
    xy = np.asarray(origin[:2])
    s = lengths(line)
    forward = _directions(line)
    d = xy - line[0, :2]
    side = d @ (forward[0, ::-1] * [1, -1])
    if not (-min(offset - 0.85, 1.4) <= side <= 14 and abs(d @ forward[0]) <= 2.0):
        return None
    if np.linalg.norm(d) < 0.04:
        if (
            heading is not None
            and math.cos(heading - math.atan2(forward[0, 1], forward[0, 0])) < 0.97
        ):
            return None
        return line
    for span in dict.fromkeys(max(12, factor * abs(side)) for factor in (2.9, 2.45, 2.1, 1.8, 3.5)):
        k = int(np.searchsorted(s, span))
        candidate = _approach(levels, line, origin, heading, offset, forward, k)
        if candidate is not None:
            return candidate
    return None


def _approach(levels, line, origin, heading, offset, forward, k):
    xy = origin[:2]
    if k + 4 >= len(line) or np.any(forward[: k + 1] @ forward[0] < 0.97):
        return None
    start = np.array([*xy, origin[2] if len(origin) == 3 else line[0, 2]])
    end = line[k]
    incoming = forward[0] if heading is None else np.array([math.cos(heading), math.sin(heading)])
    if incoming @ forward[0] < -0.5:
        return None
    arm = math.dist(start[:2], end[:2]) / 3
    a = start + np.r_[incoming * arm, 0]
    b = end - np.r_[forward[k] * arm, 0]
    t = np.linspace(0, 1, 1 + math.ceil(arm * 5))[:, None]
    curve = (1 - t) ** 3 * start + 3 * t * (1 - t) ** 2 * a + 3 * t**2 * (1 - t) * b + t**3 * end
    lateral = (curve[:, :2] - line[0, :2]) @ (forward[0, ::-1] * [1, -1])
    if min(lateral) < 0.7 - offset or not _checked(levels, curve).all():
        return None
    return np.vstack([curve[:-1], line[k:]])


@dataclass(frozen=True)
class Problem:
    reason: str
    start_m: float
    end_m: float


@dataclass(frozen=True)
class Profile:
    xyz: np.ndarray
    along: np.ndarray
    curvature: np.ndarray
    kmh: np.ndarray
    problems: tuple[Problem, ...]


def export_gaps(levels, p):
    """Independently resample five-decimal coordinates by total arc length."""
    points = np.round(p, 5)
    s = lengths(points)
    at = np.linspace(0.0, s[-1], 1 + math.ceil(s[-1] / 0.1))
    good = support(levels, _at(points, s, at))
    i = np.searchsorted(s, at[~good])
    return np.unique(np.r_[i, np.maximum(i - 1, 0)])


def _ground(levels, samples):
    """Match the closest surveyed height. Bound temporary Python objects per chunk."""

    def heights():
        for start in range(0, len(samples), 4096):
            for x, y, z in samples[start : start + 4096].tolist():
                nearest = math.nan
                gap = 0.85
                for h in levels(x, y):
                    error = abs(h - z)
                    if error < gap:
                        gap, nearest = error, h
                yield nearest

    return np.fromiter(heights(), float, len(samples))


def profile(levels, p, cruise, *, step=0.5):
    """Bound speed by curvature and both longitudinal accelerations. End at rest."""
    s = lengths(p)
    ds = np.diff(s)
    if s[-1] < 4 or ds.min() < 0.01:
        raise NoRoute("ride_length")
    # Check every chord, retaining its endpoints even on a short merge or arc.
    repeat = np.ceil(ds / step).astype(int).clip(1)
    j = np.repeat(np.arange(len(ds)), repeat)
    checks = (
        s[j]
        + ds[j] * (np.arange(len(j)) - np.repeat(np.cumsum(repeat) - repeat, repeat)) / repeat[j]
    )
    checks = np.r_[checks, s[-1]]
    ground = _ground(levels, _at(p, s, checks))
    ok = np.isfinite(ground)
    issues = [
        Problem(
            "missing_surface", float(checks[max(0, a - 1)]), float(checks[min(len(checks) - 1, b)])
        )
        for a, b in _runs(~ok)
    ]
    # A sudden step can stay inside the vertical tolerance on both sides.
    for a, b in _runs(abs(np.diff(ground)) > 0.35 + 0.28 * np.diff(checks)):
        issues.append(Problem("surface_step", float(checks[a]), float(checks[b])))
    angle = abs(_turns(_directions(p)))
    span = np.linalg.norm(p[2:, :2] - p[:-2, :2], axis=1)
    curvature = np.r_[0, 2 * np.sin(angle) / np.maximum(span, 1e-6), 0]
    for a, b in _runs((curvature[1:-1] > 1 / 3.2) | (angle > math.radians(28))):
        issues.append(Problem("tight_turn", float(s[a]), float(s[b + 1])))
    for a, b in _runs(abs(np.diff(p[:, 2])) > 0.28 * ds):
        issues.append(Problem("steep_grade", float(s[a]), float(s[b])))
    squared = np.minimum((cruise / 3.6) ** 2, 2.4 / np.maximum(curvature, 1e-8))
    # The next 2.5 m are inside the command response horizon.
    local_cap = squared
    for d in (1.0, 1.8, 2.5):
        squared = np.minimum(squared, np.interp(s + d, s, local_cap))
    squared[0] = squared[-1] = 0
    # A pair of cumulative minima is equivalent to applying v² <= u² + 2 a ds.
    accel = 2 * 1.7 * s
    brake = 2 * 2.2 * s
    squared = np.minimum.accumulate(squared - accel) + accel
    squared = np.minimum.accumulate((squared + brake)[::-1])[::-1] - brake
    kmh = 3.6 * np.sqrt(squared.clip(0))
    for arr in (p, s, curvature, kmh):
        arr.flags.writeable = False
    return Profile(p, s, curvature, kmh, tuple(sorted(issues, key=lambda x: x.start_m)))

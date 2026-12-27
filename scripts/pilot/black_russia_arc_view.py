"""Short-horizon projection of an isolated avatar outside a slow bend in the game.

Only the original 1920 x 1080 scooter view is calibrated.  A stationary track
can request neutral for the present sample. It cannot grant throttle, cancel a
brake, claim a traffic gap, or remove a crossing label.
"""

from __future__ import annotations

import math

import numpy as np

from .black_russia_radar import wrap


def _basis(yaw):
    a = math.radians(yaw)
    return math.cos(a), math.sin(a)


def _track(box, xy, yaw):
    label, score, left, top, right, bottom = box
    height = bottom - top
    if not (
        label == 0
        and score >= 0.7
        and 422 < left < right < 1498
        and 350 <= top <= 443
        and 478 <= bottom <= 555
        and 93 <= height <= 150
        and 0.21 * height <= right - left <= 0.48 * height
    ):
        return None
    depth = 1771.6 / height
    lat = depth * (960 - (left + right) * 0.5) / 1030
    f = depth - 5
    c, s = _basis(yaw)
    return xy[0] + c * f - s * lat, xy[1] + s * f + c * lat


def _separation(course, p, along, box, side):
    # Envelope every part of the box and a range of depths. Use the closest
    # edge of each 25 cm depth bin. The 25 cm course grid has its own margin.
    dist = np.arange(0.0, 18.01, 0.25) + along
    points = np.column_stack([np.interp(dist, course.s, col) for col in course.points.T]) - p.xy
    c, s = _basis(p.yaw)
    forward = points @ np.array((c, s))
    inside = side * (points @ np.array((-s, c)))
    if not (
        forward[8] > 1.0
        and inside[20] > 2.0
        and inside[36] > 5.0
        and np.min(np.diff(inside[:41])) > 0
    ):
        return 0.0
    h = box.bottom - box.top
    edge = max(abs(box.left - 960), abs(box.right - 960)) + 10
    depths = np.arange(1340.0 / (h + 3), 2320.0 / (h - 3), 0.25)
    dx = np.maximum(0.0, np.abs((depths + 0.125)[:, None] - 5.0 - forward) - 0.575)
    dy = np.maximum(0.0, inside - (depths + 0.25)[:, None] * edge / 980.0)
    return float(np.sqrt((dx * dx + dy * dy).min())) - 0.125


def outside_walker(course, rows, t, p, heading, turn, projection, speed, boxes):
    """Return one verified flank box and lower bound or None for normal handling."""
    skew = wrap(p.yaw - heading)
    if not (
        speed is not None
        and 6 <= speed <= 15
        and 4 <= len(rows)
        and 1 <= len(boxes) < 24
        and 15 <= abs(turn) <= 36
        and 20 <= abs(skew) <= 50
        and turn * skew < 0
        and abs(projection.lateral) <= 0.75
        and course.length - projection.along >= 19
        and p.luma >= 0.69
        and p.detail >= 0.68
        and not getattr(p, "broad", False)
    ):
        return None
    risks = [b for b in boxes if b.risk(skew)]
    if len(risks) != 1 or risks[0].label != 0:
        return None
    b = risks[0]
    side = 1 if turn > 0 else -1
    if not (side * (960 - (b.left + b.right) / 2) > 160 and abs(b.left + b.right - 1920) < 850):
        return None
    now = _track((b.label, b.score, b.left, b.top, b.right, b.bottom), p.xy, p.yaw)
    if now is None:
        return None
    x, y = now
    newest = t
    edge = b.left + b.right
    previous = projection.along
    for row in reversed(rows[-4:]):
        if not (
            0 < newest - row["ms"] <= 245
            and row.get("road") in ("watch", "coast")
            and row.get("meter") == "ocr"
            and row.get("source") == "fit"
            and 5 <= row["v"] <= 17
            and row["power"] >= 0
            and row["score"] >= 0.68
            and row["fine"] >= 0.66
            and abs(row["off"]) < 0.85
            and 0 < previous - row["s"] <= 1.24
            and row["turn"] * side >= 12
            and len(row["objects"]) < 23
        ):
            return None
        candidates = []
        for obj in row["objects"]:
            loc = _track(obj, (row["x"], row["y"]), row["yaw"])
            if loc is not None and math.hypot(loc[0] - x, loc[1] - y) < 1.6:
                candidates.append((loc, obj))
        if len(candidates) != 1:
            return None
        loc, obj = candidates[0]
        if (
            math.dist((x, y), loc) > 0.80
            or abs(loc[0] - now[0]) > 1.0
            or abs(loc[1] - now[1]) > 1.0
            or not 8 <= side * (edge - obj[2] - obj[4]) <= 188
        ):
            return None
        x, y = loc
        newest = row["ms"]
        edge = obj[2] + obj[4]
        previous = row["s"]
    if not (
        435 <= t - newest <= 885
        and projection.along - previous >= 1.15
        and math.dist((x, y), now) < 0.84
    ):
        return None
    gap = _separation(course, p, projection.along, b, side)
    if not math.isfinite(gap) or gap < 2.10:
        return None
    return b, round(gap, 3)


def receding_bend(course, rows, t, p, heading, turn, pr, speed, boxes):
    """Keep the original candidate for the next tick as the camera lags a turn.

    A single neutral sample can keep the wheel turning. A second ambiguous
    frame must go through the ordinary latch, even if the risk has receded.
    """
    skew = wrap(p.yaw - heading)
    if not (
        len(rows) >= 3
        and 3 <= speed <= 12
        and 18 <= abs(turn) <= 38
        and 34 <= abs(skew) <= 60
        and turn * skew < 0
        and p.luma >= 0.72
        and p.detail >= 0.68
        and not getattr(p, "broad", False)
        and abs(pr.lateral) < 0.70
        and course.length - pr.along >= 12
        and 1 <= len(boxes) < 20
    ):
        return False
    old = rows[-1]
    side = 1 if turn > 0 else -1
    if not (
        old["road"] == "coast"
        and old["power"] == 0
        and old["source"] == "fit"
        and old.get("meter") == "ocr"
        and 3 <= old["v"] <= 14
        and old["score"] >= 0.72
        and old["fine"] >= 0.68
        and old["turn"] * side >= 15
        and 0 < t - old["ms"] <= 230
        and 0 < pr.along - old["s"] <= 0.86
        and abs(old["off"]) < 0.8
        and not any(
            r.get("arc_hold") or r.get("arc_flank") or r["road"] in ("brake", "stop", "wait")
            for r in rows[-3:]
        )
    ):
        return False
    risks = [b for b in boxes if b.risk(skew)]
    if len(risks) != 1 or risks[0].label != 0:
        return False
    b = risks[0]
    if not (
        0.58 <= b.score <= 1
        and 430 < b.left < b.right < 1490
        and 364 <= b.top <= 416
        and 494 <= b.bottom <= 511
        and 90 <= b.bottom - b.top <= 128
        and 19 <= b.right - b.left <= 64
    ):
        return False
    if any(
        not x.own
        and x is not b
        and x.label in (0, 1, 2, 3, 5, 6, 7)
        and x.score >= 0.28
        and (x.bottom > 550 or x.label != 0 and x.bottom >= 470)
        for x in boxes
    ):
        return False
    matches = [
        o
        for o in old["objects"]
        if o[0] == 0
        and o[1] >= 0.6
        and 494 <= o[5] <= 511
        and abs(o[5] - b.bottom) <= 7
        and abs(o[3] - b.top) <= 10
        and 26 <= side * (b.left + b.right - o[2] - o[4]) <= 192
    ]
    if len(matches) != 1:
        return False
    c, s = _basis(p.yaw)
    ds = np.arange(0.0, 8.01, 0.25) + pr.along
    points = np.column_stack([np.interp(ds, course.s, col) for col in course.points.T]) - p.xy
    along = points @ np.array((c, s))
    inside = side * (points @ np.array((-s, c)))
    # Bound depth using a range of avatar heights and camera offsets.
    # Require the route to keep curving away for eight metres.
    lower = min(1380.0 / (b.bottom - b.top + 5), 2840.0 / (b.bottom - 298)) - 6.5
    return bool(
        lower - np.max(along) > 2.35
        and along[8] > 0.36
        and inside[20] > 3.5
        and np.min(np.diff(inside)) > 0.04
    )

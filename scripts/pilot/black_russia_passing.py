"""Retrospective scooter telemetry. No result certifies a pass, hit or clear lane.

Keep the terminal guard, screen-space trend and response to a logged pedal
command separate. A missing detection is not evidence that a vehicle left.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class ImageMotion:
    trend: Literal["outward_growth", "inward_growth", "centre_overlap"]
    side: int  # -1 left, +1 right, 0 overlaps centre at least once
    gaps_px: tuple[int, ...]
    widths_px: tuple[int, ...]
    clipped: bool
    class_changed: bool
    turning_view: bool
    then_missing: bool
    earlier_centre: bool | None  # any logged road user, not necessarily this one


@dataclass(frozen=True, slots=True)
class SpeedStep:
    power: tuple[int, int]  # logged command pair, not pedal acknowledgement
    speeds: tuple[int, int, int]  # km/h at command, next observation and following one
    intervals_ms: tuple[int, int]
    from_extra_reading: bool

    @property
    def drop_kmh(self):
        return self.speeds[1] - self.speeds[2]

    @property
    def exceeds_deck_rule(self):
        """Historical deck_shock test. Do not interpret as contact."""
        return 1000 * abs(self.drop_kmh) > 6000 + 21 * self.intervals_ms[1]


@dataclass(frozen=True, slots=True)
class PassingReview:
    status: str | None  # recorded terminal reason, never inferred
    last_road: str | None
    image: ImageMotion | None
    speed: SpeedStep | None


def _int(x, low, high):
    return type(x) is int and low <= x <= high


def _number(x, low, high):
    return type(x) in (float, int) and low <= x <= high and math.isfinite(x)


def _series(items):
    return isinstance(items, (tuple, list))


def _consecutive(rows):
    return all(_int(r.get("ms"), 0, 10**13) for r in rows) and all(
        80 <= b["ms"] - a["ms"] <= 185 for a, b in zip(rows, rows[1:])
    )


def _earlier(trace, size):
    """Keep earlier centre occupation separate from the final edge movement."""
    # A crossing can already precede three frames of outward motion. Search
    # one second ending now, including the measured window in that second.
    following = trace[-size]
    for row in reversed(trace[-14:-size]):
        if not _consecutive((row, following)):
            return None
        if trace[-1]["ms"] - row["ms"] > 1000:
            return False
        following = row
        items = row.get("objects")
        if not _series(items) or len(items) >= 24:
            return None
        for box in items:
            if not _series(box) or len(box) != 6:
                return None
            label, score, x, y, u, v = box
            if not (
                _int(label, 0, 100)
                and _number(score, 0, 1)
                and _int(x, 0, 1919)
                and _int(u, x + 1, 1920)
                and _int(y, 0, 1079)
                and _int(v, y + 1, 1080)
            ):
                return None
            if label in (0, 1, 2, 3, 5, 6, 7) and x <= 960 <= u:
                return True
    return None


def _image(trace):
    # At most one empty, still-braking observation after the measured trend.
    # Never bridge a hole between detections or associate in a crowd.
    last = trace[-1]
    lost = _series(last.get("objects")) and not last["objects"] and last.get("road") == "brake"
    rows = trace[-4:] if lost else trace[-3:]
    if len(rows) != 3 + lost or not _consecutive(rows):
        return None
    if any(r.get("departure") or r.get("landmark") for r in rows):
        return None
    boxes = []
    for r in rows[:3]:
        items = r.get("objects")
        if not _series(items) or len(items) != 1 or not _series(items[0]) or len(items[0]) != 6:
            return None
        label, score, x, y, u, v = items[0]
        if not (
            type(label) is int
            and label in (2, 5, 7)
            and _number(score, 0.45, 1)
            and _int(x, 410, 1504)
            and _int(u, x + 10, 1510)
            and _int(y, 272, 900)
            and _int(v, max(450, y + 12), 912)
            and _number(r.get("yaw"), -180, 180)
            and _number(r.get("dir"), -180, 180)
        ):
            return None
        boxes.append(items[0])
    pairs = tuple(zip(boxes, boxes[1:]))
    if any(min(a[4], b[4]) <= max(a[2], b[2]) or abs(a[3] - b[3]) > 50 for a, b in pairs):
        return None
    gaps = tuple(max(x - 960, 960 - u, 0) for _, _, x, _, u, _ in boxes)
    widths = tuple(q[4] - q[2] for q in boxes)
    if 0 in gaps:
        trend, side = "centre_overlap", 0
    else:
        side = -1 if boxes[0][4] < 960 else 1
        moves = [b - a for a, b in zip(gaps, gaps[1:])]
        if not all(b > a for a, b in zip(widths, widths[1:])) or any(b[5] < a[5] for a, b in pairs):
            return None
        if min(moves) >= 10:
            trend = "outward_growth"
        elif max(moves) <= -10:
            trend = "inward_growth"
        else:
            return None

    def angle(a, b):
        return abs((a - b + 180) % 360 - 180)

    return ImageMotion(
        trend,
        side,
        gaps,
        widths,
        any(q[2] <= 424 or q[4] >= 1496 or q[3] <= 280 or q[5] >= 904 for q in boxes),
        len({q[0] for q in boxes}) != 1,
        any(angle(r["yaw"], rows[0]["yaw"]) > 3 or angle(r["yaw"], r["dir"]) > 8 for r in rows[:3]),
        lost,
        _earlier(trace, len(rows)),
    )


def _extra(trace, clocks, dial):
    """Match one extra native reading before a pre-model exit. One leg only."""
    if not (_series(clocks) and _series(dial) and len(clocks) == len(dial) == len(trace) + 1):
        return None
    for i, (q, v) in enumerate(zip(clocks, dial)):
        if not (
            isinstance(q, dict)
            and _int(q.get("seq"), i, i)
            and _int(q.get("ts"), 0, 10**13)
            and (not i or q["ts"] > clocks[i - 1]["ts"])
            and _int(v, -1, 160)
        ):
            return None
        if i < len(trace):
            r = trace[i]
            if not _int(r.get("ms"), q["ts"], q["ts"]):
                return None
            if r.get("meter") == "ocr" and not _int(r.get("v"), v, v):
                return None
    q = clocks[-1]
    if (
        "inf" in q
        or "pred" in q
        or not (_number(q.get("img"), 0, 10**13) and _number(q.get("dec"), q["img"], 10**13))
    ):
        return None
    return dict(ms=q["ts"], v=dial[-1], meter="ocr")


def _speed(trace, clocks, dial):
    extra = clocks is not None or dial is not None
    if extra:
        q = _extra(trace, clocks, dial)
        if q is None:
            return None
        rows = [*trace[-5:], q]
    else:
        rows = trace[-6:]
    if len(rows) != 6 or not _consecutive(rows):
        return None
    for r in rows[:-1]:
        if not (
            _int(r.get("power"), -1, 1)
            and _int(r.get("steer"), -100, 100)
            and _int(r.get("cmd"), -1100, 1100)
            and r["cmd"] == 1000 * r["power"] + r["steer"]
        ):
            return None
    a, b, c = rows[-3:]
    if (
        any(r["power"] < 0 for r in rows[:3])
        or a["power"] not in (-1, 0)
        or b["power"] != 0
        or any(r.get("meter") != "ocr" or not _int(r.get("v"), 0, 160) for r in (a, b, c))
    ):
        return None
    return SpeedStep(
        (a["power"], b["power"]),
        (a["v"], b["v"], c["v"]),
        (b["ms"] - a["ms"], c["ms"] - b["ms"]),
        extra,
    )


def review_passing(trace, *, status, clocks=None, dial_values=None) -> PassingReview:
    """Review a trace prefix without predicting subsequent travel.

    Omit clocks and dial_values for an ordinary trace. Supply both only for
    one additional, unlogged OCR sample, e.g. an axis guard interrupted the
    callback before the road model. Use decoded rows and dial["v"].tolist()
    from the same uninterrupted run. Missing or contradictory evidence yields
    None for that part without changing the recorded terminal outcome.
    """
    if type(status) is not str or not status:
        status = None
    if (
        not _series(trace)
        or not 1 <= len(trace) <= 1450
        or not all(isinstance(r, dict) for r in trace)
    ):
        return PassingReview(status, None, None, None)
    road = trace[-1].get("road")
    if type(road) is not str or road not in ("watch", "coast", "brake", "wait", "ready", "stop"):
        road = None
    return PassingReview(status, road, _image(trace), _speed(trace, clocks, dial_values))

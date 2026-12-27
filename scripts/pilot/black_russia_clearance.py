"""Foreground QA only. Evaluate an optional, local road detector in screen coordinates.

Distances here are pixel heuristics for the default third-person scooter view.
No hazard classification certifies a free lane. Keep independent navigation and
release checks enabled. No image, capture loop or network connection is stored.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

from .black_russia_radar import Uncertain


def _half_width(bottom):
    return min(186, max(55, round(0.50 * (bottom - 356))))


def _far_weight(bottom):
    return min(1.0, max(0.0, (705 - bottom) / 185))


@dataclass(frozen=True)
class ObjectBox:
    label: int
    score: float
    left: int
    top: int
    right: int
    bottom: int

    @property
    def own(self):
        # The rider covers the centre, below the horizon. A bystander
        # standing behind the rider can overlap x=960 but starts higher.
        return (
            self.label in (0, 3, 1)
            and self.left < 960 < self.right
            and (
                self.top >= (427 if self.label == 0 else 473)
                or self.label == 0
                and self.bottom >= 745
                and self.left < 915
                and self.right > 1005
                and abs(self.left + self.right - 1920) < 66
            )
            and self.bottom >= (615 if self.label == 0 else 688)
            and self.right - self.left <= (254 if self.label == 0 else 440)
            and abs(self.left + self.right - 1920) < 158
        )

    def risk(self, skew=0.0):
        if self.own or self.label not in (0, 1, 2, 3, 5, 6, 7):
            return False
        # A quad seen from behind may score poorly as a truck even while
        # covering the lane. Retain the temporal confirmation in Clearance.
        if (
            self.score >= 0.28
            and self.label in (2, 5, 7)
            and self.top <= 358
            and self.bottom >= 676
            and self.right - self.left >= 405
            and self.left < 946
            and self.right > 974
        ):
            return True
        if self.score < 0.36:
            return False
        if self.bottom < (494 if self.label in (0, 1) else 487):
            return False
        half = _half_width(self.bottom)
        # At a hairpin the camera can lag the scooter by over 40 degrees.
        # Bias only the far corridor. Keep the near field around the rider.
        if (
            self.label in (1, 2, 3, 5, 6, 7)
            and self.bottom >= 700
            and self.score >= 0.50
            and self.right - self.left >= 65
        ):
            return True
        bias = math.copysign(min(313, max(0.0, abs(skew) - 11.0) * 11.0), skew)
        centre = 960 + round(bias * _far_weight(self.bottom))
        return self.right > centre - half and self.left < centre + half


def road_view(frame):
    """Match the 2x2 BGR average of the Android road probe, including its bottom rows."""
    if frame.shape != (1080, 1920, 3) or frame.dtype != np.uint8:
        raise Uncertain("road_frame")
    return cv2.resize(frame[272:912, 416:1504], (544, 320), interpolation=cv2.INTER_AREA)


def stripe_score(gray, box):
    """Match four repeated upward chevrons, not merely a narrow vertical shape."""
    w = box.right - box.left
    h = box.bottom - box.top
    if box.label != 0 or not 11 <= w <= 78 or not 42 <= h <= 220 or not 2.45 <= h / w <= 4.8:
        return 0.0
    x = (box.left + box.right - 832) // 4
    y = (box.top - 272) // 2
    margin = max(4, h // 12)
    if (
        x < w // 2
        or x + w // 2 >= gray.shape[1]
        or y < margin
        or y + h // 2 + margin >= gray.shape[0]
    ):
        return 0.0
    # Compare the centre and the two edges. Each arm slopes down from the centre.
    radius = max(4, round(w * 0.32))
    sub = gray[y - margin : y + h // 2 + margin, x - radius : x + radius + 1]
    if sub.size == 0 or sub.std() < 27:
        return 0.0
    best = 0.0
    for scale in (0.83, 0.92, 1.0, 1.09):
        n = round(h * 0.5 * scale)
        width = max(5, round(0.233 * n))
        if width % 2 == 0:
            width += 1
        if n > len(sub) or width > sub.shape[1]:
            continue
        side = np.abs(np.arange(width, dtype="f") - width // 2)
        stripes = (np.arange(n, dtype="f")[:, None] - 0.98 * side[None, :]) / n
        pat = np.clip(1.7 * np.cos((stripes * 4 - 0.32) * np.pi * 2), -1.0, 1.0)
        pat[stripes < 0] = -1.0
        corr = cv2.matchTemplate(sub.astype("f"), -pat.astype("f"), cv2.TM_CCOEFF_NORMED)
        best = max(best, float(corr.max()))
    return best


STRIPED_POST = 100


def mark_posts(view, boxes):
    """Preserve detections for review. Require another distinct matching post."""
    if sum(b.label == 0 and not b.own for b in boxes) < 2:
        return boxes
    gray = cv2.cvtColor(view, cv2.COLOR_BGR2GRAY)
    matches = [b for b in boxes if b.label == 0 and not b.own and stripe_score(gray, b) >= 0.68]

    def support(b, q):
        height = b.bottom - b.top
        return (
            abs(q.left - b.left) > max(65, 1.3 * height)
            and abs(b.bottom - q.bottom) <= max(14, 0.29 * height)
            and abs(b.top - q.top) < max(12, 0.21 * height)
            and 0.71 < (q.bottom - q.top) / height < 1.4
        )

    return [
        ObjectBox(STRIPED_POST, b.score, b.left, b.top, b.right, b.bottom)
        if b in matches and any(support(b, q) for q in matches)
        else b
        for b in boxes
    ]


def local_model(net, view):
    """Adapt a local, end-to-end NMS ONNX detector. Caller owns the weights."""
    if view.dtype != np.uint8 or view.shape != (320, 544, 3):
        raise Uncertain("road_shape")
    frame = np.full((640, 640, 3), 114, dtype=np.uint8)
    frame[132:508] = cv2.resize(view, (640, 376))
    data = cv2.dnn.blobFromImage(frame, 1 / 255.0, (640, 640), swapRB=True)
    raw = net.run(None, {net.get_inputs()[0].name: data})[0]
    if (
        raw.ndim != 3
        or raw.shape[0] != 1
        or raw.shape[2] != 6
        or len(raw[0]) > 1200
        or not np.isfinite(raw).all()
    ):
        raise Uncertain("model_format")
    found = []
    for x, y, u, v, p, c in raw[0]:
        if p < 0.24 or c not in (0, 1, 2, 3, 5, 6, 7, 9, 11):
            continue
        if not 0 < p <= 1:
            raise Uncertain("model_score")
        a, b, d, e = (
            int(416 + x * 1.7),
            int(272 + (y - 132) * 1.7),
            int(416 + u * 1.7),
            int(272 + (v - 132) * 1.7),
        )
        if d - a >= 10 and e - b >= 12:
            found.append(ObjectBox(int(c), round(float(p), 2), a, b, d, e))
    return mark_posts(view, found)


@dataclass(frozen=True)
class Alert:
    braking: bool = False
    coast: bool = False
    stop: bool = False


class TrafficPause:
    """One bounded stationary check after a confirmed obstruction.

    The caller continues to sample the foreground and keeps both controls
    neutral. An unclear observation never releases a latched obstruction.
    """

    def __init__(self, *, launching=False):
        self.window_ms = 9000 if launching else 3900
        self.started = None
        self.last = None
        self.rest = None
        self.clear = []
        self.finished = False

    def observe(self, ms, boxes, *, speed, xy, heading, skew, coasting=False, crossing=()):
        if self.finished:
            return "stop"
        if (
            (coasting and (speed is not None or self.rest is not None))
            or (not coasting and (speed is None or not 0 <= speed <= 5))
            or not all(math.isfinite(v) for v in (ms, *xy, heading, skew))
            or abs(skew) > 16
            or self.last is not None
            and not 0 < ms - self.last <= 375
        ):
            self.finished = True
            return "stop"
        self.last = ms
        if self.started is None:
            self.started = ms
        expired = ms - self.started >= self.window_ms
        # A passing truck can move out of frame at the last observation.
        # Complete just one uninterrupted clearance sample, never a new wait.
        if expired and (
            self.window_ms != 3900
            or self.rest is None
            or ms - self.started >= self.window_ms + 900
            or (not self.clear and ms - self.started >= self.window_ms + 375)
        ):
            self.finished = True
            return "stop"
        if self.rest is not None:
            previous, direction = self.rest
            if (
                speed != 0
                or math.dist(previous, xy) > 0.65
                or abs((direction - heading + 180) % 360 - 180) > 4
            ):
                self.finished = True
                return "stop"
        if coasting or speed:
            return "wait"
        if self.rest is None:
            self.rest = (tuple(xy), heading)
        if crossing or any(
            b.risk(skew)
            or (
                not b.own
                and b.label in (0, 1, 2, 3, 5, 6, 7)
                and b.score >= 0.3
                and b.bottom >= 476
                and b.right >= 746
                and b.left <= 1174
            )
            for b in boxes
        ):
            self.clear.clear()
            if expired:
                self.finished = True
                return "stop"
        else:
            self.clear.append(ms)
        if len(self.clear) >= 4 and self.clear[-1] - self.clear[0] >= 480:
            self.finished = True
            return "ready"
        return "wait"


class Clearance:
    """Suppress gas on first evidence. Confirm across frames before braking."""

    def __init__(self):
        self.last = None
        self.since = None
        self.last_tick = None
        self.rider = None
        self.rider_count = 0
        self.last_turn = None
        self.last_speed = None
        self.oncoming = None
        self.passing_car = False

    def _rider(self, box, skew):
        """Continue an established rider track while the camera trails a turn."""
        old = self.rider
        if not (old and box.label == 0 and box.score >= 0.55 and 26 <= abs(skew) <= 73):
            return False
        return (
            254 < box.right - box.left <= 327
            and abs(box.left + box.right - 1920) <= 68
            and 425 <= box.top <= 518
            and 707 <= box.bottom <= 850
            and abs(box.left - old.left) <= 55
            and abs(box.right - old.right) <= 55
            and abs(box.top - old.top) <= 38
            and abs(box.bottom - old.bottom) <= 60
        )

    @staticmethod
    def _distant_flank(box, old, skew, last_skew, speed):
        """Track an exposed far truck edge during a sharp low-speed turn.

        The coarse camera bias saturates at 313 pixels. Check a short
        perspective ray in the direction of travel before latching a brake.
        Even accepted observations stay at neutral until fully clear.
        """
        if (
            speed is None
            or not 1 <= speed <= 18
            or not 38 <= abs(last_skew) <= 68
            or abs(skew) > 72
        ):
            return False
        side = 1 if last_skew > 0 else -1
        if not -3 <= (skew - last_skew) * side <= 14:
            return False

        def inside(b):
            return b.left - 960 if side > 0 else 960 - b.right

        for obs in (old, box):
            if (
                obs.label not in (5, 7)
                or obs.score < 0.57
                or obs.top > 320
                or not 485 <= obs.bottom <= 532
                or inside(obs) < 116
                or obs.right - obs.left > 260
            ):
                return False
        if not (
            -96 <= inside(box) - inside(old) <= -14
            and abs(box.bottom - old.bottom) <= 10
            and abs(box.top - old.top) <= 12
        ):
            return False
        # The far edge must also be visible in the new view.
        if box.right >= 1499 if side > 0 else box.left <= 420:
            return False
        delta = math.radians(abs(skew))
        ray = 1030 * 8.0 * math.sin(delta) / (5.0 + 8.0 * math.cos(delta))
        edge = box.right - 960 if side > 0 else 960 - box.left
        return ray - edge >= 100

    @staticmethod
    def _passing(box, old, skew):
        """Require two views moving outward, neither crossing the centre."""
        if abs(skew) > 12 or box.label not in (2, 5, 7) or old.label != box.label:
            return False
        if abs(box.bottom - old.bottom) > 180 or abs(box.top - old.top) > 165:
            return False
        if box.left > old.right + 80 or old.left > box.right + 80:
            return False
        side = 1 if box.left > 960 else -1

        def gap(q):
            return q.left - 960 if side > 0 else 960 - q.right

        # A clipped flank moving toward either edge is not a blocked lane.
        # Hold off acceleration for this observation, retaining the next check.
        return (
            gap(old) >= max(40, 0.22 * (old.bottom - 356))
            and gap(box) >= max(56, 0.31 * (box.bottom - 356))
            and gap(box) - gap(old) >= 14
            and side * ((box.left + box.right) - (old.left + old.right)) >= 24
        )

    def _opening_flank(self, ms, boxes, raw, speed, skew, turn, crossing):
        """Track an approaching car whose inner edge keeps moving outwards.

        Include one view before it reaches the risk band. A growing box can
        shift its centre outwards even when its inner edge is cutting in.
        Require two successive increases in the gap on a steady course.
        """
        previous, self.oncoming = self.oncoming, None
        if (
            self.since is not None
            or crossing
            or speed is None
            or not 8 <= speed <= 34
            or not 2 <= abs(skew) <= 8
        ):
            return False
        near = [
            b
            for b in boxes
            if not b.own
            and b.label in (0, 1, 2, 3, 5, 6, 7)
            and b.score >= 0.36
            and b.bottom >= 460
        ]
        if len(near) != 1 or (raw and raw != near):
            return False
        box = near[0]
        # A positive camera offset puts travel to screen right. A positive
        # requested turn goes left. Both must point away from this car.
        side = -1 if skew > 0 else 1

        def gap(b):
            return b.left - 960 if side > 0 else 960 - b.right

        height = box.bottom - box.top
        if (
            box.label != 2
            or box.score < 0.50
            or not 0.5 <= side * turn <= 7
            or gap(box) <= 0
            or not 0.65 * height <= box.right - box.left <= 2.2 * height
        ):
            return False
        self.oncoming = (ms, box, skew, False)
        if previous is None:
            return False
        t, old, angle, opening = previous
        if not (
            ms - t <= 180
            and abs(skew - angle) <= 2
            and gap(old) > 0
            and gap(box) - gap(old) >= 12
            and box.left < old.right
            and box.right > old.left
            and abs(box.top - old.top) <= 48
            and box.bottom - old.bottom >= 8
            and box.right - box.left >= old.right - old.left + 8
            and box.bottom - box.top > old.bottom - old.top
        ):
            return False
        self.oncoming = (ms, box, skew, True)
        # Only a corroborated track can use the small camera correction.
        # Taper it to zero near the rider, including a fast exit at the crop.
        return (
            opening
            and min(box.score, old.score) >= 0.65
            and all(
                gap(b) + 11 * abs(a) * _far_weight(b.bottom) >= _half_width(b.bottom) + 6
                for b, a in ((old, angle), (box, skew))
            )
        )

    @staticmethod
    def _edge_only(box, old, skew, last_skew):
        """A cropped flank can be near the camera without occupying the lane."""
        if (
            box.label != 2
            or old.label != 2
            or abs(skew) > 6
            or abs(last_skew) > 6
            or abs(skew - last_skew) > 3
        ):
            return False
        left = box.right < 960
        for obs in (box, old):
            clipped = obs.left <= 420 if left else obs.right >= 1499
            gap = 960 - obs.right if left else obs.left - 960
            if (
                not clipped
                or gap < 208
                or obs.score < 0.55
                or obs.bottom < 700
                or obs.right - obs.left < 65
            ):
                return False
        return True

    def _turning_away(self, box, old, skew, turn):
        """Continue steering past an adjacent car while the pedals are neutral.

        Screen right is a positive gap, but a left turn is a positive angle.
        Demand two successive turns away, a stable inner edge and an increasing
        outer edge. This does not exempt traffic moving into the rider's path.
        """
        if self.last_turn is None or box.label != 2 or old.label != 2:
            return False
        side = 1 if box.left > 960 else -1
        last_skew, last_turn = self.last_turn
        for obs, angle, steer in ((box, skew, turn), (old, last_skew, last_turn)):
            if not (
                abs(angle) <= 14
                and 10 <= steer * side <= 25
                and (steer - angle) * side >= 2.0
                and obs.score >= 0.65
                and 492 <= obs.bottom <= 650
                and obs.right - obs.left >= 140
            ):
                return False

        def gap(q):
            return q.left - 960 if side > 0 else 960 - q.right

        return (
            min(gap(old), gap(box)) >= 64
            and -8 <= gap(box) - gap(old) <= 40
            and 12 <= side * ((box.left + box.right) - (old.left + old.right)) <= 150
            and abs(box.bottom - old.bottom) <= 60
            and abs(box.top - old.top) <= 45
        )

    @staticmethod
    def _leaving_pair(previous, current, speed, skew, last_skew):
        """A bike and its rider must both shrink and stay on the same flank.

        A vehicle passing the scooter from behind can move *towards* the
        vanishing point while opening the gap. A person alone, a crossing,
        or another obstacle must never inherit this evidence.
        """
        if (
            speed is None
            or not 8 <= speed <= 43
            or len(previous) != 2
            or len(current) != 2
            or max(abs(skew), abs(last_skew)) > 8
            or abs(skew - last_skew) > 3
        ):
            return False

        def pair(boxes):
            human, bike = sorted(boxes, key=lambda box: box.label)
            if (
                human.label != 0
                or bike.label != 3
                or min(human.score, bike.score) < 0.42
                or abs(human.left + human.right - bike.left - bike.right) > 80
                or not human.top + 60 <= bike.top < human.bottom < bike.bottom
                or human.bottom - bike.top < 24
            ):
                return None
            return human, bike

        past, now = pair(previous), pair(current)
        if not past or not now:
            return False
        side = -1 if past[1].right < 960 else 1

        def gap(box):
            return 960 - box.right if side == -1 else box.left - 960

        return all(
            gap(a) >= 80
            and gap(b) >= 32
            and 0 < gap(a) - gap(b) < 160
            and b.right - b.left <= 0.79 * (a.right - a.left)
            and b.bottom - b.top <= 0.84 * (a.bottom - a.top)
            and b.bottom <= a.bottom - 60
            and abs(b.top - a.top) < 100
            for a, b in zip(past, now)
        )

    def update(self, ms, boxes, speed, *, skew=0.0, turn=0.0, crossing=(), bend_hold=False):
        if not math.isfinite(skew) or abs(skew) > 180 or not math.isfinite(turn) or abs(turn) > 180:
            raise Uncertain("road_skew")
        if (
            not math.isfinite(ms)
            or self.last_tick is not None
            and not 0 < ms - self.last_tick <= 375
        ):
            raise Uncertain("road_age")
        if self.last_tick is not None and ms - self.last_tick > 285:
            self.rider = None
            self.rider_count = 0
        # At most one absent digit may continue an already-neutral flank
        # observation. It is not a new speed sample or a throttle command.
        flank_speed = speed
        if speed is None and self.last_tick is not None and ms - self.last_tick <= 165:
            flank_speed = self.last_speed
        self.last_speed = speed
        self.last_tick = ms
        riders = [b for b in boxes if b.label == 0 and b.own and b.score >= 0.55]
        wide = [b for b in boxes if self.rider_count >= 2 and self._rider(b, skew)]
        tracked = None if riders or len(wide) != 1 else wide[0]
        self.rider = riders[0] if len(riders) == 1 else tracked
        self.rider_count = self.rider_count + 1 if self.rider else 0
        raw = [b for b in boxes if b is not tracked and (b.risk(skew) or b in crossing)]
        recent = self.last[1] if self.last and ms - self.last[0] <= 285 else ()
        flags = [
            b
            for b in raw
            if b in crossing
            or not any(
                self._passing(b, old, skew)
                or (
                    len(recent) == 1
                    and len(raw) == 1
                    and self.last_turn is not None
                    and self._distant_flank(b, old, skew, self.last_turn[0], flank_speed)
                )
                or (
                    len(recent) == 1
                    and len(raw) == 1
                    and self.last_turn is not None
                    and abs(turn) <= 7
                    and abs(self.last_turn[1]) <= 7
                    and self._edge_only(b, old, skew, self.last_turn[0])
                )
                or (len(recent) == 1 and len(raw) == 1 and self._turning_away(b, old, skew, turn))
                for old in recent
            )
        ]
        # If the tighter check prevented a brake, keep requiring it for
        # this pass. Don't fall back to a two-frame exception on lost speed,
        # a changed heading or an ambiguous association.
        following, self.passing_car = self.passing_car, False
        if following:
            flags = raw
        opening = self._opening_flank(ms, boxes, raw, speed, skew, turn, crossing)
        exiting = (
            self.since is None
            and not crossing
            and self.last_turn is not None
            and self._leaving_pair(recent, raw, speed, skew, self.last_turn[0])
        )
        self.last_turn = (skew, turn)
        if exiting:
            # Remain neutral, invalidate this receding pair as brake evidence.
            # Any new obstacle starts its own two-frame check on the next tick.
            self.last = None
            return Alert(coast=True)
        if self.since is None and (not flags or opening):
            self.passing_car = opening and bool(flags)
            self.last = (ms, raw) if raw else None
            return Alert(coast=bool(raw) or following)
        if self.since is None:
            if (
                self.last is None
                or ms - self.last[0] > 285
                or not any(
                    abs((b.left + b.right) - (q.left + q.right)) < 520
                    and b.left <= q.right + 92
                    and q.left <= b.right + 92
                    and (b.label == 0) == (q.label == 0)
                    for b in flags
                    for q in self.last[1]
                )
            ):
                self.last = (ms, flags)
                return Alert(coast=True)
            if (
                bend_hold is True
                and not crossing
                and len(raw) == 1
                and raw[0].label == 0
                and speed is not None
                and 3 <= speed <= 12
                and self.last is not None
                and 0 < ms - self.last[0] <= 230
            ):
                # Keep the last observation intact as brake evidence on the next tick.
                self.last = (ms, raw)
                return Alert(coast=True)
            self.since = ms
        if speed is None or not 6 <= speed < 42 or ms - self.since >= 850:
            return Alert(stop=True, coast=True)
        return Alert(braking=True, coast=True)

"""Short visual feedback trials on a pre-inspected pedestrian test area, build 1641.

This is an operator-requested test, not a route planner. It only acts while the
HUD is unambiguous. A physical joystick command is a single, time-limited input.
All positions are observations, never a simulation of the intended motion.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

from .black_russia_radar import Uncertain, mini_angle, register, tile, wrap


@dataclass(frozen=True)
class Bounds:
    west: float
    east: float
    south: float
    north: float

    def inside(self, p):
        return len(p) == 2 and self.west < p[0] < self.east and self.south < p[1] < self.north


def verify_plan(goals, box):
    if not (
        1 <= len(goals) <= 6 and 0 < box.east - box.west <= 35 and 0 < box.north - box.south <= 35
    ):
        raise Uncertain("unbounded_test")
    if not all(box.inside(p) for p in goals):
        raise Uncertain("goal_outside_area")
    if any(not 2.7 <= math.dist(a, b) <= 9 for a, b in zip(goals, goals[1:], strict=False)):
        raise Uncertain("unsafe_spacing")


def aim(xy, goal, yaw):
    dx = goal[0] - xy[0]
    dy = goal[1] - xy[1]
    return wrap(math.degrees(math.atan2(dy, dx)) - yaw)


def stick(distance, delta, *, speed=3.46):
    if not 1.25 <= distance <= 9 or not abs(delta) <= 19 or not 2.8 <= speed <= 4.7:
        raise Uncertain("move_outside_model")
    dx = round(-math.sin(math.radians(delta)) * 184)
    dy = round(-math.cos(math.radians(delta)) * 184)
    return dx, dy, max(440, min(1850, round((distance - 0.18) * 1000 / speed)))


def tracked_motion(a, b, pos, yaw, ms):
    motion = register(a, b, 0, 36)
    predicted, next_yaw = motion.apply(pos, yaw, pixels_per_meter=1.08)
    length = math.dist(pos, predicted)
    if length > ms * 0.0065 + 1.0:
        raise Uncertain("impossible_displacement")
    if length < 0.52:
        raise Uncertain("no_motion")
    backward = register(b, a, -motion.angle, 10)
    p0, y0 = backward.apply(predicted, next_yaw, pixels_per_meter=1.08)
    if math.dist(p0, pos) > 1.1 or abs(wrap(y0 - yaw)) > 2.6:
        raise Uncertain("inconsistent_registration")
    return predicted, next_yaw, motion


def turn(sensor, delta, roi, yaw):
    start_angle = mini_angle(roi)
    pixels = round(min(536, max(-536, -delta / 0.283)))
    fresh = tile(sensor.turn(pixels))
    by_arrow = wrap(mini_angle(fresh) - start_angle)
    if abs(wrap(by_arrow - pixels * 0.283)) > 40:
        raise Uncertain("unexpected_rotation")
    shift = register(roi, fresh, by_arrow, 21)
    if abs(wrap(shift.angle - by_arrow)) > 8 or math.hypot(*shift.translation) > 2.6:
        raise Uncertain("turn_not_stationary")
    # Camera-only swipe: the player did not walk. Do not accumulate the
    # subpixel drift caused by a slightly different centre of rotation.
    return fresh, wrap(yaw - shift.angle)


def feedback(sensor, goals, box, *, clock=time.monotonic, atlas=None):
    """Two absolute fixes plus measured motion, optionally anchored after each input."""
    speed = 3.46
    verify_plan(goals, box)
    start = clock()
    steps = 0
    distance = 0.0
    log = {"targets": goals, "trace": [], "observed": 0, "outcome": "incomplete"}

    def check_time():
        if clock() - start >= 90:
            raise Uncertain("time_limit")

    try:
        pos, angle, image = sensor.fix()
        log["origin"] = pos
        roi = tile(image)
        yaw = wrap(angle - mini_angle(roi) + 90)
        if not box.inside(pos):
            raise Uncertain("origin_outside_area")
        for idx, goal in enumerate(goals):
            previous = None
            for n in range(4):
                check_time()
                if not box.inside(pos):
                    raise Uncertain("outside_area")
                gap = math.dist(pos, goal)
                item = {
                    "leg": idx + 1,
                    "xy": list(pos),
                    "gap": round(gap, 3),
                    "at_s": round(clock() - start, 3),
                }
                log["trace"].append(item)
                if gap < (1.25 if atlas is not None else 1.75):
                    log["observed"] += 1
                    break
                if previous is not None and previous - gap < 0.32:
                    raise Uncertain("no_progress")
                if gap > 9 or steps >= 10 or n == 3 or distance > 34:
                    raise Uncertain("leg_budget")
                previous = gap
                for _ in range(3):
                    delta = aim(pos, goal, yaw)
                    if abs(delta) < 12:
                        break
                    check_time()
                    roi, yaw = turn(sensor, delta, roi, yaw)
                delta = aim(pos, goal, yaw)
                dx, dy, ms = stick(gap, delta, speed=speed)
                check_time()
                item["input"] = [dx, dy, ms]
                item["camera"] = round(yaw, 2)
                image = sensor.step(dx, dy, ms)
                fresh = tile(image)
                steps += 1
                xy, yaw, motion = tracked_motion(roi, fresh, pos, yaw, ms)
                if atlas is not None:
                    fix = atlas.local_fix(image, xy, yaw)
                    item["correction_m"] = round(math.dist(fix.xy, xy), 3)
                    item["site_score"] = round(fix.score, 3)
                    xy, yaw = fix.xy, fix.yaw
                moved = math.dist(xy, pos)
                if moved < 0.45 or moved > ms * 0.0065 + 1:
                    raise Uncertain("unexpected_step")
                if ms >= 900:
                    speed = 0.65 * speed + 0.35 * min(4.7, max(2.8, moved * 1000 / ms))
                distance += moved
                item["match"] = round(motion.score, 3)
                item["margin"] = round(motion.separation, 3)
                pos = xy
                roi = fresh
        check_time()
        final, _, _ = sensor.fix()
        log["final"] = final
        log["finish_m"] = round(math.dist(final, goals[-1]), 3)
        log["drift_m"] = round(math.dist(final, pos), 3)
        log["outcome"] = (
            "verified_end"
            if (box.inside(final) and log["finish_m"] <= 2 and log["drift_m"] <= 2)
            else "end_mismatch"
        )
    except Uncertain as exc:
        log["outcome"] = str(exc)
    log["elapsed_s"] = round(clock() - start, 3)
    log["inputs"] = steps
    log["length_m"] = round(distance, 3)
    return log

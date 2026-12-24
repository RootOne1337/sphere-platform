"""Bounded pedestrian course on an inspected polyline. All feedback is visual.

No sleep-based pattern playback, position injection, login or background work.
The caller supplies the path in world metres and a foreground-checked Session.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import numpy as np

from .black_russia_flow import Halt
from .black_russia_radar import Uncertain, mini_angle, tile, wrap
from .black_russia_walk import aim


@dataclass(frozen=True)
class Projection:
    along: float
    lateral: float


class Course:
    def __init__(self, vertices, *, vehicle=False):
        if type(vehicle) is not bool:
            raise Uncertain("invalid_profile")
        p = np.asarray(vertices, dtype=np.float64)
        if (
            p.ndim != 2
            or p.shape[1] != 2
            or not (2 <= len(p) <= 2048)
            or not np.isfinite(p).all()
            or abs(p).max() > 3500
        ):
            raise Uncertain("invalid_polyline")
        p = p[np.r_[True, np.linalg.norm(np.diff(p, axis=0), axis=1) > 0.0001]]
        self.start = p[:-1]
        self.delta = np.diff(p, axis=0)
        self.lengths = np.linalg.norm(self.delta, axis=1)
        self.s = np.r_[0.0, np.cumsum(self.lengths)]
        self.points = p
        self.length = float(self.s[-1])
        maximum = 1050 if vehicle else 450
        if not (4 <= self.length <= maximum) or not np.all(
            (self.lengths > 0) & (self.lengths <= 45)
        ):
            raise Uncertain("polyline_budget")

    def at(self, distance):
        d = np.clip(distance, 0.0, self.length)
        return np.array([np.interp(d, self.s, self.points[:, i]) for i in [0, 1]])

    def project(self, xy, prev, reach):
        """Limit progress to a physical window. A crossing must not skip the return leg."""
        if not (
            math.isfinite(prev)
            and 0 <= prev <= self.length
            and 0 < reach <= 25
            and len(xy) == 2
            and np.isfinite(xy).all()
        ):
            raise Uncertain("bad_progress")
        frac = np.sum((np.asarray(xy) - self.start) * self.delta, axis=1) / (self.lengths**2)
        where = self.s[:-1] + np.clip(frac, 0.0, 1.0) * self.lengths
        err = np.linalg.norm(
            self.start + np.clip(frac, 0.0, 1.0)[:, None] * self.delta - xy, axis=1
        )
        err[(where < prev - 3) | (where > prev + reach)] = np.inf
        index = int(np.argmin(err))
        if err[index] > 4.2:
            raise Uncertain("outside_corridor")
        return Projection(float(where[index]), float(err[index]))

    def look(self, at):
        # Limit the maximum chord deviation over the path ahead. Use shorter
        # strides on curves and do not cut through a building at a right angle.
        begin = self.at(at)
        remaining = self.length - at
        for distance in (12.0, 10.0, 8.0, 6.0, 4.5):
            n = min(distance, remaining)
            end = self.at(at + n)
            mid = self.points[(self.s > at) & (self.s < at + n)]
            if not len(mid):
                return end
            chord = end - begin
            t = np.clip((mid - begin) @ chord / (chord @ chord + 1.0e-9), 0.0, 1.0)
            if np.linalg.norm(begin + t[:, None] * chord - mid, axis=1).max() <= 0.80:
                return end
        return self.at(at + 3.3)


def stride(distance, delta):
    if not (1.3 <= distance <= 17 and abs(delta) <= 41):
        raise Uncertain("unsafe_stride")
    step = min(distance, 11.5 if abs(delta) < 9 else 8.5 if abs(delta) < 20 else 6.4)
    ms = max(440, min(3260, round((step - 0.1) * 1000 / 3.50)))
    # On a sustained diagonal the game rotates the camera toward the stick.
    gain = float(np.interp(ms, [500, 1100, 1800, 2750], [0.96, 0.79, 0.64, 0.56]))
    theta = math.radians(delta * gain)
    return round(-184 * math.sin(theta)), round(-184 * math.cos(theta)), ms


def run_course(session, vertices, *, emit=None, clock=time.monotonic, pause=time.sleep):
    route = Course(vertices)
    started = clock()
    trace = []
    stats = dict(
        status="incomplete",
        route_m=round(route.length, 3),
        trace=trace,
        steps=0,
        turns=0,
        rechecks=0,
    )

    def budget():
        if clock() - started > 345 or stats["steps"] >= 70 or stats["turns"] >= 26:
            raise Uncertain("run_limit")

    def turn(pixels):
        if not 1 <= abs(pixels) <= 536:
            raise Uncertain("bad_turn")
        budget()
        x = 1180 if pixels > 0 else 1440
        session.swipe(x, 510, x + pixels, 510, max(260, round(abs(pixels) * 1.12)))
        stats["turns"] += 1
        pause(0.37)

    def observe():
        image = session.hud()
        fix = session.atlas.global_fix(image, engine=session.engine)
        return np.asarray(fix.xy), fix.yaw, fix.score, fix.margin

    def read():
        try:
            return observe()
        except Uncertain as e:
            if str(e) not in {
                "ambiguous_site",
                "low_structural_support",
                "crowded_coarse_matches",
                "texture_contradiction",
                "too_little_map",
                "unobservable_axis",
            }:
                raise
            if stats["rechecks"] >= 5:
                raise Uncertain("recheck_limit") from e
            image = session.hud()
            mini_angle(tile(image))
            turn(94)
            stats["rechecks"] += 1
            return observe()

    def save(xy, yaw, score, margin, progress):
        row = dict(
            xy=[round(float(v), 3) for v in xy],
            yaw=round(yaw, 2),
            score=round(score, 3),
            margin=round(margin, 3),
            along=round(progress.along, 3),
            lateral=round(progress.lateral, 3),
            at=round(clock() - started, 3),
        )
        trace.append(row)
        if emit:
            emit(row)

    try:
        xy = np.asarray(session.fix()[0])
        last = session.fixes[-1]
        yaw = last["yaw"]
        if math.dist(xy, route.points[0]) > 3.0:
            raise Uncertain("start_mismatch")
        p = route.project(xy, 0.0, 6.0)
        save(xy, yaw, last["score"], last["margin"], p)
        rotations = 0
        while True:
            budget()
            if route.length - p.along <= 2.25 and math.dist(xy, route.points[-1]) <= 1.65:
                final = np.asarray(session.fix()[0])
                stats.update(
                    final=final.tolist(), finish_m=round(math.dist(final, route.points[-1]), 3)
                )
                if math.dist(final, xy) > 1.45 or stats["finish_m"] > 1.8:
                    raise Uncertain("end_mismatch")
                stats["status"] = "arrived"
                break
            target = route.look(p.along)
            delta = aim(xy, target, yaw)
            oldrow = trace[-1]
            if abs(delta) > 39:
                if rotations >= 2:
                    raise Uncertain("turn_not_converging")
                pixels = round(np.clip(-delta / 0.283, -536, 536))
                oldrow["turn"] = pixels
                turn(pixels)
                rotations += 1
                nx, nyaw, score, margin = read()
                if math.dist(xy, nx) > 2.35 or abs(wrap(nyaw - yaw + pixels * 0.283)) > 50:
                    raise Uncertain("rotation_disagreement")
                progress = route.project(nx, p.along, 3.0)
            else:
                dx, dy, ms = stride(math.dist(xy, target), delta)
                budget()
                oldrow["stick"] = [dx, dy, ms]
                session.swipe(296, 850, 296 + dx, 850 + dy, ms)
                stats["steps"] += 1
                pause(0.28)
                nx, nyaw, score, margin = read()
                moved = math.dist(nx, xy)
                if moved > ms * 0.0058 + 1.5:
                    raise Uncertain("impossible_step")
                progress = route.project(nx, p.along, min(25, 1.42 * moved + 3))
                if moved < 0.45 or (
                    progress.along - p.along < 0.45 and p.lateral - progress.lateral < 0.7
                ):
                    raise Uncertain("no_progress")
                rotations = 0
            xy, yaw, p = nx, nyaw, progress
            save(xy, yaw, score, margin, p)
    except (Halt, Uncertain) as exc:
        stats["status"] = str(exc)
    stats["elapsed_s"] = round(clock() - started, 3)
    return stats

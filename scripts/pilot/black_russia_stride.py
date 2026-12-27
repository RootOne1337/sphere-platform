"""An explicitly started, bounded trial on a reviewed sidewalk.

The controller receives a radar crop and a column profile. There is no chat, command,
account, AFK handler or application launcher in this module.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import numpy as np

from .black_russia_course import Course
from .black_russia_field import offset, register
from .black_russia_pickup import ARRIVALS, confirm_arrival
from .black_russia_posts import Warnings, edges
from .black_russia_radar import Uncertain, tile, wrap
from .black_russia_session import adb_prefix
from .black_russia_sky_fit import sky_fit
from .black_russia_transport import PROBE, STOP, sample
from .black_russia_walk import aim


@dataclass(frozen=True)
class Anchor:
    xy: tuple[float, float]
    yaw: float


def first_lock(session):
    pair = []
    for _ in range(2):
        image = session.hud()
        fix = session.atlas.global_fix(image, engine=session.engine)
        dx, dy = offset(fix.yaw)
        approx = (float(fix.xy[0] + dx), float(fix.xy[1] + dy))
        p = register(tile(image), session.atlas.raster, approx, fix.yaw, acquire=True)
        if math.dist(p.xy, approx) > 2.5 or abs(wrap(fix.yaw - p.yaw)) > 3:
            raise Uncertain("global_local_disagreement")
        pair.append(p)
    if math.dist(pair[0].xy, pair[1].xy) > 0.75 or abs(wrap(pair[0].yaw - pair[1].yaw)) > 1.45:
        raise Uncertain("moving_start")
    return Anchor(pair[-1].xy, pair[-1].yaw)


def motion_status(rows):
    """Classify a motion failure from trusted observations, never a missing image."""
    now = rows[-1]
    recent = [q for q in rows if now["ms"] - q["ms"] <= 2100]
    start = recent[0]
    if now["ms"] - start["ms"] < 1600:
        return None
    gain = now["s"] - start["s"]
    if gain < -1.0:
        return "reverse_progress"
    if gain < 1.10:
        if math.hypot(now["x"] - start["x"], now["y"] - start["y"]) < 0.92:
            return "no_displacement"
        if start["off"] - now["off"] < 0.65:
            return "no_route_progress"
    return None


class Driver:
    def __init__(self, raster, route, anchor, *, probe=False):
        self.map = raster
        self.route = Course(route)
        self.anchor = anchor
        if not (math.isfinite(anchor.yaw) and math.dist(anchor.xy, self.route.points[0]) <= 2.0):
            raise Uncertain("wrong_start")
        self.pose = anchor
        self.probe = probe
        self.rows = []
        self.gaps = []
        self.last = None
        self.status = "watching"
        self.sequence = 0
        self.timestamp = -1
        self.scene = Warnings()
        self.risk = 0
        self.events = []

    def stop(self, reason):
        self.status = reason
        return STOP

    def _sky_step(self, seq, ms, roi):
        """One short, observed step. Require a new ordinary fix immediately after."""
        if self.risk or self.probe or self.last is None or len(self.rows) < 5:
            return None
        a, b = self.rows[-2:]
        dt = ms - b["ms"]
        if not (
            a["seq"] == seq - 2
            and b["seq"] == seq - 1
            and all(
                "source" not in q and q["fine"] >= 0.62 and q["score"] >= 0.47 and q["off"] <= 0.40
                for q in (a, b)
            )
            and 100 <= b["ms"] - a["ms"] <= 370
            and 110 <= dt <= 265
            and abs(self.last) <= 850
            and 0.25 <= b["s"] - a["s"] <= 1.65
            and self.route.length - b["s"] >= 4.5
            and not (self.events and self.events[-1][0] >= seq - 1)
        ):
            return None

        try:
            p = sky_fit(roi, self.map, self.pose.xy, self.pose.yaw)
            proj = self.route.project(p.xy, b["s"], 2.0)
        except Uncertain:
            return None
        # The field registration may accept another plausible town block.
        # Check travel towards the next reviewed metre, not just distance.
        advance = proj.along - b["s"]
        if not (
            not p.broad
            and p.luma >= 0.89
            and p.detail >= 0.87
            and abs(wrap(p.yaw - self.pose.yaw)) <= 1.55
            and proj.lateral <= 0.42
            and 0.18 <= advance <= min(1.40, 0.22 + 0.0057 * dt)
            and math.dist(p.xy, self.pose.xy) <= 1.40
            and abs(aim(self.pose.xy, p.xy, self.pose.yaw)) <= 22
            and abs(aim(p.xy, self.route.at(proj.along + 1.8), p.yaw)) <= 10
            and abs(aim(p.xy, self.route.at(proj.along + 4.8), p.yaw)) <= 21
        ):
            return None
        return p

    def __call__(self, seq, ms, roi, profile):
        if self.status not in ("watching", "driving"):
            return STOP
        if seq != self.sequence or ms <= self.timestamp or (seq and ms - self.timestamp > 720):
            return self.stop("stale_frame")
        self.sequence += 1
        self.timestamp = ms
        objects = edges(profile)
        self.risk = self.scene.step(ms, objects)
        if self.risk:
            self.events.append([seq, ms, self.risk])
        if self.risk >= 2:
            return self.stop("approaching_upright")
        recovered = False
        try:
            p = register(roi, self.map, self.pose.xy, self.pose.yaw, acquire=self.last is None)
        except Uncertain as err:
            if self.rows and self.rows[-1].get("source") == "sky":
                self.gaps.append([seq, ms, str(err)])
                return self.stop("lost_radar")
            p = self._sky_step(seq, ms, roi) if str(err) == "weak_registration" else None
            if p is None:
                self.gaps.append([seq, ms, str(err)])
                # A single transient occlusion is allowed only on a stable straight.
                if (
                    not self.risk
                    and self.last is not None
                    and (
                        abs(self.last) < 400
                        or (
                            str(err) in ("too_little_map", "little_detail")
                            and abs(self.last) <= 800
                            and self.rows[-1]["fine"] >= 0.78
                            and self.rows[-1]["score"] >= 0.74
                            and self.rows[-1]["off"] <= 0.25
                            and ms - self.rows[-1]["ms"] <= 245
                        )
                    )
                    and self.rows[-1]["off"] < 0.55
                    and self.route.length - self.rows[-1]["s"] > 9.0
                    and self.rows[-1]["seq"] == seq - 1
                    and ms - self.rows[-1]["ms"] < 420
                ):
                    return self.last, 170
                return self.stop("lost_radar")
            recovered = True
        try:
            command = self.control(seq, ms, p, sky_step=recovered)
            if recovered and self.rows[-1]["seq"] == seq:
                row = self.rows[-1]
                row["source"] = "sky"
                if command != STOP:
                    row["period"] = 180
                    command = self.last, 180
            return command
        except Uncertain as err:
            return self.stop(str(err))

    def control(self, seq, ms, p, *, sky_step=False):
        dt = ms - self.rows[-1]["ms"] if self.rows else 0
        moved = math.dist(self.pose.xy, p.xy)
        if not np.isfinite([*p.xy, p.yaw, p.detail, p.luma]).all():
            return self.stop("invalid_pose")
        if self.last is None:
            if math.dist(p.xy, self.anchor.xy) > 1.65 or abs(wrap(p.yaw - self.anchor.yaw)) > 5:
                return self.stop("start_disagreement")
            if self.rows and moved > 0.77:
                return self.stop("moving_start")
        elif moved > min(4.05, 1.08 + dt * 0.0059) or abs(wrap(self.pose.yaw - p.yaw)) > 6:
            return self.stop("jump")
        prev = self.rows[-1]["s"] if self.rows else 0.0
        proj = self.route.project(p.xy, prev, min(7.0, max(3.0, moved + 1.6)))
        if proj.lateral > 2.25:
            return self.stop("outside_corridor")
        self.pose = p
        left = self.route.length - proj.along
        r = dict(
            seq=seq,
            ms=ms,
            x=round(p.xy[0], 3),
            y=round(p.xy[1], 3),
            yaw=round(p.yaw, 3),
            s=round(proj.along, 3),
            off=round(proj.lateral, 3),
            score=round(p.luma, 3),
            fine=round(p.detail, 3),
        )
        self.rows.append(r)
        if self.probe:
            return PROBE if seq < 4 else self.stop("probe_only")
        if seq < 2:
            return PROBE
        if left <= 1.56:
            return self.stop("braking" if proj.lateral < 1.3 else "stop_lateral")
        problem = motion_status(self.rows)
        if problem:
            return self.stop(problem)
        pt = self.route.at(proj.along)
        near = self.route.at(proj.along + 5)
        far = self.route.at(proj.along + 13)
        curve = abs(aim(pt, far, aim(pt, near, 0)))
        look = 4.8 if self.risk or curve > 1.3 or proj.lateral > 0.45 else 9.0
        # Only one metre of travel is expected before the next observation.
        # Avoid steering towards the other side of a bend on a secondary fit.
        target = self.route.at(proj.along + (1.8 if sky_step else look))
        change = aim(p.xy, target, p.yaw)
        if abs(change) > 29:
            return self.stop("turn_too_sharp")
        requested = int(round(100 * np.clip(0.9 * change, -21.0, 21.0)))
        if self.last is not None:
            requested = max(self.last - 360, min(requested, self.last + 360))
        if self.last is None and abs(requested) > 1400:
            return self.stop("initial_heading")
        period = (
            180
            if (
                self.risk
                or seq < 9
                or proj.lateral > 0.41
                or left < 7.5
                or curve > 1.3
                or abs(change) > 3.8
                or p.detail < 0.65
                or p.luma < 0.69
            )
            else 335
        )
        self.last = requested
        self.status = "driving"
        r["cmd"] = requested
        r["period"] = period
        return requested, period

    def report(self):
        return dict(
            status=self.status,
            length=round(self.route.length, 3),
            trace=self.rows,
            missing=self.gaps,
            scene=self.events,
        )


def check_finish(driver, session):
    """Finish only after two new stable observations after release and coast-down."""
    here = driver.pose
    time.sleep(0.62)
    for i in range(2):
        p = register(tile(session.hud()), driver.map, here.xy, here.yaw, acquire=True)
        if math.dist(here.xy, p.xy) > (2.7 if not i else 0.55):
            raise Uncertain("not_stopped")
        here = p
    return here.xy, math.dist(here.xy, driver.route.points[-1])


def trial(session, adb, serial, route, *, execute=False, anchor=None, limit=110, arrival=None):
    if arrival is not None and arrival not in ARRIVALS:
        raise ValueError("unsupported_arrival")
    if list(session.game.adb) != adb_prefix(adb, serial):
        raise Uncertain("wrong_device")
    session.hud()
    driver = Driver(session.atlas.raster, route, anchor or first_lock(session), probe=not execute)
    stats = sample(adb, serial, session.game.guard, driver, walk=execute, maxsec=limit)
    result = driver.report()
    result["test"] = stats
    observed = []

    def observe():
        state = session.game.see().state
        observed.append(state)
        return state

    if execute and arrival is not None:
        result["arrival_requested"] = arrival
        result = confirm_arrival(result, arrival, observe)
    if result["status"] == "braking":
        try:
            final, dist = check_finish(driver, session)
            result.update(
                status="arrived" if dist <= 1.35 else "off_target",
                final=final,
                error_m=round(dist, 3),
            )
        except Uncertain as e:
            result.update(status=str(e))
            # The panel may first appear during the post-release HUD check.
            # Require two fresh matches via the same release and pose gates.
            # Never retry a blocker, unknown screen or inconsistent pair.
            if (
                execute
                and arrival is not None
                and result["status"] == f"wrong_screen_{arrival}"
                and observed in ([], ["world_hud"])
            ):
                result = confirm_arrival(result, arrival, observe)
    return result

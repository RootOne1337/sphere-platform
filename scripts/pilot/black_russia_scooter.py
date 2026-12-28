"""One foreground QA drive, in an existing session, on an inspected route.

No automatic launch, rental, account or repeat. Android retains independent
focus, pedal, timing and contact-release checks. No execution by default.
"""

from __future__ import annotations

import math
import subprocess
import time

import numpy as np

from .black_russia_arc_view import outside_walker, receding_bend
from .black_russia_arrow_pair import ArrowSample, parked_pair
from .black_russia_axis import AxisHold
from .black_russia_bend_pause import BendPause
from .black_russia_clearance import Clearance, TrafficPause, local_model
from .black_russia_course import Course
from .black_russia_detection_gap import withhold_after_loss
from .black_russia_facade import FacadePose
from .black_russia_field import register
from .black_russia_gauge import read_frame, speed
from .black_russia_kerb import parked
from .black_russia_launch import LaunchSight
from .black_russia_pedals import out_of_fuel, verify_release
from .black_russia_radar import Uncertain, mini_angle, tile, wrap
from .black_russia_ride import Envelope, pedal, steer, target
from .black_russia_road_speeds import RoadSpeeds
from .black_russia_session import adb_prefix
from .black_russia_transport import PROBE, STOP, ThrottleFault, TrialError, ride_code, sample
from .black_russia_vehicle import Tracker, acquire, bearing
from .black_russia_velocity import assist, coast_speed
from .black_russia_walk import aim


def rolling_pause(rows, ms, pose, speed, pause):
    """Keep both controls neutral as an already-braked crossing rolls to rest.

    An inferred reading may bridge the tail of deceleration. It cannot count
    towards clearance. The original observation window is never restarted.
    """
    if any(0 < ms - row["ms"] <= 650 and row["power"] == -1 for row in rows[-8:]):
        return True
    if (
        pause is None
        or pause.rest is not None
        or pause.started is None
        or not 0 < ms - pause.started <= 950
        or len(rows) < 3
        or not 0 < speed <= 10
        or pose.luma < 0.72
        or pose.detail < 0.68
    ):
        return False
    previous = rows[-1]
    if not (
        0 < ms - previous["ms"] <= 185
        and previous["v"] is not None
        and speed <= previous["v"] <= 12
        and previous["road"] == "wait"
        and previous["cmd"] == 0
        and math.dist(pose.xy, (previous["x"], previous["y"])) <= 0.80
        and abs(wrap(bearing(pose) - previous["dir"])) <= 6
    ):
        return False
    for row in reversed(rows[-13:]):
        if not 0 < ms - row["ms"] <= 1350:
            break
        if row["source"] != "fit" or row["road"] not in ("wait", "brake"):
            return False
        if row["power"] == -1:
            return row["meter"] == "ocr"
        if row["power"] != 0:
            return False
    return False


def _three_zeros(rows, ms, p, heading):
    return len(rows) >= 3 and all(
        r["source"] == "fit"
        and r["meter"] == "ocr"
        and r["v"] == 0
        and r["road"] == "wait"
        and r["cmd"] == 0
        and 0 < ms - r["ms"] <= 525
        and r["score"] >= 0.68
        and r["fine"] >= 0.65
        and math.dist((r["x"], r["y"]), p.xy) <= 0.35
        and abs(wrap(r["dir"] - heading)) <= 3
        for r in rows[-3:]
    )


def _steady_idle(p, zero):
    return (
        p.luma >= 0.72
        and p.detail >= 0.68
        and not getattr(p, "broad", False)
        and math.dist(p.xy, (zero["x"], zero["y"])) <= 0.10
        and abs(wrap(p.yaw - zero["yaw"])) <= 1
        and abs(wrap(bearing(p) - zero["dir"])) <= 1
    )


def _wait_frame(roi, t, p, previous, speed, meter, source):
    """Keep the original tile only after an actual neutral wait command."""
    if not (
        isinstance(roi, np.ndarray)
        and roi.shape == (234, 234, 3)
        and roi.dtype == np.uint8
        and not isinstance(p, FacadePose)
        and previous.get("road") == "wait"
        and previous["cmd"] == previous["steer"] == previous["power"] == 0
    ):
        return None
    return ArrowSample(
        roi.copy(),
        t,
        p.yaw,
        speed,
        p.xy,
        meter,
        source,
        float(p.luma),
        float(p.detail),
        previous["power"],
        previous["steer"],
    )


def _raw_direction_matches(roi, yaw, heading):
    if not isinstance(roi, np.ndarray):
        return False
    try:
        return abs(wrap(yaw + mini_angle(roi) - 90 - heading)) <= 0.02
    except Uncertain:
        return False


def _idle_arrow(rows, pause, since, history, current, heading):
    """Only the third direct zero after braking can dispute a contour jump."""
    if (
        len(history) != 2
        or len(rows) < 4
        or current is None
        or since is None
        or pause.rest is None
        or pause.finished
        or pause.started is None
        or not 0 < current.ms - pause.started < pause.window_ms
        or pause.last != history[-1].ms
    ):
        return None
    location, direction = pause.rest
    approach, first, second = rows[-3:]
    if not (
        4 < abs(wrap(heading - direction)) <= 5
        and approach["v"] is not None
        and 0 < approach["v"] <= 5
        and 0 < first["ms"] - approach["ms"] <= 175
        and first["v"] == second["v"] == 0
        and all(
            row["road"] == "wait"
            and row["source"] == "fit"
            and row["meter"] == "ocr"
            and row["cmd"] == row["power"] == row["steer"] == 0
            and not row.get("broad")
            and not row.get("glyphs")
            and not row.get("idle_gap")
            and not row.get("idle_arrow")
            and row["score"] >= 0.72
            and row["fine"] >= 0.68
            for row in (approach, first, second)
        )
        and any(
            since <= row["ms"] < approach["ms"]
            and 0 < current.ms - row["ms"] <= 850
            and row["road"] == "brake"
            and row["power"] == -1
            and row["meter"] == "ocr"
            and row["source"] == "fit"
            and not row.get("glyphs")
            for row in rows[-11:-3]
        )
        and all(
            row["ms"] == frame.ms and abs(wrap(row["dir"] - direction)) <= 0.25
            for row, frame in zip((first, second), history)
        )
        and math.dist(location, history[0].xy) <= 0.001
        and abs(wrap(first["dir"] - direction)) <= 0.01
        and math.dist(location, current.xy) <= 0.10
    ):
        return None
    frames = (*history, current)
    evidence = parked_pair(frames)
    if evidence is None:
        return None
    # Verify that the exact crops explain the reported jump. A pose from
    # another sensor or a mismatched cached tile cannot use this exception.
    if not all(
        _raw_direction_matches(frame.roi, frame.yaw, raw)
        for frame, raw in zip(frames, (first["dir"], second["dir"], heading))
    ):
        return None
    return evidence


def _braked_to_rest(rows, ms, p, since):
    """Three neutral primary readings falling to zero after this obstacle's brake."""
    if len(rows) < 4 or since is None or not 0 < ms - since < 850:
        return False
    a, b, zero = rows[-3:]
    if not (
        a["v"] is not None
        and b["v"] is not None
        and 5 >= a["v"] > b["v"] > 0
        and zero["v"] == 0
        and _steady_idle(p, zero)
        and 0 < b["ms"] - a["ms"] <= 175
        and 0 < zero["ms"] - b["ms"] <= 175
    ):
        return False
    return all(
        r["road"] == "wait"
        and r["cmd"] == r["power"] == r["steer"] == 0
        and r["source"] == "fit"
        and r["meter"] == "ocr"
        and not r.get("glyphs")
        and not r.get("broad")
        and r["score"] >= 0.72
        and r["fine"] >= 0.68
        and math.dist((r["x"], r["y"]), p.xy) <= 0.20
        and abs(wrap(r["dir"] - bearing(p))) <= 1
        and abs(wrap(r["yaw"] - p.yaw)) <= 1
        for r in (a, b, zero)
    ) and any(
        since <= r["ms"] < a["ms"]
        and r["road"] == "brake"
        and r["power"] == -1
        and r["meter"] == "ocr"
        and r["source"] == "fit"
        and not r.get("glyphs")
        for r in rows[-10:-3]
    )


def abrupt_stop(ms, kmh, rows):
    """Stop the test on an uncommanded sharp drop. This does not classify collisions."""
    if kmh is None or not 0 <= kmh <= 6:
        return False
    recent = rows[-10:]
    if any(row["power"] == -1 and 0 < ms - row["ms"] <= 650 for row in recent):
        return False
    return (
        sum(
            0 < ms - row["ms"] <= 395
            and row.get("meter", "ocr") == "ocr"
            and row["v"] is not None
            and row["v"] >= max(14, kmh + 12)
            for row in recent
        )
        >= 2
    )


def first_pose(session):
    positions = []
    for _ in range(2):
        f = session.game.snapshot()
        if out_of_fuel(f):
            raise Uncertain("empty_tank")
        if read_frame(f) != 0:
            raise Uncertain("need_stationary_scooter")
        positions.append(acquire(session, f))
    a, b = positions
    if (
        math.dist(a.xy, b.xy) > 0.65
        or abs(wrap(a.yaw - b.yaw)) > 1.5
        or abs(wrap(a.arrow - b.arrow)) > 4
    ):
        raise Uncertain("moving_start")
    return b


class Scooter:
    def __init__(
        self,
        raster,
        route,
        pose,
        *,
        guides=(),
        execute=False,
        cruise=33.0,
        report=None,
        contrast=None,
        road_model=None,
        wait_for_clear=False,
        bay_edge=None,
        highway=(),
        speed_plan: RoadSpeeds | None = None,
        speed_start: float | None = None,
        budget_ms: int = 123000,
        smooth_finish: bool = False,
        axis_coast: bool = False,
    ):
        if type(budget_ms) is not int or not 1 <= budget_ms <= 123000:
            raise Uncertain("invalid_ride_budget")
        self.budget_ms = budget_ms
        self.road_model = road_model
        self.wait_for_clear = wait_for_clear is True and execute is True and road_model is not None
        self.pause = None
        self.rest_dropout = False
        self._wait_frames = ()
        self.last_clear = None
        self.bend_pause = None
        self.clearance = Clearance() if road_model is not None else None
        self.contrast = contrast
        self.course = Course(route, vehicle=True)
        if math.dist(self.course.points[0], pose.xy) > 2.35:
            raise Uncertain("wrong_start")
        if type(axis_coast) is not bool or (axis_coast and road_model is None):
            raise Uncertain("invalid_axis_mode")
        self.axis_coast = axis_coast
        self.tracker = Tracker(raster, pose, guides, axis_coast=axis_coast)
        if highway and road_model is None:
            raise Uncertain("need_highway_detector")
        self.envelope = Envelope(self.course, cruise, highway=highway, smooth_finish=smooth_finish)
        if speed_plan is not None or speed_start is not None:
            if type(speed_plan) is not RoadSpeeds or speed_start is None:
                raise Uncertain("incomplete_speed_plan")
            speed_plan.section(self.course, start=speed_start).restrict(self.envelope)
        if bay_edge is not None and road_model is None:
            raise Uncertain("need_bay_detector")
        self.bay = bay_edge.bind(self.course) if bay_edge is not None else None
        self.departure = (
            LaunchSight(self.course)
            if self.wait_for_clear and (self.bay is None or self.bay.approach_from is not None)
            else None
        )
        self.has_driven = False
        self.execute = execute is True
        self.observer = report
        self.rows = []
        self._finish_tick_used = False
        self.gaps = []
        self.status = "probe"
        self.finished = False

    def stop(self, reason):
        self.finished = True
        self.status = reason
        return STOP

    def pause_sample(self, i, t, kmh, why, view):
        """Skip a single weak map observation without integrating a guessed pose."""
        weak = why == "weak_registration"
        if (
            self.pause is not None
            or self.bend_pause is not None
            or why not in {"too_little_map", "little_detail", "weak_registration"}
            or self.road_model is None
            or view is None
            or not self.execute
            or len(self.rows) < 4
            or kmh is None
            or not 4 <= kmh <= 35
            or (self.gaps and i - self.gaps[-1]["seq"] <= 6)
        ):
            return False
        p = self.rows[-1]
        if weak and (
            self.tracker.pose is None
            or any(
                row["source"] != "fit"
                or row["meter"] != "ocr"
                or row["road"] != "watch"
                or row["off"] > 1.3
                or row["score"] < 0.72
                or row["fine"] < 0.65
                or abs(row["turn"]) > 13
                for row in self.rows[-3:]
            )
            or abs(wrap(p["yaw"] - p["dir"])) > 7
            or abs(self.tracker.rate) > 22
        ):
            return False
        if (
            p["source"] != "fit"
            or p["meter"] != "ocr"
            or p["road"] != "watch"
            or p["score"] < 0.77
            or p["fine"] < 0.77
            or p["off"] > 0.82
            or abs(p["turn"]) > (11 if weak else 9)
            or not 0 < t - p["ms"] <= 175
            or abs(kmh - p["v"]) > 5
            or self.course.length - p["s"] <= 14
            or abs(self.tracker.rate) > 42
        ):
            return False
        try:
            boxes = local_model(self.road_model, view)
            if self.clearance.update(t, boxes, kmh, skew=wrap(p["yaw"] - p["dir"])).coast:
                return False
        except Exception:
            return False
        self.gaps.append(dict(seq=i, ms=t, reason=why, v=kmh, cmd=0))
        return True

    def __call__(self, i, t, z, profile, a, view=None):
        if self.finished:
            return STOP
        if i != len(self.rows) + len(self.gaps):
            return self.stop("sequence")
        # Park/start confirmation is always independent of the optional
        # native-stroke reader. Use that reader in motion only, next to a
        # recent visual reading. Never allow a large downward speed jump
        # to authorize gas or to claim arrival.
        fallback = None

        def native(gray):
            nonlocal fallback
            prev = self.rows[-1]
            dt = t - prev["ms"]
            if prev["source"] != "fit" or prev["v"] is None or not 0 < dt <= 265:
                return None
            value = self.contrast.native(gray)
            if value is not None and abs(value - prev["v"]) <= 2.5 + 0.039 * dt:
                fallback = value
                return value
            return None

        if i >= 2 and self.rows and callable(getattr(self.contrast, "native", None)):
            kmh = speed(a, native=native)
        else:
            kmh = speed(a)
        if i < 2 and kmh != 0:
            return self.stop("moving_start")
        prev = self.rows[-1] if self.rows else None
        began = time.monotonic()
        try:
            try:
                p, gps, source = self.tracker.observe(z, t, kmh, prev)
            except Uncertain as first:
                if (
                    (
                        str(first) not in {"low_align", "little_detail", "weak_registration"}
                        and not (self.axis_coast and str(first) == "jump")
                    )
                    or fallback is not None
                    or kmh is None
                    or not self.execute
                    or self.road_model is None
                    or view is None
                    or self.pause is not None
                    or len(self.rows) < 4
                    or time.monotonic() - began > 0.17
                    or any(r["source"] != "fit" or r["road"] != "watch" for r in self.rows[-3:])
                    or self.gaps
                    and i - self.gaps[-1]["seq"] <= 6
                ):
                    raise
                try:
                    p, gps, source = self.tracker.verify_single(z, t, kmh, prev, str(first))
                except Uncertain:
                    raise first from None
                if time.monotonic() - began > 0.22:
                    return self.stop("alignment_timeout")
            if (
                prev
                and prev["source"] == "alignment"
                and (
                    source != "fit"
                    or kmh is None
                    or fallback is not None
                    or p.broad
                    or p.luma < 0.65
                    or p.detail < 0.62
                )
            ):
                return self.stop("lost_reacquisition")
            pr = self.course.project(p.xy, prev["s"] if prev else 0, 7.0)
        except Uncertain as exc:
            if prev and prev["source"] == "alignment":
                return self.stop("lost_reacquisition")
            if self.pause_sample(i, t, kmh, str(exc), view):
                return 0, 95
            return self.stop(str(exc))
        if (
            self.gaps
            and i == self.gaps[-1]["seq"] + 1
            and (source != "fit" or kmh is None or p.detail < 0.62 or p.luma < 0.62)
        ):
            return self.stop("lost_reacquisition")
        # Never combine weak speed with a radar dropout. Only a fresh fit
        # can use contrast for steering, and it cannot authorize either pedal.
        meter = "ocr" if kmh is not None else "missing"
        if kmh is None and source == "fit":
            kmh = assist(self.contrast, a, t, self.rows)
            if kmh is not None:
                meter = "contrast"
            elif self.contrast is not None:
                kmh = coast_speed(t, p, self.rows)
                if kmh is not None:
                    meter = "radar"
        if (view is None) != (self.road_model is None):
            return self.stop("road_mode")
        boxes = ()
        if self.road_model is not None:
            try:
                boxes = local_model(self.road_model, view)
            except Exception:
                return self.stop("road_detector")
        if source == "alignment" and time.monotonic() - began > 0.295:
            return self.stop("alignment_timeout")
        if fallback is not None and kmh is not None and meter == "ocr":
            if source != "fit" or pr.along >= self.course.length - 4.0:
                return self.stop("unverified_gauge")
            command = self.decide(t, p, gps, source, pr, kmh, meter=meter, boxes=boxes)
            if self.rows and self.rows[-1]["ms"] == t:
                self.rows[-1]["glyphs"] = "native"
            return command
        return self.decide(t, p, gps, source, pr, kmh, meter=meter, boxes=boxes, radar=z)

    def decide(self, t, p, gps, source, pr, kmh, *, meter="ocr", boxes=(), radar=None):
        if self.finished:
            return STOP
        i = len(self.rows)
        if meter == "radar" and (source != "fit" or i < 3 or kmh is None or not 2.5 <= kmh <= 39):
            return self.stop("invalid_motion")
        if meter == "contrast" and (source != "fit" or i < 3 or kmh is None or not 1 <= kmh <= 36):
            return self.stop("invalid_contrast")
        age = t - self.rows[0]["ms"] if self.rows else 0
        if i < 2 and (source != "fit" or kmh != 0):
            return self.stop("moving_start")
        if self.rows and not 0 < t - self.rows[-1]["ms"] <= 375:
            return self.stop("stale_measurement")
        speed0 = (
            kmh
            if kmh is not None
            else next(
                (
                    r["v"]
                    for r in reversed(self.rows[-5:])
                    if r["v"] is not None and r.get("meter", "ocr") == "ocr" and t - r["ms"] <= 580
                ),
                None,
            )
        )
        if speed0 is None and source == "fit" and self.rows and self.contrast is not None:
            # One failed digit crop between two observations must not create
            # a pedal command or promote a prediction to a new measurement.
            prev = self.rows[-1]
            if (
                prev.get("meter") in {"contrast", "radar"}
                and prev["source"] == "fit"
                and t - prev["ms"] <= 185
            ):
                speed0 = prev["v"]
        if speed0 is None:
            return self.stop("speed_missing")
        highway = self.envelope.motorway(pr.along)
        if not 0 <= speed0 < (48 if highway else 42):
            return self.stop("overspeed")
        heading = bearing(p)
        left = self.course.length - pr.along
        pace = self.envelope.pace(pr.along, speed0)
        turn = aim(p.xy, self.course.at(pr.along + pace.look), heading)
        goal = target(pace, turn, pr.lateral, pr.along)
        if highway and (
            source != "fit"
            or meter != "ocr"
            or p.detail < 0.69
            or p.luma < 0.71
            or abs(wrap(p.yaw - heading)) > 7
            or not self.rows
            or any(
                q["meter"] != "ocr"
                or q["source"] != "fit"
                or q.get("road") != "watch"
                or abs(q["turn"]) > 7
                or q["off"] > 1.1
                for q in self.rows[-5:]
            )
        ):
            goal = min(goal, 35.0)
        corroborated = getattr(p, "broad", False)
        if corroborated:
            goal = min(goal, 19.0)
        power = wheel = 0
        finish_tick = False
        if pr.lateral > 3.0 or age > self.budget_ms:
            return self.stop("limit")
        # A long leg can reach the trial deadline long before the destination.
        # Let go of the accelerator and progressively slow down while radar,
        # steering, hazard checks and the Android watchdog are still running.
        remaining_ms = self.budget_ms - age
        winding_down = self.execute and self.budget_ms >= 15000 and remaining_ms <= 5500
        if winding_down:
            goal = min(goal, max(0.0, (remaining_ms - 1800) * 0.010))
        alert = None
        bend_state = None
        landmark = None
        outside = None
        bend_hold = False
        sight = None
        launching = not self.has_driven and pr.along < 0.55 and kmh == 0 and age <= 9500
        if self.clearance is not None:
            primary = kmh if meter == "ocr" and source == "fit" else None
            if (
                self.bay is not None
                and (self.bay.approach_from or 0.0) - 7 <= pr.along <= self.bay.end
            ):
                goal = min(goal, 14.0)
                landmark = self.bay.match(
                    boxes, p, lateral=pr.lateral, along=pr.along, speed=primary, age=age
                )
                if meter == "contrast" and source == "fit" and not corroborated:
                    landmark = self.bay.coast_match(
                        boxes,
                        p,
                        rows=self.rows,
                        ms=t,
                        lateral=pr.lateral,
                        along=pr.along,
                        speed=kmh,
                        age=age,
                    )
            visible = boxes if landmark is None else [b for b in boxes if b is not landmark]
            if self.departure is not None and not self.departure.closed:
                sight = self.departure.observe(t, visible, p, pr, heading, primary)
                visible = sight.visible
                if sight.outside:
                    goal = min(14.0, goal)
            crossing = sight.crossing if sight else ()
            bend_ok = (
                self.wait_for_clear
                and self.has_driven
                and self.pause is None
                and primary == 0
                and not winding_down
                and not isinstance(p, FacadePose)
                and left > 12
                and (self.last_clear is None or t - self.last_clear > 4800)
            )
            if self.bend_pause is None and bend_ok and self.clearance.since is not None:
                self.bend_pause = BendPause.after_brake(
                    self.rows, self.clearance.since, t, p, heading, turn
                )
            if self.bend_pause is not None:
                if not bend_ok or self.clearance.since is None:
                    return self.stop("road_obstacle")
                bend_state = self.bend_pause.observe(
                    t,
                    p,
                    heading,
                    turn,
                    pr.lateral,
                    primary,
                    self.course.at(pr.along + 3.0),
                    boxes,
                    crossing,
                )
                if bend_state == "release":
                    self.bend_pause = None
                    self.clearance = Clearance()
                    self.last_clear = t
                elif bend_state == "stop":
                    return self.stop("road_obstacle")
            if (
                primary is not None
                and self.clearance.since is None
                and self.pause is None
                and self.bend_pause is None
                and not crossing
                and not highway
                and not winding_down
                and not corroborated
                and landmark is None
                and not isinstance(p, FacadePose)
                and not (sight and sight.outside)
            ):
                outside = outside_walker(
                    self.course, self.rows, t, p, heading, turn, pr, primary, visible
                )
                if outside is not None:
                    visible = [b for b in visible if b is not outside[0]]
                elif self.rows and self.rows[-1]["road"] == "coast":
                    bend_hold = receding_bend(
                        self.course, self.rows, t, p, heading, turn, pr, primary, visible
                    )
            try:
                alert = self.clearance.update(
                    t,
                    visible,
                    primary,
                    crossing=crossing,
                    bend_hold=bend_hold,
                    skew=wrap(p.yaw - heading),
                    turn=turn
                    if source == "fit"
                    and not corroborated
                    and 8 <= speed0 <= 34
                    and abs(pr.lateral) < 2.0
                    and p.luma >= 0.72
                    and p.detail >= 0.56
                    else 0.0,
                )
            except Uncertain as exc:
                return self.stop(str(exc))
        if isinstance(p, AxisHold) and not (
            self.axis_coast
            and source == "alignment"
            and self.execute
            and self.has_driven
            and not winding_down
            and self.pause is None
            and meter == "ocr"
            and alert is not None
            and not alert.stop
            and not alert.coast
            and not boxes
            and not sight
            and not bend_hold
            and bend_state is None
            and not highway
            and not pace.tight
            and abs(turn) <= 6
            and pr.lateral <= 1.10
            and left >= 24
            and pr.along >= 12
            and len(self.rows) >= 4
            and all(
                r["source"] == "fit"
                and r["meter"] == "ocr"
                and r.get("road") == "watch"
                and not r.get("objects")
                and not r.get("broad")
                and abs(r["turn"]) <= 6
                and r["steer"] == 0
                and 12 <= r["v"] <= 32
                for r in self.rows[-3:]
            )
            and not self.rows[-2]["power"]
        ):
            return self.stop("axis_not_clear")
        detection_gap = False
        waiting = None
        idle_gap = False
        idle_arrow = wait_frame = None
        if bend_state in {"wait", "ready"}:
            waiting = bend_state
            cmd = ride_code(0, 0)
        elif (
            self.pause is not None
            and (self.rows[-1].get("idle_gap") or self.rows[-1].get("idle_arrow"))
            and not (
                alert
                and alert.stop
                and primary == 0
                and (
                    not self.rows[-1].get("idle_arrow")
                    or (
                        not isinstance(p, FacadePose)
                        and _raw_direction_matches(radar, p.yaw, heading)
                    )
                )
                and 0 < t - self.rows[-1]["ms"] <= 175
                and _steady_idle(p, self.rows[-2])
                and t - self.pause.started < self.pause.window_ms
            )
        ):
            # A rebound can produce a new braking alert before the old latch
            # expires. Do not send a pedal or turn while rest is unconfirmed.
            waiting = "stop"
            cmd = self.stop("road_obstacle")
        elif alert and alert.stop:
            idle_gap = (
                self.has_driven
                and self.pause is not None
                and self.pause.last == self.rows[-1]["ms"]
                and meter == "missing"
                and _braked_to_rest(self.rows, t, p, self.clearance.since)
            )
            # A vehicle crossing the lane often hides the dial for a frame.
            # A secondary reading after a commanded brake can sustain neutral
            # observation. It can never count as a stationary observation.
            coast_only = (
                primary is None
                and source == "fit"
                and meter in {"radar", "contrast"}
                and kmh is not None
                and 0 < kmh <= 15
                and rolling_pause(self.rows, t, p, kmh, self.pause)
            )
            if (
                self.wait_for_clear
                and (i >= 2 or (i == 1 and launching))
                and (primary is not None or coast_only)
                and not corroborated
                and p.luma >= 0.65
                and p.detail >= 0.60
                and left > 8.0
                and pr.lateral < 1.6
                and abs(turn) < (32 if launching else 18)
                and not abrupt_stop(t, kmh, self.rows)
            ):
                if self.pause is None:
                    self.pause = TrafficPause(launching=launching)
                    self.rest_dropout = False
                if (
                    self.has_driven
                    and primary == 0
                    and not self.rest_dropout
                    and (self.pause.rest is None or self._wait_frames)
                ):
                    wait_frame = _wait_frame(radar, t, p, self.rows[-1], kmh, meter, source)
                    idle_arrow = _idle_arrow(
                        self.rows,
                        self.pause,
                        self.clearance.since,
                        self._wait_frames,
                        wait_frame,
                        heading,
                    )
                rest_heading = heading
                if idle_arrow is not None:
                    # Check only the angular difference from rest. Keep the
                    # real camera skew for road hazards and the raw trace.
                    self.pause.clear.clear()
                    rest_heading = wrap(self.pause.rest[1] + idle_arrow.heading_delta_deg)
                waiting = self.pause.observe(
                    t,
                    visible,
                    crossing=crossing,
                    speed=primary,
                    xy=p.xy,
                    heading=rest_heading,
                    skew=wrap(p.yaw - heading),
                    coasting=coast_only,
                )
                if idle_arrow is not None:
                    self.pause.clear.clear()
                    if waiting != "wait":
                        waiting = "stop"
            elif (
                self.wait_for_clear
                and self.pause is not None
                and (
                    (not self.has_driven and age < 9000)
                    or (
                        self.has_driven
                        and not self.rest_dropout
                        and meter == "missing"
                        and left > 8.0
                        and abs(turn) < 18
                        and pr.lateral < 1.6
                        and self.pause.started is not None
                        and t - self.pause.started < self.pause.window_ms
                        and (idle_gap or _three_zeros(self.rows, t, p, heading))
                    )
                )
                and kmh is None
                and source == "fit"
                and not corroborated
                and i >= 2
                and self.rows[-1].get("road") == "wait"
                and self.rows[-1]["v"] == 0
                and self.rows[-1]["meter"] == "ocr"
                and 0 < t - self.rows[-1]["ms"] <= 175
                and p.detail >= 0.65
                and p.luma >= 0.68
                and abs(wrap(p.yaw - heading)) <= 12
                and self.pause.rest is not None
                and math.dist(self.pause.rest[0], p.xy) <= 0.4
                and abs(wrap(self.pause.rest[1] - heading)) <= 3
            ):
                # A single unreadable dial while already stationary resets
                # clearance. It is not a speed estimate or a new zero.
                self.pause.clear.clear()
                self.rest_dropout = True
                waiting = "wait"
            if waiting in {"ready", "wait"}:
                cmd = ride_code(0, 0)
                if waiting == "ready":
                    self.pause = None
                    self.clearance = Clearance()
                    self.last_clear = t
            else:
                cmd = self.stop("road_obstacle")
        elif i < 2:
            cmd = PROBE
        elif not self.execute:
            cmd = self.stop("observed")
        elif meter == "ocr" and abrupt_stop(t, kmh, self.rows):
            cmd = self.stop("abrupt_stop")
        elif left <= 2.4 and kmh == 0 and source == "fit":
            cmd = self.stop("stopped")
        elif left > 3.5 and abs(turn) > 56:
            cmd = self.stop("heading")
        elif (
            winding_down
            and source == "fit"
            and meter == "ocr"
            and kmh == 0
            and self.rows[-1]["source"] == "fit"
            and self.rows[-1]["meter"] == "ocr"
            and self.rows[-1]["v"] == 0
            and self.rows[-1].get("wind_down")
        ):
            cmd = self.stop("limit")
        elif source == "alignment":
            # Never accelerate, turn or treat this observation as clear road.
            if (
                alert is None
                or alert.coast
                or self.pause is not None
                or not (
                    self.rows
                    and self.rows[-1]["source"] == "fit"
                    and meter == "ocr"
                    and kmh is not None
                    and 5 <= kmh <= 35
                    and pr.lateral <= 1.5
                    and abs(turn) <= 10
                    and left > 12
                )
            ):
                cmd = self.stop("alignment_unconfirmed")
            else:
                cmd = ride_code(0, 0)
        else:
            recent = self.rows[-18:]
            if self.last_clear is not None and t - self.last_clear < 1600:
                goal = min(17.0, goal)
            stall_start = max(
                recent[0]["ms"], self.last_clear if self.last_clear is not None else recent[0]["ms"]
            )
            if age > 3400 and t - stall_start > 1800 and pr.along - recent[0]["s"] < 0.60:
                return self.stop("stall")
            if meter == "ocr":
                power = pedal(
                    t,
                    kmh,
                    goal,
                    left,
                    self.rows,
                    trusted=source == "fit" and (not corroborated or p.luma >= 0.58),
                    highway=highway,
                    gentle_finish=(
                        self.envelope.smooth_finish
                        and not self._finish_tick_used
                        and not winding_down
                        and not isinstance(p, FacadePose)
                        and not corroborated
                        and p.luma >= 0.70
                        and p.detail >= 0.68
                        and not boxes
                        and not sight
                        and landmark is None
                        and 0.34 <= pr.lateral <= 1.05
                        and abs(turn) <= 20.0
                    ),
                )
            if alert and alert.coast:
                power = (
                    pedal(t, kmh, 0, 0, self.rows, trusted=False, highway=highway)
                    if alert.braking
                    else min(0, power)
                )
            if winding_down or outside is not None or bend_hold:
                power = min(0, power)
            if (
                power > 0
                and alert is not None
                and not alert.coast
                and source == "fit"
                and not corroborated
                and landmark is None
                and not (sight and (sight.crossing or sight.outside))
                and len(boxes) < 24
            ):
                observed = [
                    [v.label, v.score, v.left, v.top, v.right, v.bottom] for v in boxes if not v.own
                ]
                if withhold_after_loss(self.rows, t, observed):
                    power = 0
                    detection_gap = True
            if not winding_down or (kmh is not None and kmh >= 4):
                wheel = steer(turn, heading, self.rows, left, tight=pace.tight)
            finish_tick = bool(
                self.envelope.smooth_finish and power > 0 and kmh == 4 and 2.45 < left < 2.70
            )
            if finish_tick:
                self._finish_tick_used = True
            cmd = ride_code(power, wheel)
            self.status = "driving"
        row = dict(
            source=source,
            gps=gps,
            ms=t,
            x=round(p.xy[0], 3),
            y=round(p.xy[1], 3),
            yaw=round(p.yaw, 2),
            dir=round(heading, 2),
            score=round(p.luma, 3),
            fine=round(p.detail, 3),
            s=round(pr.along, 3),
            off=round(pr.lateral, 3),
            turn=round(turn, 2),
            v=kmh,
            meter=meter if kmh is not None else "missing",
            target=round(goal, 2),
            power=power,
            steer=wheel,
            cmd=cmd,
        )
        if isinstance(p, AxisHold):
            row["axis_hold"] = True
        if finish_tick:
            row["finish_tick"] = True
        if bend_state is not None:
            row["bend_pause"] = bend_state
        if detection_gap:
            row["detection_gap"] = True
        if winding_down:
            row["wind_down"] = remaining_ms
        if isinstance(p, FacadePose):
            row.update(facade=True, raw_gradient=round(float(p.raw_gradient), 4))
        if alert is not None:
            row.update(
                road=(
                    "stop"
                    if alert.stop
                    else "brake"
                    if alert.braking
                    else "coast"
                    if alert.coast or outside is not None
                    else "watch"
                ),
                objects=[
                    [v.label, v.score, v.left, v.top, v.right, v.bottom]
                    for v in boxes[:24]
                    if not v.own
                ],
            )
        if power > 0:
            self.has_driven = True
        if sight and (sight.crossing or sight.outside):
            row["departure"] = {
                key: [[z.label, z.left, z.right] for z in getattr(sight, key)]
                for key in ("crossing", "outside")
            }
        if bend_hold:
            row["arc_hold"] = True
        if outside is not None:
            row["arc_flank"] = [outside[0].left, outside[0].right, outside[1]]
        if highway:
            row["highway"] = True
        if landmark is not None:
            row["landmark"] = [landmark.label, landmark.left, landmark.right]
            if meter == "contrast":
                row["bay_coast"] = True
        if waiting in {"ready", "wait", "stop"}:
            row["road"] = waiting
        if idle_gap and waiting == "wait":
            row["idle_gap"] = True
        if idle_arrow is not None and waiting == "wait":
            row["idle_arrow"] = dict(
                delta=round(idle_arrow.heading_delta_deg, 4),
                span=round(idle_arrow.heading_span_deg, 4),
                mask=round(idle_arrow.max_mask_difference_px, 4),
            )
        if wait_frame is not None and waiting == "wait" and len(self._wait_frames) < 2:
            self._wait_frames = (*self._wait_frames, wait_frame)
        else:
            self._wait_frames = ()
        if corroborated:
            row["broad"] = True
            if getattr(p, "wide_score", None) is not None:
                row["wide_score"] = round(p.wide_score, 3)
        self.rows.append(row)
        if self.observer is not None and (i % 24 == 0 or cmd == STOP):
            self.observer(dict(row))
        return cmd, 113

    def result(self):
        return dict(
            status=self.status, trace=self.rows, gaps=self.gaps, route=self.course.points.tolist()
        )


def verify(session, driver, kerb):
    p = driver.tracker.pose
    time.sleep(0.54)
    pair = []
    for _ in range(2):
        f = session.game.snapshot()
        q = register(tile(f), session.atlas.raster, p.xy, p.yaw, acquire=True)
        pair.append(
            dict(
                xy=q.xy,
                ms=round(time.monotonic() * 1000),
                dir=bearing(q),
                kmh=read_frame(f),
                source="fit",
            )
        )
        if len(pair) == 1:
            time.sleep(0.26)
    ok = parked(kerb, pair)
    return dict(
        status="parked" if ok else "check_stop", after=pair, kerb=kerb.inspect(q.xy, bearing(q))
    )


def trial(
    session,
    adb,
    serial,
    route,
    *,
    guides=(),
    kerb=None,
    execute=False,
    limit=120,
    report=None,
    cruise=33.0,
    contrast=None,
    road_model=None,
    wait_for_clear=False,
    bay_edge=None,
    highway=(),
    speed_plan=None,
    speed_start=None,
    smooth_finish=False,
    axis_coast=False,
):
    if list(session.game.adb) != adb_prefix(adb, serial):
        raise Uncertain("wrong_device")
    if type(execute) is not bool:
        raise Uncertain("explicit_mode")
    if kerb is not None and math.dist(kerb.endpoint, route[-1]) > 0.1:
        raise Uncertain("wrong_kerb")
    if type(limit) not in (int, float) or not 0 < limit <= 130:
        raise Uncertain("invalid_ride_budget")
    budget_ms = max(1, min(123000, int(limit * 1000) - 1250))
    p = first_pose(session)
    driver = Scooter(
        session.atlas.raster,
        route,
        p,
        guides=guides,
        execute=execute,
        report=report,
        cruise=cruise,
        contrast=contrast,
        road_model=road_model,
        wait_for_clear=wait_for_clear,
        bay_edge=bay_edge,
        highway=highway,
        speed_plan=speed_plan,
        speed_start=speed_start,
        budget_ms=budget_ms,
        smooth_finish=smooth_finish,
        axis_coast=axis_coast,
    )
    try:
        stats = sample(
            adb,
            serial,
            session.game.guard,
            driver,
            vehicle=True,
            ride=execute,
            maxsec=limit,
            road=road_model is not None,
        )
    except (TrialError, OSError, subprocess.SubprocessError) as exc:
        # Keep the partial trace. A disconnect cannot be a successful stop.
        tripped = isinstance(exc, ThrottleFault)
        driver.stop("gas_stuck" if tripped else "interrupted")
        result = dict(
            driver.result(), reason=str(exc) if isinstance(exc, TrialError) else "transport"
        )
        if isinstance(exc, TrialError) and exc.stats:
            # Keep diagnostics separate from a successful release attestation.
            result["throttle_trip" if tripped else "interrupted_trial"] = exc.stats
        # A failed preflight must not claim or stop an operator's own input.
        # A native trip is valid even if the last telemetry packet was lost.
        if execute and (tripped or any(q["power"] == 1 for q in driver.rows)):
            result["release_check"] = verify_release(session.game, trip=tripped)
            if result["release_check"] == "game_stopped":
                result["status"] = "gas_stuck"
        return result
    result = dict(driver.result(), test=stats)
    if driver.status == "stopped" and kerb is not None:
        try:
            result.update(verify(session, driver, kerb))
        except (Uncertain, RuntimeError, OSError) as exc:
            result.update(status="check_stop", reason=type(exc).__name__)
    return result

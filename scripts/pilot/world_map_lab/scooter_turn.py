"""Bounded low-speed turning on the drive mesh, with a forward-facing exit."""

import math
import numpy as np
from scripts.pilot.world_map_lab.serve_world_navmesh import movement_step

LENGTH = 1.6
WHEELBASE = 1.8
REVERSE_LIMIT = 8.0


def angle(v):
    return math.remainder(v, math.tau)


def advance_arc(nav, start, heading, direction, steering):
    point = list(start)
    ds = direction * LENGTH / 4
    dyaw = -ds * math.tan(steering) / WHEELBASE
    for _ in range(4):
        middle = heading + 0.5 * dyaw
        xy = [point[0] + ds * math.cos(middle), point[1] + ds * math.sin(middle)]
        step = movement_step(nav, point, xy, "drive")
        if not step["moved"] or math.dist(step["position"][:2], xy) > 0.08:
            return None
        point = step["position"]
        heading = angle(heading + dyaw)
    return point, heading


def turn_sequence(nav, start, yaw, target, tangent, reverse_left, first_gear=None, *, forward_exit=False):
    # Search chassis position, heading and gear. Each primitive is tested on
    # the source drive mesh before entering the beam. A solution must face
    # a reachable forward exit. Distance reduced in reverse is insufficient.
    beam = [(start, yaw, (), 0.0, 0.0)]
    for depth in range(1, 10):
        candidates = {}
        solutions = []
        for point, heading, moves, reversed_m, changes in beam:
            for gear in (1, -1):
                if not moves and first_gear is not None and gear != first_gear:
                    continue
                back = reversed_m + (LENGTH if gear < 0 else 0)
                if back > reverse_left + 0.03:
                    continue
                shifts = changes + int(bool(moves) and moves[-1][0] != gear)
                for steer in (-0.59, 0.0, 0.59):
                    nxt = advance_arc(nav, point, heading, gear, steer)
                    if nxt is None:
                        continue
                    p, h = nxt
                    dx, dy = target[0] - p[0], target[1] - p[1]
                    offset = math.hypot(dx, dy)
                    course = abs(angle(tangent - h))
                    approach = abs(angle(math.atan2(dy, dx) - h))
                    side = abs(-math.sin(tangent) * dx + math.cos(tangent) * dy)
                    cost = (
                        4.4 * course
                        + 0.65 * offset
                        + 0.5 * side
                        + 0.3 * back
                        + 0.42 * shifts
                        + 0.15 * approach
                    )
                    path = moves + ((gear, steer),)
                    along = (p[0] - start[0]) * math.cos(tangent) + (p[1] - start[1]) * math.sin(
                        tangent
                    )
                    lateral = abs(
                        -(p[0] - start[0]) * math.sin(tangent)
                        + (p[1] - start[1]) * math.cos(tangent)
                    )
                    escape = first_gear is None or gear == 1 and (along > 0.7 or lateral > 0.5)
                    if (
                        escape
                        and (not forward_exit or (gear == 1 and along > 0.45))
                        and course < 0.67
                        and approach < 0.86
                        and side < 2.8
                        and offset < 10.5
                    ):
                        if advance_arc(nav, p, h, 1, 0.0) is not None:
                            solutions.append((cost, path))
                    key = (round(p[0] / 0.65), round(p[1] / 0.65), round(h / 0.22), gear)
                    if key not in candidates or candidates[key][0] > cost:
                        candidates[key] = (cost, (p, h, path, back, shifts))
        if solutions:
            return min(solutions, key=lambda s: s[0])[1]
        beam = [entry[1] for entry in sorted(candidates.values(), key=lambda s: s[0])[:24]]
        if not beam:
            break
    return ()


class ForwardRecovery:
    def __init__(self, follower, nav, *, forward_exit=False):
        self.follower = follower
        self.trip = follower.trip
        self.nav = nav
        self.forward_exit = forward_exit
        self.plan = []
        self.last = None
        self.attempt_origin = None
        self.reverse_m = self.forward_m = 0.0
        self.segment_m = 0.0
        self.segment_time = 0.0
        self.last_search = -math.inf
        self.last_failed = None

    def decide(self, pose, now):
        if pose is None:
            self.last = self.attempt_origin = None
            self.plan.clear()
            return dict(self.follower.decide(None, now),pedal="brake")
        p = np.array(pose["eye"], float)
        p[2] -= 1.45
        h = pose["heading"]
        velocity = 0.0
        if self.last is not None:
            t, prev = self.last
            dt = now - t
            if 0 < dt <= 1.2:
                delta = p[:2] - prev[:2]
                displacement = np.linalg.norm(delta)
                if displacement < 0.7 + 16 * dt:
                    velocity = (delta[0] * math.cos(h) + delta[1] * math.sin(h)) / dt
                    if self.plan:
                        self.segment_m += displacement
                    if velocity < -0.15:
                        self.reverse_m += displacement
                        self.forward_m = 0.0
                    elif not self.plan and velocity > 0.3:
                        self.forward_m += displacement
                        if self.forward_m >= 8:
                            self.reverse_m = 0.0
        self.last = (now, p)
        if self.plan and self.segment_m >= LENGTH - 0.13:
            self.plan.pop(0)
            self.segment_m = 0.0
            self.segment_time = now
        first_gear = None
        if self.plan and now - self.segment_time > 2.8 and self.segment_m < 0.3:
            first_gear = -self.plan[0][0]
            self.plan.clear()
        if self.plan:
            base = dict(reason="turning_on_road", pose=pose, remaining=None)
        else:
            base = self.follower.decide(pose, now)
            if base.get("pedal") == "throttle":
                if self.attempt_origin is None or math.dist(p[:2], self.attempt_origin[1]) > 0.32:
                    self.attempt_origin = (now, p[:2].copy())
                elif now - self.attempt_origin[0] > 1.5:
                    first_gear = -1
            else:
                self.attempt_origin = None
            if (
                first_gear is None
                and base.get("pedal") != "reverse"
                and base["reason"] != "turnaround_required"
                and not (self.forward_exit and base["reason"] == "road_clearance_unknown")
            ):
                if velocity < -0.35 and base.get("pedal") == "throttle":
                    return dict(base, pedal="brake")
                return base
            path = self.trip.path
            if path is None or len(path) < 2:
                return dict(base, pedal="brake", steering=0.0, reason="turn_path_unknown")
            if (
                self.last_failed is not None
                and math.dist(self.last_failed[:2], p[:2]) < 0.4
                and now - self.last_search < 2
            ):
                return dict(base, pedal="brake", steering=0.0, reason="turn_exit_unconfirmed")
            _, st, _ = self.trip.distance_from_path(np.array(pose["eye"]))

            def waypoint(a):
                return [float(np.interp(a, self.trip.arc, col)) for col in path[:, :2].T]

            target = waypoint(min(st + 6.0, self.trip.arc[-1]))
            before = waypoint(max(0, min(st + 6.0, self.trip.arc[-1]) - 3.0))
            tangent = math.atan2(target[1] - before[1], target[0] - before[0])
            self.last_search = now
            self.plan = list(
                turn_sequence(
                    self.nav,
                    p.tolist(),
                    h,
                    target,
                    tangent,
                    max(0.0, REVERSE_LIMIT - self.reverse_m),
                    first_gear,
                    forward_exit=self.forward_exit,
                )
            )
            self.last_failed = None if self.plan else p.copy()
            if not self.plan:
                return dict(base, pedal="brake", steering=0.0, reason="turn_exit_unconfirmed")
            self.segment_time = now
            self.segment_m = 0.0
            self.attempt_origin = None
        gear, steering = self.plan[0]
        if gear < 0 and self.reverse_m >= REVERSE_LIMIT:
            self.plan.clear()
            return dict(base, pedal="brake", steering=0.0, reason="turn_reverse_limit")
        if gear * velocity < -0.25 or gear * velocity > 2.1:
            pedal = "brake"
        else:
            pedal = "reverse" if gear < 0 else "throttle"
        return dict(base, pedal=pedal, steering=steering, reason="turning_on_road")

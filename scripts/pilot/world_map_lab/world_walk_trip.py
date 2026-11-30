"""Camera-relative control for a verified foot route on the world map."""

import math
import time
from itertools import chain, islice

import numpy as np

from scripts.pilot.world_map_lab.destination_itinerary import MAX_STOPS, plan
from scripts.pilot.world_map_lab.live_destination_atlas import SIZE, WalkingReferenceTrack
from scripts.pilot.world_map_lab.pedestrian_crossing import on_verified_samples
from scripts.pilot.world_map_lab.walking_camera_rotation import RouteCameraTurn


def project_walk_actor(road, pose, feet):
    """Intersect the calibrated third-person feet pixel with mapped pavement."""
    eye = pose["eye"]
    yaw, pitch = pose["heading"], pose.get("pitch")
    focal = pose.get("focalAt640", 0)
    if pitch is None or not math.isfinite(pitch) or not 80 <= focal <= 1200:
        return None
    u = (feet[0] * SIZE[0] - (SIZE[0] - 1) / 2) / focal
    v = (feet[1] * SIZE[1] - (SIZE[1] - 1) / 2) / focal
    forward = math.cos(pitch) + v * math.sin(pitch)
    vertical = math.sin(pitch) - v * math.cos(pitch)
    if forward <= 0 or vertical >= -0.25:
        return None
    rx = forward * math.cos(yaw) + u * math.sin(yaw)
    ry = forward * math.sin(yaw) - u * math.cos(yaw)
    floor = eye[2] - 2.25
    # The first guess can land over a curb even when the converged ray is on
    # the sidewalk. Check the normal lower camera height before rejecting it.
    alternate = eye[2] - 2.0
    for _ in range(3):
        scale = (floor - eye[2]) / vertical
        if not 0.5 <= math.hypot(rx, ry) * scale <= 5.5:
            return None
        x, y = eye[0] + scale * rx, eye[1] + scale * ry
        levels = [
            z for z in road.levels(x, y, mode="walk", surface="pavement")
            if 1.2 <= eye[2] - z <= 4.0 and abs(z - floor) <= 0.8
        ]
        if not levels and alternate is not None:
            floor, alternate = alternate, None
            continue
        if len(levels) != 1:
            return None
        if abs(levels[0] - floor) <= 0.08:
            return {**pose, "eye": [x, y, levels[0] + 1.55], "cameraEye": eye}
        floor = levels[0]
    return None


class WalkTrip:
    def __init__(self, road, goal, surface, *, next_stops=(), plan_executor=None):
        self.road, self.surface = road, surface
        self.stops = [self.validated_stop(stop) for stop in (goal, *next_stops)]
        self.stop_index = 0
        self.goal = self.stops[0]
        self.last_use = time.monotonic()
        self.last_survey_log = -math.inf
        self.paused_at = None
        self.last_sequence = -1
        self.last_media_time = self.previous = self.motion_origin = None
        self.rewound_frame = None
        self.pose_missed = False
        self.camera_turn = None
        self.initial_turn_deadline = None
        self.initial_turn_ready = False
        self.path = None
        self.station = 0.0
        self.crossings = ()
        self.shoulders = ()
        self.entry = None
        self.last_plan = -math.inf
        self.plan_executor = plan_executor
        self.pending_plan = None
        self.failed_origin = None
        self.last_edge_replan = None
        self.stall_replan = None
        self.progress_at = None
        self.progress_station = 0.0
        self.alignment_heading = self.alignment_started = None
        self.recovery_waypoint = None
        self.forward_target = None
        self.next_corner_escape = -math.inf
        self.next_search = -math.inf
        self.next_anchor_search = -math.inf
        self.pose_bank = None
        self.normalized_pose_bank = False
        self.last_visual_fix = None
        self.last_navigation_anchor = None
        self.reference_track = WalkingReferenceTrack()
        self.arrival = None
        self.arrived = False

    @classmethod
    def from_stops(cls, road, stops, surface, *, plan_executor=None):
        if not isinstance(stops, list) or not 1 <= len(stops) <= MAX_STOPS:
            raise ValueError("invalid_goal")
        return cls(road, stops[0], surface, next_stops=stops[1:], plan_executor=plan_executor)

    def validated_stop(self, stop):
        point = np.asarray(stop, dtype=float)
        if point.shape != (3,) or not np.isfinite(point).all():
            raise ValueError("invalid_goal")
        if not any(
            abs(z - point[2]) < 0.45
            for z in self.road.levels(*point[:2], mode="walk", surface="pavement")
        ):
            raise ValueError("unreachable_goal")
        return point

    def pavement_below(self, eye):
        levels = self.road.levels(*eye[:2], mode="walk", surface="pavement")
        return [z for z in levels if 0.85 < eye[2] - z < 2.55 or (
            .65 < eye[2] - z <= .85 and self.surface.supports_camera_level(eye, z)
        )]

    def reset_visual_continuity(self):
        if hasattr(self, "recovery_search"):
            self.recovery_search.reset()
        self.camera_turn = None
        self.failed_origin = None
        self.previous = self.last_visual_fix = self.arrival = self.motion_origin = None
        self.progress_at = self.recovery_waypoint = None
        self.alignment_heading = self.alignment_started = None
        self.forward_target = None
        self.next_anchor_search = -math.inf
        self.reference_track.clear()
        self.cancel_plan()

    def cancel_plan(self):
        if self.pending_plan is not None:
            future, _ = self.pending_plan
            future.cancel()
            self.pending_plan = None
            self.last_plan = -math.inf

    def prepare_initial_turn(self, reply, mesh, now, media):
        if self.initial_turn_ready:
            return reply
        if reply["reason"] == "walking":
            self.initial_turn_ready = True
        if reply["reason"] != "walk_aligning" or abs(reply["lookRadians"]) < .45:
            return reply
        if self.initial_turn_deadline is None:
            self.initial_turn_deadline = now + 22
            self.initial_turn_attempts = mesh["attempts"] if mesh else 0
        if (reply["pose"]["supports"] >= 60 or now >= self.initial_turn_deadline
                or not mesh or mesh["failed"] or mesh["attempts"] - self.initial_turn_attempts >= 2):
            self.initial_turn_ready = True
            return reply
        # Give the first large turn a view with enough 3D points to survive
        # rotation. Keep the path and keep receiving images during warmup.
        self.progress_at = media
        return dict(reply, reason="confirming_position", lookRadians=0., stick=[0., 0.],
                    posePreparation="initial_turn", preparationMs=round(1000 * (self.initial_turn_deadline-now)))

    def continue_camera_turn(self, gray, now, reply):
        pose = reply["pose"]
        if reply["reason"] == "walk_aligning" and pose and pose.get("focalAt640"):
            self.camera_turn = RouteCameraTurn(gray, pose, reply["lookRadians"], now)
        elif self.camera_turn is not None and reply["reason"] == "position_unknown" and self.path is not None:
            remaining = self.camera_turn.remaining(gray, now)
            if remaining is None:
                self.camera_turn = None
            elif abs(remaining) > .24:
                return dict(reply, reason="walk_turn_tracking", lookRadians=remaining)
        else:
            self.camera_turn = None
        return reply

    def find_path(self, eye, goal):
        ground = self.pavement_below(eye)
        if len(ground) > 1:
            return "walk_start_not_on_pavement", None, (), None, ()
        if ground:
            start = [float(eye[0]), float(eye[1]), ground[0]]
            start_options = chain([(None, start)], self.last_stop_connector(start))
        else:
            start_options = islice(self.surface.pavement_entries(eye, goal), 4)
        failure = "walk_start_not_on_pavement"
        fallback = None
        for connector, start in start_options:
            failure = "walk_path_unavailable"
            result = plan(self.road, [start, goal], "walk", None, surface="crossings")
            if result["status"] != "complete":
                if result.get("reason") == "surface_unconfirmed":
                    failure = "walk_surface_unconfirmed"
                    if fallback is None:
                        fallback = connector, start
                continue
            route = self.accept_path(result["legs"][0], connector, start)
            if route is not None:
                return route
        if fallback is not None and isinstance(getattr(self.road, "material_overlay", None), str):
            connector, start = fallback
            try:
                result = plan(self.road, [start, goal], "walk", None, surface="sidewalk_or_shoulder")
            except OSError:
                result = {"status": "unavailable"}
            if result["status"] == "complete":
                route = self.accept_path(result["legs"][0], connector, start)
                if route is not None:
                    return route
            failure = "walk_surface_unconfirmed"
        return failure, None, (), None, ()

    def accept_path(self, leg, connector, start):
        path = leg["path"]
        if connector is not None:
            if math.dist(start, path[0]) >= 0.45:
                return None
            path = [connector, start, *path]
        entry = np.asarray([connector, start], float) if connector is not None else None
        crossings, shoulders = (
            tuple(np.asarray(strip.get("path", [strip["entry"], strip["exit"]]), float)
                  for strip in leg.get(section, ()))
            for section in ("crossings", "shoulders")
        )
        path = np.asarray(path, float)
        if entry is None and not crossings and not shoulders and len(path) > 8:
            path = self.surface.straighten_pavement(path)
        return "planning_walk", path, crossings, entry, shoulders

    def last_stop_connector(self, start):
        if not self.stop_index:
            return
        target = self.stops[self.stop_index - 1]
        if (
            0.05 < math.dist(start[:2], target[:2]) <= 0.9
            and abs(start[2] - target[2]) <= 0.18
            and self.surface.crossings_on([start, target]) == []
            and self.surface.step_supported(np.asarray(start), target)
        ):
            yield start, target.tolist()

    def initial_path(self, eye, now, reply):
        if self.pending_plan is not None:
            future, origin = self.pending_plan
            if not future.done():
                return dict(reply, reason="planning_walk")
            self.pending_plan = None
            if math.dist(eye, origin) > 0.55:
                self.last_plan = -math.inf
                return dict(reply, reason="planning_walk")
            result = future.result()
        else:
            if self.failed_origin is not None:
                stamp, start, stop, reason = self.failed_origin
                if now-stamp < 20 and self.stop_index == stop and math.dist(eye,start) < .3:
                    return dict(reply, reason=reason)
                self.failed_origin = None
            if now - self.last_plan < 1.5:
                return dict(reply, reason="planning_walk")
            self.last_plan = now
            goal = self.goal.tolist()
            if self.plan_executor is not None:
                origin = eye.copy()
                self.pending_plan = self.plan_executor.submit(self.find_path, origin, goal), origin
                return dict(reply, reason="planning_walk")
            result = self.find_path(eye, goal)
        reason, points, self.crossings, self.entry, self.shoulders = result
        if points is None:
            if reason in ("walk_surface_unconfirmed", "walk_path_unavailable"):
                self.failed_origin = now, eye.copy(), self.stop_index, reason
            return dict(reply, reason=reason)
        self.path = points[np.r_[True, np.linalg.norm(np.diff(points[:, :2], axis=0), axis=1) > 1e-4]]
        self.segments = np.diff(self.path, axis=0)
        self.distances = np.linalg.norm(self.segments[:, :2], axis=1)
        self.arc = np.r_[0, np.cumsum(self.distances)]
        self.path_points = self.path.tolist()
        self.station = 0.0
        self.progress_station = 0.0
        self.progress_at = now
        self.alignment_heading = self.alignment_started = None
        self.recovery_waypoint = None
        self.forward_target = None
        self.next_corner_escape = -math.inf
        return dict(reply, reason=reason, path=self.path_points, remaining=float(self.arc[-1]))

    def route_projection(self, eye):
        """Search the current stretch, even when a later leg visually crosses it."""
        first = max(0, int(np.searchsorted(self.arc, self.station - 4, side="right")) - 1)
        last = min(len(self.segments), int(np.searchsorted(self.arc, self.station + 6, side="right")))
        starts = self.path[first:last]
        directions = self.segments[first:last]
        lengths = self.distances[first:last]
        u = np.clip(
            np.sum((eye[:2] - starts[:, :2]) * directions[:, :2], axis=1) / lengths**2,
            0, 1,
        )
        projected = starts + u[:, None] * directions
        distances = np.linalg.norm(projected[:, :2] - eye[:2], axis=1)
        lift = eye[2] - projected[:, 2]
        allowed = (lift > .85) & (lift < 2.55)
        for index in np.flatnonzero((lift > .65) & (lift <= .85) & (distances <= 1.35)):
            allowed[index] = self.surface.supports_camera_level(eye, projected[index, 2])
        distances[~allowed] = np.inf
        index = int(np.argmin(distances))
        if distances[index] > 1.35:
            return None
        self.station = float(self.arc[first + index] + u[index] * lengths[index])
        return projected[index], projected[max(0, index - 1) : index + 2, :2]

    def note_survey_frame(self, clock, now):
        # After a new visual fix, measure the handoff gap from its image.
        # Comparing against the pre-survey /frame would immediately discard it.
        latest = self.reference_track.frame
        if latest is not None and latest[0] == now:
            self.last_media_time = clock
            self.frame_received = now
            self.rewound_frame = None

    def accept_frame_clock(self, clock, now):
        """Ignore repeated frames and require fresh evidence after a clock reset."""
        last = self.last_media_time
        if last is None or clock > last:
            self.rewound_frame = None
            return True
        if last - clock <= 0.6:
            self.rewound_frame = None
            return False
        candidate = self.rewound_frame
        if candidate is not None:
            previous_clock, received = candidate
            if 0 < clock - previous_clock <= 0.6 and now - received <= 1.2:
                self.rewound_frame = None
                self.reset_visual_continuity()
                return True
        self.rewound_frame = (clock, now)
        return False

    def broad_search_due(self, now, frame_time):
        # Give consecutive frames a chance to recover locally. A full search on
        # the first missed frame blocks the input loop from seeing those frames.
        return now >= self.next_search and (
            self.last_visual_fix is None or frame_time - self.last_visual_fix[0] >= 0.35
        )

    def recent_navigation_anchor(self, now):
        if self.last_navigation_anchor is not None:
            stamp, eye = self.last_navigation_anchor
            if now - stamp <= 20:
                return eye
        return None

    def decide(self, pose, now):
        alignment_heading, self.alignment_heading = self.alignment_heading, None
        reply = dict(
            mode="walk",
            stick=[0.0, 0.0],
            lookRadians=0.0,
            reason="position_unknown",
            pose=pose,
            remaining=None,
            stopIndex=self.stop_index,
        )
        if self.path is not None:
            reply["path"] = self.path_points
        if self.arrived:
            return dict(reply, reason="arrived", remaining=0.0)
        if pose is None:
            # A brief miss releases the stick. Keep the prior pose only to
            # validate the next fresh fix. No command uses the retained pose.
            if self.previous is None or now - self.previous[0] > 1.2:
                self.previous = None
            self.pose_missed = True
            self.arrival = None
            if self.motion_origin and now - self.motion_origin[0] > 1.2:
                self.motion_origin = None
            return reply
        eye = np.asarray(pose["eye"], dtype=float)
        heading = pose["heading"]
        prior = self.previous
        recovering_pose = self.pose_missed
        self.pose_missed = False
        self.previous = now, eye, heading
        if not prior or not 0 < now - prior[0] <= 1.2:
            self.arrival = self.motion_origin = None
            return dict(reply, reason="confirming_position")
        dt = now - prior[0]
        change = math.dist(eye, prior[1])
        turn = math.remainder(heading - prior[2], math.tau)
        if change > 0.42 + 3.8 * dt or abs(turn) > 0.23 + 2.6 * dt:
            self.arrival = self.motion_origin = None
            return dict(reply, reason="confirming_position")
        if recovering_pose and (change > 0.55 or abs(turn) > 0.40):
            self.arrival = self.motion_origin = None
            return dict(reply, reason="confirming_position")
        speed = change / dt
        if self.path is None:
            return self.initial_path(eye, now, reply)
        if len(self.segments):
            projection = self.route_projection(eye)
            if projection is None:
                self.path = self.motion_origin = self.arrival = None
                return dict(reply, path=[], reason="walk_outside_path")
            remaining = float(self.arc[-1] - self.station)
        else:
            projection, remaining = None, 0.0
        last_stop = self.stop_index == len(self.stops) - 1
        if (
            remaining <= 1.35
            and math.dist(eye[:2], self.goal[:2]) <= 0.9
            and (0.85 < eye[2] - self.goal[2] < 2.55 or (
                .65 < eye[2] - self.goal[2] <= .85 and self.surface.supports_camera_level(eye, self.goal[2])
            ))
            and (last_stop or len(self.pavement_below(eye)) == 1)
        ):
            self.motion_origin = None
            if speed > 1.0 or self.arrival is None:
                self.arrival = now
            if now - self.arrival < 0.38:
                return dict(reply, reason="stopping", remaining=0.0)
            if last_stop:
                self.arrived = True
                return dict(reply, reason="arrived", remaining=0.0)
            self.stop_index += 1
            self.goal = self.stops[self.stop_index]
            self.previous = None
            self.arrival = self.path = self.entry = None
            self.crossings = ()
            self.shoulders = ()
            self.last_plan = -math.inf
            self.last_edge_replan = None
            self.stall_replan = None
            return dict(reply, reason="planning_walk", path=[], stopIndex=self.stop_index)
        self.arrival = None
        if projection is None:
            self.path = None
            return dict(reply, reason="walk_path_unavailable")
        closest, lane = projection
        start = np.array([*eye[:2], closest[2]])
        if self.station >= self.progress_station + 0.35 or self.progress_at is None:
            self.progress_station, self.progress_at = self.station, now
            self.alignment_started = None
        if alignment_heading is not None and change <= .35 and self.alignment_started is not None:
            before = abs(math.remainder(alignment_heading - prior[2], math.tau))
            after = abs(math.remainder(alignment_heading - heading, math.tau))
            if before - after >= .055 and now - self.alignment_started <= 12:
                # A verified turn toward the next leg makes progress with the stick released.
                self.progress_at = now
        if now - self.progress_at >= 8:
            # Camera turns and local back-and-forth can keep the stick
            # watchdog quiet without actually advancing along the route.
            if self.stall_replan is not None and math.dist(eye[:2], self.stall_replan) <= 1.35:
                return dict(reply, reason="no_motion", remaining=remaining)
            self.stall_replan = eye[:2].copy()
            self.path = self.motion_origin = None
            self.last_plan = -math.inf
            return dict(reply, reason="planning_walk", path=[], remaining=remaining)
        if self.motion_origin and math.dist(self.motion_origin[1], eye[:2]) >= 0.35:
            self.motion_origin = None
        stalled = 0 if self.motion_origin is None else now - self.motion_origin[0]

        def point_at(lookahead):
            target = min(self.arc[-1], self.station + lookahead)
            index = min(len(self.segments) - 1, int(np.searchsorted(self.arc, target, side="right")) - 1)
            fraction = (target - self.arc[index]) / self.distances[index]
            return self.path[index] + self.segments[index] * fraction

        def reachable(end):
            return (
                math.dist(start[:2], end[:2]) >= 0.05
                and self.surface.sweep_route(start, end, self.crossings, self.entry, shoulders=self.shoulders)
                and self.surface.step_supported(start, end)
            )

        def nearby_step(turns):
            # Small steer-around within the corridor. A floor-only sweep can
            # otherwise cut the corner of a walk polygon and hold the stick still.
            forward = point_at(0.55) - start
            angle = math.atan2(forward[1], forward[0])
            for turn in turns:
                bearing = angle + turn
                offset = np.array([0.5 * math.cos(bearing), 0.5 * math.sin(bearing), 0.0])
                proposed = start + offset
                if np.linalg.norm(lane - proposed[:2], axis=1).min() <= 0.65 and reachable(proposed):
                    return proposed
            return None

        def corner_escape():
            # Back out of the eroded inside edge before trying the bend again.
            # Both the lateral step and its exit must be walkable.
            forward = point_at(1.05)
            direction = forward - start
            angle = math.atan2(direction[1], direction[0])
            for turn in (-1.55, 1.55, -2.12, 2.12, -2.65, 2.65):
                bearing = angle + turn
                offset = np.array([0.24 * math.cos(bearing), 0.24 * math.sin(bearing), 0.0])
                side = start + offset
                if (
                    np.linalg.norm(lane - side[:2], axis=1).min() <= 0.65
                    and reachable(side)
                    and self.surface.sweep_route(side, forward, self.crossings, self.entry, shoulders=self.shoulders)
                    and self.surface.step_supported(side, forward)
                ):
                    return side
            return None

        recovering = stalled >= 0.9
        aim = self.recovery_waypoint
        if aim is not None and (math.dist(start[:2], aim[:2]) < 0.09 or not reachable(aim)):
            self.recovery_waypoint = aim = None
        if self.entry is not None:
            curb = self.entry[-1]
            near_curb = math.dist(start[:2], curb[:2]) <= 0.14
            beyond_curb = self.station >= math.dist(self.entry[0][:2], curb[:2])
            forward = point_at(0.55)
            if self.pavement_below(eye) and (near_curb or (
                beyond_curb and self.surface.sweep_route(start, forward, self.crossings, None, shoulders=self.shoulders)
                and self.surface.step_supported(start, forward)
            )):
                self.entry = None
            else:
                # Finish leaving the road before looking ahead around the bend.
                # Otherwise a longer target can cut back across the asphalt.
                aim = next((point for point in (curb, (start + curb) / 2) if reachable(point)), None)
                if aim is None:
                    return dict(reply, reason="walk_clearance_unknown", remaining=remaining)
        # Near a mesh edge, several valid samples can alternate as the camera
        # moves a few centimetres. Retain a short verified target until it is
        # reached or its clearance changes. Recovery maneuvers can replace it.
        if aim is None and not recovering and self.forward_target is not None:
            previous_station, target = self.forward_target
            offset = target[:2] - start[:2]
            forward = point_at(.55)[:2] - closest[:2]
            distance = float(np.linalg.norm(offset))
            # After passing a short target to one side, its bearing can swing
            # across the sidewalk even though the next route segment is straight.
            ahead = np.dot(offset, forward) > .7 * distance * np.linalg.norm(forward)
            if self.station - previous_station < .55 and distance > .24 and ahead and reachable(target):
                aim = target
        if aim is None and recovering:
            # A small camera-position error can put the pose on the opposite side
            # of a nav-mesh edge. Try a different direction when motion stays flat.
            turns = (-0.65, 0.65, -0.9, 0.9)
            side = min(3, int((stalled - 0.9) / 0.9))
            aim = nearby_step(turns[side:] + turns[:side])
        if aim is None:
            preferred = (point_at(distance) for distance in (1.75, 1.05, 0.55, 0.3))
            aim = next((point for point in preferred if reachable(point)), None)
        if aim is None:
            aim = nearby_step((0.22, -0.22, 0.44, -0.44))
        if aim is None:
            # At a sharp turn the next polygon may begin less than 30 cm
            # ahead. Reach the inside of the bend before steering across it.
            short_targets = (point_at(distance) for distance in (0.15, 0.08))
            aim = next((point for point in short_targets if reachable(point)), None)
        can_recover_corner = aim is None or (stalled >= 2.7 and self.entry is None)
        if can_recover_corner and now - self.progress_at >= 3.0 and now >= self.next_corner_escape:
            # Do not initiate a side step while merely aligning to an open
            # path. A recovery requires blocked geometry or attempted motion.
            escape = corner_escape()
            if escape is not None:
                self.recovery_waypoint = aim = escape
            self.next_corner_escape = now + 3.0
        if aim is None:
            # A lost steering solution inside a certified strip needs a fresh
            # fix. A pavement-only replan from this point would reject the
            # crossing or shoulder the planner explicitly approved.
            certified = on_verified_samples(closest, self.crossings) or on_verified_samples(closest, self.shoulders)
            if not certified and (self.last_edge_replan is None or math.dist(eye[:2], self.last_edge_replan) > 0.5):
                ground = self.surface.ground_support(eye, 1.55)
                if ground is not None and (not ground.on_mesh or not self.pavement_below(eye)):
                    self.last_edge_replan = eye[:2].copy()
                    self.path = self.motion_origin = None
                    return dict(reply, path=[], reason="walk_outside_path")
            return dict(reply, reason="walk_clearance_unknown", remaining=remaining)
        delta = aim - start
        self.forward_target = self.station, aim
        target_heading = math.atan2(delta[1], delta[0])
        error = math.remainder(target_heading - heading, math.tau)
        if abs(error) > 0.24:
            self.alignment_heading = target_heading
            if self.alignment_started is None:
                self.alignment_started = now
            if self.motion_origin is not None:
                # A stationary camera turn is part of the maneuver, not a rejected walking step.
                attempted_at, origin = self.motion_origin
                self.motion_origin = attempted_at + dt, origin
            return dict(reply, reason="walk_aligning", lookRadians=error, headingError=error, remaining=remaining,
                        aim=aim.tolist())
        if self.motion_origin is None:
            self.motion_origin = now, eye[:2].copy()
        pace_limit = 0.18 if self.entry is not None else 0.25 if recovering else 0.35
        pace = min(pace_limit, max(0.15, 0.26 * remaining)) * (
            1 - 0.32 * abs(error)
        )
        distance_to_aim = math.hypot(*delta[:2])
        # A short verified target must limit the entire command, including
        # the approach to a bend. At the nominal 200 ms cadence a full
        # stick can cover about 1.6 m in the offline walking model.
        pace = min(pace, distance_to_aim / (8 * max(0.20, min(dt, 0.30))))
        return dict(
            reply,
            reason="walking",
            headingError=error,
            remaining=remaining,
            aim=aim.tolist(),
            stick=[-pace * math.sin(error), -pace * math.cos(error)],
        )

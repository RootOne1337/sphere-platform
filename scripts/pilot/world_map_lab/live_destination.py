"""Loopback goal navigation for the real-game RGB stream. The web client owns device input."""

import argparse
import hashlib
import json
import math
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from itertools import combinations
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import urlopen

import cv2
import numpy as np
from PIL import Image

from scripts.pilot.world_map_lab.destination_detail import StreetTiles
from scripts.pilot.world_map_lab.destination_itinerary import plan
from scripts.pilot.world_map_lab.destination_tiles import DestinationTiles
from scripts.pilot.world_map_lab.live_destination_atlas import SIZE, Locator, MenuBackdrop
from scripts.pilot.world_map_lab.pedestrian_surface import FootSurface
from scripts.pilot.world_map_lab.scooter_road_access import RoadAccess
from scripts.pilot.world_map_lab.start_live_destination import code_digest
from scripts.pilot.world_map_lab.world_scene_acquisition import WorldAcquisition
from scripts.pilot.world_map_lab.world_survey_clip import PositionSurvey, SurveyMap
from scripts.pilot.world_map_lab.walk_frame_archive import (
    WalkFrameArchive, walking_attempt_bundle, walking_history, write_walk_references,
)
from scripts.pilot.world_map_lab.stationary_walk_views import StationaryWalkViews
from scripts.pilot.world_map_lab.source_block_locator import FrameSearch, SourceBlockLocator, WalkRecoverySearch
from scripts.pilot.world_map_lab.source_pavement_support import PlannerSupportedFootSurface
from scripts.pilot.world_map_lab.world_walk_trip import WalkTrip, project_walk_actor


def decode_world_frame(raw, *, detailed, max_width=640):
    sizes = (SIZE, (1280, 720), (1920, 1080)) if detailed else (SIZE,)
    try:
        with Image.open(BytesIO(raw)) as frame:
            if frame.format != "JPEG" or frame.size not in sizes:
                raise ValueError("invalid_frame")
            # Request JPEG luminance directly at the encoded size. The calibrated
            # 640x360 image still uses the same area resampling.
            frame.draft("L", frame.size)
            gray = frame if frame.mode == "L" else frame.convert("L")
            width = min(gray.width, max_width)
            size = (width, width * 9 // 16)
            return np.asarray(gray if gray.size == size else gray.resize(size, Image.Resampling.BOX))
    except (OSError, Image.DecompressionBombError) as error:
        raise ValueError("invalid_frame") from error


def nearby_pavement_goal(road, surface, x, y):
    """Resolve a sub-metre mesh gap only along one continuous paved surface."""
    for radius in (0.25, 0.5):
        candidates = []
        for direction in range(8):
            angle = math.pi * direction / 4
            sx, sy = x + radius * math.cos(angle), y + radius * math.sin(angle)
            levels = road.levels(sx, sy, mode="walk", surface="pavement")
            if len(levels) != 1:
                continue
            z = levels[0]
            if surface.paved_route([[x, y, z], [sx, sy, z]]):
                candidates.append((sx, sy, z))
        if candidates:
            if max(p[2] for p in candidates) - min(p[2] for p in candidates) > 0.2:
                return None
            return dict(point=list(candidates[0]), distance=radius)
    return None


class RoadMap:
    def __init__(self, base):
        if urlsplit(base).hostname != "127.0.0.1":
            raise ValueError("expected local road planner")
        self.base = base.rstrip("/")
        world = self.query("world")
        self.meta = world["drive"]
        self.walk_meta = world["walk"]
        self.material_overlay = world.get("pedestrianMaterialOverlay")

    def query(self, name, **params):
        timeout = 4
        if params.get("mode") == "taxi":
            timeout = 45
        elif name == "path" and params.get("surface") in ("crossings", "sidewalk_or_shoulder"):
            timeout = 12
        with urlopen(
            self.base + "/api/" + name + "?" + urlencode(params),
            timeout=timeout,
        ) as response:
            return json.load(response)

    def levels(self, x, y, mode="drive", *, surface=None):
        params = {"surface": surface} if surface else {}
        return self.query("levels", mode=mode, x=x, y=y, **params)["levels"]

    def route(self, start, goal):
        def fmt(p):
            return ",".join(format(x, ".6f") for x in p)

        return self.query("path", mode="drive", start=fmt(start), end=fmt(goal))


class Trip:
    def __init__(self, road, goal, covers, *, access=None, local_covers=None):
        self.road = road
        self.goal = np.asarray(goal, dtype=float)
        if self.goal.shape != (3,) or not np.isfinite(self.goal).all():
            raise ValueError("invalid_goal")
        levels = road.levels(*self.goal[:2])
        if not any(abs(z - self.goal[2]) < 0.4 for z in levels):
            raise ValueError("unreachable_goal")
        self.covers = covers
        self.access = access
        self.local_covers = local_covers
        self.pending_access = None
        self.access_origin = None
        self.access_m = 0.0
        self.progressive = False
        self.extend_visual = False
        if not covers([self.goal]):
            raise ValueError("outside_visual_coverage")
        self.next_stops = []
        self.stop_index = 0
        self.previous = None
        self.path = None
        self.last_media_time = None
        self.motion_origin = None
        self.last_sequence = -1
        self.last_use = time.monotonic()
        self.steering = 0.0
        self.arrived = False
        self.arrival_time = None

    def decide(self, pose, now):
        self.extend_visual = False
        neutral = dict(
            pedal="coast", steering=0.0, reason="position_unknown", pose=pose, remaining=None
        )
        if self.arrived:
            if not self.next_stops:
                return dict(neutral, reason="arrived")
            self.goal = np.asarray(self.next_stops.pop(0), dtype=float)
            self.stop_index += 1
            self.previous = self.path = self.motion_origin = self.arrival_time = None
            self.pending_access = self.access_origin = None
            self.arrived = False
            self.steering = 0.0
        if pose is None:
            self.previous = None
            self.steering = 0.0
            self.motion_origin = None
            self.arrival_time = None
            return neutral
        eye = np.asarray(pose["eye"])
        previous = self.previous
        self.previous = (now, eye, pose["heading"])
        if previous is None:
            self.motion_origin = self.arrival_time = None
            return dict(neutral, reason="confirming_position")
        dt = now - previous[0]
        change = math.dist(eye, previous[1])
        turn = math.remainder(pose["heading"] - previous[2], 2 * math.pi)
        if not 0 < dt <= 1.2 or change > 0.8 + 16 * dt or abs(turn) > 0.35 + dt:
            self.motion_origin = None
            self.arrival_time = None
            return dict(neutral, reason="confirming_position")
        speed = change / dt
        if self.path is None or self.distance_from_path(eye)[0] > 3.0:
            self.path = None
            levels = self.road.levels(*eye[:2])
            options = [z for z in levels if 0.1 < eye[2] - z < 3.5]
            if len(options) > 1 or (levels and not options):
                self.path = None
                return dict(neutral, reason="road_level_unknown")
            # A camera can sit centimetres outside a raster cell at the curb.
            # Query the mesh, then verify the actual polygon landing and elevation.
            ground = [*eye[:2], options[0] if options else eye[2] - 1.45]
            result = self.road.route(ground, self.goal)
            path = np.asarray(result.get("path", []), float)
            joined = bool(
                len(path)
                and math.dist(path[0], ground) <= 2.5
                and math.dist(path[-1], self.goal) <= 2.5
            )
            on_surface = bool(
                options
                or (
                    joined
                    and math.dist(path[0, :2], eye[:2]) <= 0.4
                    and 0.6 < eye[2] - path[0, 2] < 2.6
                )
            )
            if not on_surface and not levels and self.access is not None:
                if self.pending_access is None or math.dist(eye, self.access_origin) > 2:
                    if self.pending_access is not None and not self.pending_access.done():
                        return dict(neutral, reason="road_level_unknown")
                    self.access_origin = eye.copy()
                    self.pending_access = self.access.executor.submit(
                        self.access.find, eye.copy(), self.goal.copy()
                    )
                if not self.pending_access.done():
                    return dict(neutral, reason="confirming_position")
                result = self.pending_access.result()
                if not result:
                    return dict(neutral, reason="road_level_unknown")
                path = np.asarray(result["path"], float)
                self.access_m = result["accessMeters"]
            elif result["status"] != "complete":
                return dict(neutral, reason="no_road_path" if options else "road_level_unknown")
            elif not joined:
                return dict(neutral, reason="endpoint_off_road")
            elif not on_surface:
                return dict(neutral, reason="road_level_unknown")
            else:
                self.access_m = 0.0
            self.progressive = not self.covers(path)
            if self.progressive and not self.local_covers:
                return dict(neutral, reason="outside_visual_coverage")
            self.path = path[
                np.r_[True, np.linalg.norm(np.diff(path[:, :2], axis=0), axis=1) > 1e-4]
            ]
            if len(self.path) > 1:
                self.ds = np.linalg.norm(np.diff(self.path[:, :2], axis=0), axis=1)
                self.arc = np.r_[0, np.cumsum(self.ds)]
        if (
            (len(self.path) == 1 or self.arc[-1] - self.distance_from_path(eye)[1] < 3.5)
            and abs(eye[2] - self.goal[2] - 1.45) < 2
            and np.linalg.norm(eye[:2] - self.goal[:2]) <= 2.7
        ):
            if speed > 1.2:
                self.arrival_time = None
            elif self.arrival_time is None:
                self.arrival_time = now
            self.arrived = self.arrival_time is not None and now - self.arrival_time > 0.7
            return dict(
                neutral,
                pedal="coast" if self.arrived or speed < 0.8 else "brake",
                reason="waypoint_reached"
                if self.arrived and self.next_stops
                else "arrived"
                if self.arrived
                else "stopping",
                remaining=0.0,
            )
        self.arrival_time = None
        if len(self.path) < 2:
            return dict(neutral, reason="endpoint_off_road")
        cross, station, seg = self.distance_from_path(eye)
        if cross > 3.0:
            return dict(neutral, reason="outside_path")
        remaining = float(self.arc[-1] - station)
        if self.progressive:
            horizon = min(self.arc[-1], station + max(5, 3 + 0.7 * speed + speed**2 / 8))
            ahead_stations = np.linspace(
                station, horizon, max(2, math.ceil((horizon - station) / 1.5) + 1)
            )
            envelope = np.column_stack(
                [np.interp(ahead_stations, self.arc, col) for col in self.path.T]
            )
            future = min(self.arc[-1], station + 14)
            future_point = [np.interp(future, self.arc, col) for col in self.path.T]
            self.extend_visual = not self.local_covers([future_point])
            if not self.local_covers(envelope):
                self.extend_visual = True
                self.motion_origin = None
                if speed > 0.8:
                    return dict(neutral, reason="stopping", pedal="brake", remaining=remaining)
                return dict(neutral, reason="outside_visual_coverage", remaining=remaining)
        # Stop the lookahead at sharp bends instead of cutting across the inside corner.
        ahead = min(self.arc[-1], station + max(2.5, min(7.0, 2.5 + speed * 0.5)))
        for i in range(seg, min(len(self.ds) - 1, np.searchsorted(self.arc, ahead))):
            before, after = np.diff(self.path[i : i + 3, :2], axis=0)
            if (
                before @ after < 0.8 * self.ds[i] * self.ds[i + 1]
                and self.arc[i + 1] - station > 1.5
            ):
                ahead = min(ahead, self.arc[i + 1])
                break
        aim = np.array([np.interp(ahead, self.arc, col) for col in self.path[:, :2].T]) - eye[:2]
        error = math.remainder(math.atan2(aim[1], aim[0]) - pose["heading"], 2 * math.pi)
        if abs(error) > 1.45:
            return dict(neutral, reason="turnaround_required", remaining=remaining)
        steer = float(np.clip(-error * 0.75, -0.35, 0.35))
        steer = self.steering + float(np.clip(steer - self.steering, -1.3 * dt, 1.3 * dt))
        self.steering = steer
        target = min(10.0, max(1.0, remaining * 0.55)) / (1 + 2 * abs(error))
        if self.progressive:
            target = min(target, 2.0 if station < self.access_m else 3.5)
        pedal = "brake" if speed > target + 1.2 else "throttle" if speed < target - 0.3 else "coast"
        if pedal == "throttle":
            if self.motion_origin is None or math.dist(self.motion_origin[1], eye[:2]) >= 0.8:
                self.motion_origin = (now, eye[:2].copy())
            elif now - self.motion_origin[0] >= 3.5:
                return dict(neutral, reason="no_motion", remaining=remaining)
        else:
            self.motion_origin = None
        return dict(neutral, pedal=pedal, steering=steer, reason="following", remaining=remaining)

    def distance_from_path(self, eye):
        if len(self.path) < 2:
            return math.dist(self.path[0, :2], eye[:2]), 0.0, 0
        seg = np.diff(self.path[:, :2], axis=0)
        u = np.clip(np.sum((eye[:2] - self.path[:-1, :2]) * seg, axis=1) / self.ds**2, 0, 1)
        xy = self.path[:-1, :2] + u[:, None] * seg
        ground = self.path[:-1, 2] + u * np.diff(self.path[:, 2])
        delta = np.linalg.norm(xy - eye[:2], axis=1)
        i = int(np.argmin(delta + np.maximum(0, np.abs(ground + 1.45 - eye[2]) - 1.4) * 3))
        if abs(ground[i] + 1.45 - eye[2]) > 2.0:
            return math.inf, 0.0, i
        return float(delta[i]), float(self.arc[i] + u[i] * self.ds[i]), i


def probe_atlases(
    gray, main, districts, *, observed=None, include_main=True, inliers=None,
    camera=None, proposals=None,
):
    # All indexes use the same RootSIFT representation and normalized image size.
    if observed is None:
        observed = main.describe(gray)
    found = []
    if observed is not None:
        indexes = [(None, main), *districts.items()] if include_main else districts.items()
        for name, bank in indexes:
            matches = {}
            options = {"inliers": matches} if inliers is not None else {}
            weak = None
            if camera is not None:
                options["camera"] = camera
            if proposals is not None and camera is not None and name is not None:
                weak = options["proposals"] = []
            pose = bank.locate_features(gray, *observed, **options)
            if weak:
                proposals.extend(
                    item for item in weak if bank.covers([[*item["eye"][:2], item["eye"][2] - 1.45]])
                )
            if pose is not None:
                x, y, z = pose["eye"]
                if bank.covers([[x, y, z - 1.45]]):
                    found.append((dict(pose=pose, district=name), matches))
    for i, (first, _) in enumerate(found):
        for second, _ in found[i + 1 :]:
            a, b = first["pose"], second["pose"]
            if math.dist(a["eye"], b["eye"]) > 1.0 or math.cos(
                a["heading"] - b["heading"]
            ) < math.cos(math.radians(5)):
                return dict(pose=None, district=None, ambiguous=True)
    # Overlapping source grids can recognize the very same street camera.
    best, matches = max(
        found, key=lambda item: item[0]["pose"]["supports"], default=(dict(pose=None, district=None), {})
    )
    if inliers is not None:
        inliers.update(matches)
    return dict(**best, ambiguous=False)


def probe_start_levels(road, eye, *, walking=False):
    x, y, z = eye
    eligible = {}
    for mode, minimum, maximum in (("drive", 0.1, 3.5), ("walk", 0.85, 2.55)):
        if walking and mode == "drive":
            eligible[mode] = None
            continue
        surfaces = {"surface": "pavement"} if mode == "walk" else {}
        try:
            valid = [
                level
                for level in road.levels(x, y, mode=mode, **surfaces)
                if minimum < z - level < maximum
            ]
        except (KeyError, ValueError, OSError):
            valid = []
        eligible[mode] = valid[0] if len(valid) == 1 else None
    return eligible


def walking_exposure(gray):
    histogram = np.bincount(gray.ravel(), minlength=256).cumsum()
    low, high = np.searchsorted(histogram, [gray.size * .03, gray.size * .97])
    if high - low < 8:
        return None
    gain = min(4.0, 180.0 / (high - low))
    levels = np.uint8(np.clip((np.arange(256) - low) * gain + 18, 0, 255))
    return cv2.LUT(gray, levels)


def probe_walking_atlases(
    gray, main, districts, weather, *, observed=None, inliers=None, camera=None, proposals=None,
):
    fix = probe_atlases(
        gray, main, districts, observed=observed, inliers=inliers, camera=camera, proposals=proposals,
    )
    if fix["pose"] is not None or fix["ambiguous"]:
        return fix, False
    if weather:
        # A reference built at dusk may already match the incoming tones.
        # Preserve those pixels before trying global exposure correction.
        fix = probe_atlases(
            gray, main, weather, observed=observed, include_main=False, inliers=inliers,
            camera=camera, proposals=proposals,
        )
        if fix["pose"] is not None or fix["ambiguous"]:
            return fix, False
    if not weather and not (camera is not None and districts and gray.mean() < 100):
        return fix, False
    adjusted = walking_exposure(gray)
    if adjusted is None:
        return fix, False
    return probe_atlases(
        adjusted, main, {**districts, **weather}, inliers=inliers, camera=camera, proposals=proposals,
    ), True


def walk_pose_plausible(previous, pose, clock):
    if previous is None:
        return True
    stamp, eye, heading = previous
    elapsed = clock - stamp
    return not 0 < elapsed <= 1.2 or (
        abs(pose["eye"][2] - eye[2]) <= .30 + .18 * elapsed
        and math.dist(pose["eye"], eye) <= .25 + 2.8 * elapsed
        and abs(math.remainder(pose["heading"] - heading, math.tau)) <= .23 + 2.6 * elapsed
    )


def track_archive_fix(track, gray, pose, points, previous, clock, now):
    if not pose:
        return None
    direct = walk_pose_plausible(previous, pose, clock)
    if not direct:
        stamp, eye, heading = previous
        # Two independent fits of the same street can disagree by a fraction
        # of a metre. Keep its measured 3D points for a fresh visual check.
        # This frame still reports unknown and cannot issue a walking command.
        if not (0 < clock - stamp <= .35 and pose["supports"] >= 60
                and math.dist(pose["eye"], eye) <= .9
                and abs(pose["eye"][2] - eye[2]) <= .35
                and abs(math.remainder(pose["heading"] - heading, math.tau)) <= .35):
            return None
    track.seed(gray, points.pop("bank"), pose, points, now)
    return pose if direct else None


def agreed_verified_walk_fix(verified, inliers):
    pose, label, bank, points = max(verified, key=lambda item: item[0]["supports"])
    poses = [candidate[0] for candidate in verified]
    if any(
        math.dist(first["eye"], second["eye"]) > 0.8
        or math.cos(first["heading"] - second["heading"]) < 0.99
        for first, second in combinations(poses, 2)
    ):
        return None, None
    if inliers is not None:
        inliers.update(points, bank=bank)
    return pose, label


def preview_origin(value):
    try:
        url = urlsplit(value)
        if url.port and value == f"http://127.0.0.1:{url.port}":
            return value
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("preview origin must be an exact IPv4 loopback URL with a port")


def serve(args):
    code_revision = code_digest()
    survey_worker = getattr(args, "survey_worker", None)
    if survey_worker is not None:
        survey_worker = Path(survey_worker).resolve(strict=True)
        if not getattr(args, "world_search_config", None):
            raise ValueError("survey worker requires world search configuration")
    road = RoadMap(args.planner)
    with args.atlas.open("rb") as f:
        atlas_digest = hashlib.file_digest(f, "sha256").hexdigest()
    locator = Locator(args.atlas, road.meta["placementRevision"])
    menu = menu_digest = None
    if args.menu_background:
        raw_menu = args.menu_background.read_bytes()
        with Image.open(BytesIO(raw_menu)) as image:
            menu = MenuBackdrop(np.asarray(image.convert("L")))
        menu_digest = hashlib.sha256(raw_menu).hexdigest()
    district_locators = {}
    district_digests = {}
    for label, file in getattr(args, "search_atlas", []):
        if not label.strip() or label in district_locators:
            raise ValueError("duplicate or empty district name")
        district = Locator(file, road.meta["placementRevision"])
        if district.meta.get("source") != "source-map-grid":
            raise ValueError("expected reference views rendered from the source map")
        district.configure_search_lenses(locator.k, args.search_hfov)
        district_locators[label] = district
        with open(file, "rb") as src:
            district_digests[label] = hashlib.file_digest(src, "sha256").hexdigest()
    weather_locators, weather_digests = {}, {}
    for label, file in getattr(args, "walk_weather_atlas", []):
        if not label.strip() or label in district_locators or label in weather_locators:
            raise ValueError("duplicate or empty walking weather atlas name")
        bank = Locator(file, road.meta["placementRevision"])
        if bank.meta.get("source") != "source-map-grid" or not bank.meta.get("independentScenery"):
            raise ValueError("walking weather atlases require independent source-map references")
        bank.configure_search_lenses(locator.k, args.search_hfov)
        weather_locators[label] = bank
        with open(file, "rb") as src:
            weather_digests[label] = hashlib.file_digest(src, "sha256").hexdigest()
    walking_banks = {**district_locators, **weather_locators}
    walking_references = {}
    for label, file in getattr(args, "walk_reference_atlas", []):
        if not label.strip() or label in walking_references:
            raise ValueError("duplicate or empty walking reference atlas name")
        bank = Locator(file, road.meta["placementRevision"])
        if (
            bank.meta.get("source") != "source-map-grid"
            or not bank.meta.get("independentScenery")
            or not bank.verified_views
        ):
            raise ValueError("walking reference atlases require verified source-map views")
        walking_references[label] = bank

    def walk_fix(gray, observed, *, inliers=None, proposals=None):
        return probe_walking_atlases(
            gray, locator, district_locators, weather_locators, observed=observed,
            inliers=inliers, camera=walk_camera, proposals=proposals if foreground_hints else None,
        )
    drive_regions = list(getattr(args, "drive_region", []))
    if len(set(drive_regions)) != len(drive_regions) or any(
        name not in district_locators or not district_locators[name].meta.get("independentScenery")
        for name in drive_regions
    ):
        raise ValueError("drive regions require distinct independent source-map surveys")
    drive_banks = {name: district_locators[name] for name in drive_regions}

    search_only = {
        name: bank for name, bank in district_locators.items() if name not in drive_banks
    }

    def covers(path):
        return locator.covers(path) or any(bank.covers(path) for bank in drive_banks.values())

    tiles = DestinationTiles(
        road.base,
        terrain_folder=getattr(args, "terrain_overview", None),
        map_revision=road.meta["placementRevision"],
        bounds=road.meta["bounds"],
    )
    texture_pack = getattr(args, "texture_pack", None) or args.detail_folder
    detail = (
        StreetTiles(texture_pack, args.water, road.meta["bounds"], road.meta["placementRevision"])
        if texture_pack and args.water
        else None
    )
    cv2.setNumThreads(3)
    lock = threading.Lock()
    sessions = {}
    origins = {args.origin, *getattr(args, "preview_origin", [])}
    log_dir = args.logs.resolve()
    log_dir.mkdir(parents=True, exist_ok=True)

    search_config = getattr(args, "world_search_config", None)
    source_backend = getattr(args, "source_knn_backend", "flann")
    source_index = getattr(args, "source_block_index", None)
    if not source_index and source_backend != "flann":
        raise ValueError("a source landmark search backend requires --source-block-index")
    global_search = (
        WorldAcquisition(
            search_config, log_dir / "world-search", road.base, road.meta["placementRevision"],
            resident_search=source_backend == "hip",
        )
        if search_config
        else None
    )
    walk_focal = global_search.cfg.get("walkFocalAt640") if global_search else None
    if source_index and walk_focal is None:
        raise ValueError("source landmark index requires walking camera calibration")
    source_blocks = (
        SourceBlockLocator(source_index, road.meta["placementRevision"], walk_focal, local_backend=source_backend)
        if source_index else None
    )
    if global_search and source_blocks and source_blocks.aliases is not None:
        global_search.cfg["placementAliases"] = Path(source_index) / "instances.npz"
    overlay = getattr(args, "pedestrian_material_overlay", None)
    overlay_signature = json.loads(Path(overlay).with_suffix(".json").read_bytes())["sha256"] if overlay else None
    if overlay and road.query("world").get("pedestrianMaterialOverlay") != overlay_signature:
        raise ValueError("pedestrian material mismatch between the walking controller and planner")
    foreground_hints = bool(global_search and global_search.cfg.get("foregroundHints") is True)
    walk_camera = None
    if walk_focal is not None:
        walk_camera = locator.k.copy()
        walk_camera[0, 0] = walk_camera[1, 1] = walk_focal

    def compatible_walk_lens(pose):
        if pose is None:
            return False
        return walk_focal is None or math.isclose(
            pose.get("focalAt640", math.nan), walk_focal, rel_tol=0.08,
        )

    avatar_feet = getattr(args, "walk_avatar_feet", None)
    if avatar_feet is not None and (
        not 0.35 <= avatar_feet[0] <= 0.65 or not 0.80 <= avatar_feet[1] <= 0.99
    ):
        raise ValueError("invalid normalized walking avatar feet")

    def walk_actor(pose):
        return project_walk_actor(road, pose, avatar_feet) if pose is not None else None

    if global_search and avatar_feet:
        global_search.recent_walk.project_actor = walk_actor
    access = RoadAccess(args.detail_folder, road) if global_search and args.detail_folder else None
    overlay = getattr(args, "pedestrian_material_overlay", None)
    surface_type = FootSurface
    if overlay and road.material_overlay == json.loads(Path(overlay).with_suffix(".json").read_bytes())["sha256"]:
        surface_type = PlannerSupportedFootSurface
    foot = (
        surface_type(args.detail_folder, road, check_visibility=False, material_overlay=overlay)
        if global_search and args.detail_folder
        else None
    )
    if foot is not None:
        global_search.recent_walk.ground_support = foot.ground_support

    def near_walk_fix(gray, *, inliers=None, descriptor_search=False, last_eye=None,
                      continuity=None, verified_search=True, observed=None):
        candidates = []
        verified = []
        for label, bank in walking_references.items():
            points = {}
            pose = (
                bank.locate_near_verified_view(gray, inliers=points, continuity=continuity)
                if verified_search else None
            )
            if compatible_walk_lens(pose) and bank.covers([[*pose["eye"][:2], pose["eye"][2] - 1.45]]):
                verified.append((pose, label, bank, points))
            elif descriptor_search and (last_eye is None or bank.covers(
                [[*last_eye[:2], last_eye[2] - 1.45]]
            )):
                candidates.append((label, bank))
        if not verified and candidates:
            features = observed if observed is not None else locator.describe(gray)
            if features is not None:
                for label, bank in candidates:
                    points = {}
                    pose = bank.locate_features(gray, *features, inliers=points, camera=walk_camera)
                    if pose is not None and bank.covers([[*pose["eye"][:2], pose["eye"][2] - 1.45]]):
                        verified.append((pose, label, bank, points))
        if verified:
            return agreed_verified_walk_fix(verified, inliers)
        if global_search and verified_search:
            pose = global_search.match_verified_view(gray, inliers=inliers)
            if compatible_walk_lens(pose):
                return pose, "Поиск по всей карте"
        return None, None

    def archived_fix(trip, gray, points):
        if trip is None or source_blocks is None:
            return None
        if not hasattr(trip, "archived_banks"):
            trip.archived_banks = []
            folder = log_dir / "walk-frame-samples"
            for file in sorted(folder.glob(f"*.{source_blocks.signature}.anchors.npz"), reverse=True)[:8]:
                try:
                    bank = Locator(file, road.meta["placementRevision"])
                    trip.archived_banks.append((bank, StationaryWalkViews(bank)))
                except (ValueError, OSError, KeyError) as exc:
                    print(f"Walking reference skipped: {file.name}: {exc}", flush=True)
        candidates = []
        now = time.monotonic()
        wide = now >= getattr(trip, "next_archive_sweep", 0)
        observed = None
        if wide:
            trip.next_archive_sweep = now + .65
        for bank, rotated in trip.archived_banks:
            matches = {}
            pose = bank.locate_near_verified_view(gray, inliers=matches)
            if pose is None and wide:
                if observed is None:
                    observed = rotated.features(gray)
                pose = rotated.locate(gray, bank.trace[0], inliers=matches, observed=observed)
            if pose and (source_blocks.aliases is None or source_blocks.aliases.competitor(pose, matches) is None):
                candidates.append((pose, "Проверенные ракурсы", bank, matches))
        return agreed_verified_walk_fix(candidates, points)[0] if candidates else None

    def recover_walk_image(trip, raw, gray, clock, now, points):
        if not hasattr(trip, "recovery_search"):
            trip.recovery_search = WalkRecoverySearch(recovery_executor)
        def lookup():
            matches = {}
            pose = archived_fix(trip, gray, matches)
            label = "archived_map_points"
            if pose is None and now >= getattr(trip, "next_background_region", 0):
                trip.next_background_region = now + 6
                observed = locator.describe(gray)
                pose, _ = near_walk_fix(gray, descriptor_search=True, observed=observed, inliers=matches)
                label = "verified_view"
                if pose is None and observed is not None:
                    hints = [] if foreground_hints else None
                    fix, _ = walk_fix(gray, observed, inliers=matches, proposals=hints)
                    if hints:
                        global_search.add_walk_proposals(raw, hints)
                    pose = fix["pose"]
                    if pose:
                        matches["bank"] = walking_banks.get(fix["district"], locator)
                        label = "regional_map"
                    elif not fix["ambiguous"]:
                        pose = global_search.match_walk_banks(
                            lambda bank, support: bank.locate_features(gray, *observed, inliers=support, camera=walk_camera),
                            matches,
                        )
                        label = "world_map"
            if compatible_walk_lens(pose) and "bank" in matches:
                return pose, matches.pop("bank"), matches, label
            return None

        pose, label = trip.recovery_search.observe(gray, clock, now, lookup, points)
        if pose and source_blocks.aliases and source_blocks.aliases.competitor(pose, points) is not None:
            points.clear()
            return None, None
        return pose, label

    def finish_archive(trip):
        archive = getattr(trip, "frame_archive", None)
        search = getattr(trip, "source_search", None)
        if archive is not None and search is not None and len(search.archive_views) >= 3:
            file = archive.path.with_suffix(f".{source_blocks.signature}.anchors.npz")
            frame_writer.submit(write_walk_references, file, list(search.archive_views), archive.revision, walk_focal)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, status, body):
            raw = json.dumps(body, allow_nan=False).encode()
            try:
                self.send_response(status)
                origin = self.headers.get("Origin")
                if origin in origins:
                    self.send_header("Access-Control-Allow-Origin", origin)
                    self.send_header("Vary", "Origin")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return

        def permitted(self):
            return (
                self.headers.get("Host") == f"127.0.0.1:{args.port}"
                and self.headers.get("Origin") in origins
            )

        def do_OPTIONS(self):
            if not self.permitted():
                return self.reply(403, dict(error="origin_denied"))
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", self.headers["Origin"])
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header(
                "Access-Control-Allow-Headers",
                "Content-Type, X-World-Session, X-Frame-Sequence, X-Frame-Media-Time",
            )
            self.send_header("Content-Length", "0")
            self.end_headers()

        def webp(self, data):
            self.send_response(200)
            self.send_header("Access-Control-Allow-Origin", self.headers["Origin"])
            self.send_header("Vary", "Origin")
            self.send_header("Cache-Control", "private,max-age=31536000,immutable")
            self.send_header("Content-Type", "image/webp")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

        def do_GET(self):
            if self.permitted() and self.path == "/walk-history":
                return self.reply(200, dict(attempts=walking_history(log_dir, road.meta["placementRevision"])))
            if self.permitted() and self.path.startswith("/walk-report/"):
                attempt = self.path.removeprefix("/walk-report/")
                try:
                    payload = walking_attempt_bundle(log_dir, attempt)
                except OSError:
                    payload = None
                if payload is None:
                    return self.reply(404, dict(error="report_unavailable"))
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Access-Control-Allow-Origin", self.headers["Origin"])
                self.send_header("Vary", "Origin")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                try:
                    self.wfile.write(payload)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass
                return
            if self.permitted() and self.path.startswith(f"/tiles/{tiles.revision}/"):
                data = tiles.files.get(self.path.split("/", 3)[3])
                if data is None:
                    return self.reply(404, dict(error="unknown_tile"))
                return self.webp(data)
            if self.permitted() and detail and self.path.startswith(f"/street/{detail.version}/"):
                try:
                    _, _, _, span, leaf = self.path.split("/")
                    if not leaf.endswith(".webp"):
                        raise ValueError("format")
                    col, row = leaf[:-5].split("-")
                    data = detail.tile(int(span), int(col), int(row))
                except (KeyError, ValueError):
                    return self.reply(404, dict(error="unknown_tile"))
                return self.webp(data)
            if self.path != "/world" or not self.permitted():
                return self.reply(403, dict(error="origin_denied"))
            self.reply(
                200,
                dict(
                    tiles=tiles.manifest(),
                    streetTiles=detail.manifest() if detail else None,
                    searchAtlases=district_digests,
                    menuBackgroundDigest=menu_digest,
                    driveRegions=drive_regions,
                    worldSearch=(
                        dict(config=global_search.signature, surveyClip=bool(survey_worker), **global_search.status())
                        if global_search
                        else None
                    ),
                    searchCameraHfovs=args.search_hfov,
                    searchRegions=[
                        dict(
                            name=name,
                            points=bank.meta["visualTrace"],
                            radius=bank.meta["coverageRadius"],
                            driveEnabled=name in drive_banks,
                        )
                        for name, bank in district_locators.items()
                    ],
                    bounds=road.meta["bounds"],
                    mapRevision=road.meta["placementRevision"],
                    atlas=locator.meta,
                    atlasDigest=atlas_digest,
                    codeDigest=code_revision,
                    walkAutopilot=foot is not None,
                    sourceBlockIndex=source_blocks.signature if source_blocks else None,
                    sourceLocalBackend=source_blocks.local_backend if source_blocks else None,
                    sceneRetrievalBackend=global_search.retrieval_backend if global_search else None,
                    pedestrianMaterialOverlay=overlay_signature,
                    walkWeatherAtlases=weather_digests,
                ),
            )

        def do_POST(self):
            if not self.permitted():
                return self.reply(403, dict(error="origin_denied"))
            try:
                size = int(self.headers.get("Content-Length", "0"))
                frame = self.path in ("/frame", "/probe", "/walk-probe")
                if self.path == "/walk-survey":
                    if not survey_worker or self.headers.get_content_type() != "video/webm" or not 0 < size <= 48*1024*1024:
                        return self.reply(400, dict(error="invalid_survey"))
                    token = self.headers.get("X-World-Session")
                    with lock:
                        trip = sessions.get(token)
                        if not isinstance(trip, (WalkTrip, PositionSurvey)):
                            return self.reply(409, dict(error="session_closed"))
                    clip = self.rfile.read(size)
                    with lock:
                        if len(clip) != size or sessions.get(token) is not trip:
                            return self.reply(409, dict(error="session_closed"))
                        started = trip.survey_map.start(clip)
                    return self.reply(202 if started else 409, dict(started=started))
                if (
                    not 0
                    <= size
                    <= (1536 * 1024 if frame and global_search else 384 * 1024 if frame
                        else 96 * 1024 if self.path == "/stop" else 4096)
                ):
                    return self.reply(413, dict(error="payload_size"))
                typ = self.headers.get_content_type()
                if typ != ("image/jpeg" if frame else "application/json"):
                    return self.reply(415, dict(error="content_type"))
                raw = self.rfile.read(size)
                if len(raw) != size:
                    raise ValueError("invalid_frame")
                if self.path == "/levels":
                    return self.road_levels(raw)
                if self.path == "/walk-preview":
                    payload = json.loads(raw)
                    eye = payload["eye"]
                    if (foot is None or payload.get("revision") != road.meta["placementRevision"]
                            or not isinstance(eye, list) or len(eye) != 3
                            or not all(type(v) in (float, int) and math.isfinite(v) for v in eye)):
                        raise ValueError("invalid_goal")
                    trip = WalkTrip(road, payload["goal"], foot)
                    status, path, crossings, _, shoulders = trip.find_path(eye, trip.goal.tolist())
                    if path is None:
                        return self.reply(200, dict(status="unavailable", reason=status, legs=[]))
                    length = sum(math.dist(a, b) for a,b in zip(path,path[1:]))
                    return self.reply(200, dict(status="complete", distance=length, legs=[dict(
                        mode="walk", path=path.tolist(), distance=length,
                        crossings=[dict(entry=strip[0].tolist(), exit=strip[-1].tolist()) for strip in crossings],
                        shoulders=[strip.tolist() for strip in shoulders],
                    )]))
                if self.path == "/itinerary":
                    payload = json.loads(raw)
                    if payload.get("revision") != road.meta["placementRevision"]:
                        raise ValueError("invalid_goal")
                    return self.reply(
                        200,
                        plan(
                            road,
                            payload["stops"],
                            payload["mode"],
                            covers,
                            surface=payload.get("surface"),
                        ),
                    )
                if self.path == "/preview":
                    payload = json.loads(raw)
                    if payload["revision"] != road.meta["placementRevision"]:
                        raise ValueError("invalid_goal")
                    start, goal = (payload[k] for k in ("start", "goal"))
                    for point in (start, goal):
                        if (
                            len(point) != 3
                            or not all(type(v) in (int, float) and math.isfinite(v) for v in point)
                            or not any(abs(z - point[2]) < 0.4 for z in road.levels(*point[:2]))
                        ):
                            raise ValueError("unreachable_goal")
                    result = road.route(start, goal)
                    path = result.get("path", [])
                    if (
                        result.get("status") != "complete"
                        or not path
                        or math.dist(start, path[0]) > 2.5
                        or math.dist(goal, path[-1]) > 2.5
                    ):
                        return self.reply(200, dict(path=[], distance=0, covered=False))
                    return self.reply(
                        200,
                        dict(
                            path=path,
                            distance=sum(math.dist(a, b) for a, b in zip(path, path[1:])),
                            covered=bool(covers(path)),
                        ),
                    )
                active_trip = sessions.get(self.headers.get("X-World-Session"))
                walking_frame = self.path == "/walk-probe" or (
                    self.path == "/frame" and isinstance(active_trip, WalkTrip)
                )
                if not lock.acquire(blocking=not walking_frame):
                    return self.reply(503, dict(error="planner_busy"))
                try:
                    self.process(frame, raw)
                finally:
                    lock.release()
            except (ValueError, KeyError, TypeError, OSError, cv2.error) as e:
                message = (
                    str(e)
                    if str(e)
                    in (
                        "unreachable_goal",
                        "invalid_goal",
                        "invalid_frame",
                        "outside_visual_coverage",
                        "walk_service_unavailable",
                    )
                    else "invalid_request"
                )
                if message == "invalid_request":
                    print(f"Navigator {self.path}: {type(e).__name__}: {str(e)[:240]}", flush=True)
                self.reply(400, dict(error=message))

        def road_levels(self, raw):
            payload = json.loads(raw)
            x, y = payload["point"]
            mode = payload.get("mode", "drive")
            if mode not in ("walk", "drive", "taxi"):
                raise ValueError("invalid_goal")
            surface = "drive" if mode == "drive" else "walk"
            pavement = payload.get("surface")
            if pavement is not None and (mode != "walk" or pavement != "pavement"):
                raise ValueError("invalid_goal")
            if not all(math.isfinite(v) for v in (x, y)):
                raise ValueError("invalid_goal")
            drive = road.levels(x, y)
            walk = road.levels(x, y, mode="walk", surface=pavement)
            levels = drive if surface == "drive" else walk
            suggestion = None
            snapped_goal = (
                nearby_pavement_goal(road, foot, x, y)
                if not levels and pavement == "pavement" and foot is not None else None
            )
            if not levels and snapped_goal is None:
                for radius in (0.75, 1.5, 3.0):
                    for direction in range(8):
                        angle = math.pi * direction / 4
                        sx, sy = x + radius * math.cos(angle), y + radius * math.sin(angle)
                        nearby = road.levels(sx, sy, mode=surface, surface=pavement)
                        if nearby:
                            suggestion = dict(point=[sx, sy], distance=radius)
                            break
                    if suggestion:
                        break
            return self.reply(
                200,
                dict(
                    levels=levels,
                    walkLevels=walk,
                    driveLevels=drive,
                    suggestion=suggestion,
                    snappedGoal=snapped_goal,
                    coveredLevels=[z for z in levels if covers([[x, y, z]])],
                ),
            )

        def process(self, frame, raw):
            now = time.monotonic()
            for key, trip in list(sessions.items()):
                idle_limit = 90 if isinstance(trip, WalkTrip) else 45
                if now - trip.last_use > idle_limit:
                    finish_archive(trip)
                    if isinstance(trip, WalkTrip):
                        trip.cancel_plan()
                        if getattr(trip, "survey_map", None):
                            trip.survey_map.close()
                        if global_search:
                            global_search.stop_walk_search()
                    if isinstance(trip, PositionSurvey):
                        trip.survey_map.close()
                        global_search.stop_walk_search()
                    del sessions[key]
            if self.path == "/walk-prepare":
                if json.loads(raw)["revision"] != road.meta["placementRevision"]:
                    raise ValueError("invalid_goal")
                if foot is None or not global_search or not global_search.dense_walk:
                    return self.reply(200, dict(state="unavailable"))
                recent = global_search.recent_walk
                if not sessions:
                    recent.keep_warm(global_search.cfg, road, walk_focal, now)
                mesh = recent.status()
                if not mesh or mesh["failed"]:
                    return self.reply(200, dict(state="unavailable"))
                return self.reply(200, dict(state="ready" if mesh["ready"] else "warming"))
            if self.path == "/survey-start":
                if sessions or not (global_search and survey_worker):
                    return self.reply(409, dict(error="survey_unavailable"))
                key = secrets.token_hex(24)
                survey = SurveyMap(survey_worker, log_dir, road.meta["placementRevision"], walk_focal)
                sessions[key] = PositionSurvey(survey, log_dir / (secrets.token_hex(12) + ".jsonl"))
                global_search.start_walk_search()
                return self.reply(201, dict(session=key))
            if self.path in ("/probe", "/walk-probe"):
                walking = self.path == "/walk-probe"
                survey = sessions.get(self.headers.get("X-World-Session"))
                if sessions and not (isinstance(survey, WalkTrip) or (walking and isinstance(survey, PositionSurvey))):
                    return self.reply(409, dict(error="session_active"))
                if survey is not None:
                    survey.last_use = now
                    if not getattr(survey, "surveying", False):
                        survey.reset_visual_continuity()
                    survey.surveying = True
                gray = decode_world_frame(raw, detailed=bool(global_search))
                if survey is not None:
                    self.resume_video(survey, now)
                proposals = []
                local_walk_survey = (
                    walking and isinstance(survey, (WalkTrip, PositionSurvey))
                    and global_search and global_search.dense_walk
                )
                if local_walk_survey:
                    global_search.recent_walk.keep_warm(global_search.cfg, road, walk_focal, now)
                observed = locator.describe(gray) if menu else None
                if menu and menu.matches(observed):
                    if survey is not None:
                        self.log_survey(survey, now, None, None, False, phase="menu_backdrop")
                    return self.reply(
                        200, dict(pose=None, district=None, ambiguous=False, screen="menu_backdrop")
                    )
                survey_map = getattr(survey, "survey_map", None)
                points = {}
                stamp = self.headers.get("X-Frame-Media-Time")
                clock = float(stamp) if stamp is not None else None
                if survey is not None and clock is not None:
                    previous_stamp = getattr(survey, "survey_stamp", None)
                    if not math.isfinite(clock) or clock < 0:
                        raise ValueError("invalid_frame")
                    if previous_stamp is not None and not 0 < clock - previous_stamp <= 1.2:
                        survey.reference_track.clear()
                    survey.survey_stamp = clock
                    self.archive_frame(survey, raw, gray, self.headers.get("X-Frame-Sequence", "")[:20], clock, "search", now)
                nearby = survey.reference_track.locate(gray, now) if survey is not None else None
                district = "Сопровождение по ориентирам" if nearby else None
                background = walking and source_blocks is not None and survey is not None and clock is not None
                if nearby is None and background:
                    nearby, label = recover_walk_image(survey, raw, gray, clock, now, points)
                    if nearby:
                        district = "Проверенные ракурсы" if label == "archived_map_points" else "Ориентиры исходной карты"
                if nearby is None and survey_map:
                    nearby = survey_map.locate(gray, points)
                    if nearby:
                        district = "По последовательности ракурсов"
                if nearby is None and walking and source_blocks and survey is not None and clock is not None:
                    nearby = self.source_pose(survey, raw, gray, clock, now)
                    if nearby:
                        district = "Ориентиры исходной карты"
                mesh_checked = False
                if nearby is None and local_walk_survey:
                    mesh_checked = True
                    candidate = global_search.recent_walk.observe(raw, gray, global_search.cfg, road, inliers=points)
                    if compatible_walk_lens(candidate) and (
                        not source_blocks or not source_blocks.aliases
                        or source_blocks.aliases.competitor(candidate, points) is None
                    ):
                        nearby, district = candidate, "Локальные ориентиры карты"
                        points["bank"] = None
                # Full legacy atlas matching on each HTTP frame can take longer than
                # the optical-flow continuity window. Keep collecting distinct global
                # views while the asynchronous landmark search checks fresh images.
                if nearby is None and background:
                    anchor = survey.recent_navigation_anchor(now) if isinstance(survey, WalkTrip) else None
                    global_search.collect(raw, gray, walking=True, walk_anchor=anchor)
                    state = global_search.status(seeking_view=True)
                    if survey_map:
                        if survey_map.awaiting_map():
                            state["surveyPhase"] = "survey_recording" if survey_map.waiting_for_clip else "survey_matching"
                        state["surveyRetry"] = survey_map.retry_request()
                    elapsed = round((time.monotonic() - now) * 1000, 1)
                    self.log_survey(survey, now, None, None, False, phase=state["computePhase"],
                                    compute_ms=elapsed, search=state)
                    return self.reply(200, dict(pose=None, actorPose=None, ambiguous=False,
                                                district=None, worldSearch=state, computeMs=elapsed,
                                                visualCheck=getattr(getattr(survey, "source_search", None), "last_check", None)))
                if nearby is None and walking:
                    nearby, district = near_walk_fix(gray, inliers=points)
                if walking and nearby is None and not mesh_checked and global_search and global_search.dense_walk:
                    nearby = global_search.recent_walk.observe(raw, gray, global_search.cfg, road)
                    if compatible_walk_lens(nearby):
                        district = "Локальные ориентиры карты"
                    else:
                        nearby = None
                if walking and nearby is None:
                    if observed is None and not menu:
                        observed = locator.describe(gray)
                    if observed is not None:
                        nearby, district = near_walk_fix(
                            gray, descriptor_search=True, verified_search=False, observed=observed, inliers=points,
                        )
                if nearby:
                    if survey is not None and "bank" in points:
                        survey.reference_track.seed(gray, points.pop("bank"), nearby, points, now)
                    result = dict(
                        pose=nearby, district=district, ambiguous=False,
                        worldSearch=global_search.status() if global_search else None,
                    )
                elif walking:
                    result, _ = walk_fix(gray, observed, proposals=proposals)
                else:
                    if observed is None:
                        observed = locator.describe(gray)
                    result = probe_atlases(gray, locator, district_locators, observed=observed)
                if global_search and not result["pose"] and not result["ambiguous"]:
                    anchor = survey.recent_navigation_anchor(now) if isinstance(survey, WalkTrip) else None
                    pose = global_search.observe(
                        raw, gray, observed, walk_road=None if walking else road,
                        walking=walking, walk_anchor=anchor, camera=walk_camera if walking else None,
                        proposals=proposals, inliers=points if walking else None,
                    )
                    if pose and survey is not None and "bank" in points:
                        survey.reference_track.seed(gray, points.pop("bank"), pose, points, now)
                    result.update(
                        pose=pose,
                        district="Поиск по всей карте" if pose else None,
                        worldSearch=global_search.status(seeking_view=pose is None),
                    )
                if result["pose"] is not None:
                    if global_search:
                        global_search.remember_walk_fix(result["pose"])
                        if walking and global_search.dense_walk and nearby is not None:
                            global_search.recent_walk.refresh_from_fix(raw, gray, global_search.cfg, road, result["pose"])
                    start_pose = walk_actor(result["pose"]) if walking and avatar_feet else result["pose"]
                    result["startLevels"] = probe_start_levels(road, start_pose["eye"], walking=walking) if start_pose else {"drive": None, "walk": None}
                else:
                    start_pose = None
                if walking:
                    result["actorPose"] = start_pose
                    if start_pose and isinstance(survey, WalkTrip) and clock is not None:
                        survey.note_survey_frame(clock, now)
                        self.archive_frame(survey, raw, gray, self.headers.get("X-Frame-Sequence", "")[:20],
                                           clock, "localized", now, pin=True)
                if walking and global_search:
                    result["meshTracking"] = global_search.recent_walk.status()
                if survey_map and result.get("worldSearch") and not result["pose"]:
                    if survey_map.awaiting_map():
                        result["worldSearch"]["surveyPhase"] = (
                            "survey_recording" if survey_map.waiting_for_clip else "survey_matching"
                        )
                    result["worldSearch"]["surveyRetry"] = survey_map.retry_request()
                result["computeMs"] = round((time.monotonic() - now) * 1000, 1)
                if survey is not None:
                    state = result.get("worldSearch") or {}
                    self.log_survey(
                        survey, now, start_pose, result.get("startLevels"), result["ambiguous"],
                        phase=state.get("computePhase"), compute_ms=result["computeMs"],
                        search=state,
                    )
                return self.reply(200, result)
            if self.path == "/start":
                if sessions:
                    return self.reply(409, dict(error="session_active"))
                payload = json.loads(raw)
                if payload["revision"] != road.meta["placementRevision"]:
                    raise ValueError("invalid_goal")
                stops = payload.get("stops")
                mode = payload.get("mode", "drive")
                if mode == "walk":
                    if foot is None:
                        raise ValueError("walk_service_unavailable")
                    trip = WalkTrip.from_stops(
                        road, stops if stops is not None else [payload["goal"]], foot,
                        plan_executor=walk_planner,
                    )
                    key = secrets.token_hex(24)
                    trip.log = log_dir / (secrets.token_hex(12) + ".jsonl")
                    with trip.log.open("a", encoding="utf8") as stream:
                        print(json.dumps(dict(event="start", mode="walk", t=now,
                                              mapRevision=road.meta["placementRevision"], codeDigest=code_revision,
                                              sourceBlockIndex=source_blocks.signature if source_blocks else None,
                                              goal=trip.goal.tolist(),
                                              stops=[stop.tolist() for stop in trip.stops])), file=stream)
                    if global_search:
                        global_search.start_walk_search()
                        if global_search.dense_walk:
                            global_search.recent_walk.warm(global_search.cfg, road, walk_focal)
                    if survey_worker:
                        trip.survey_map = SurveyMap(survey_worker, log_dir, road.meta["placementRevision"], walk_focal)
                    sessions[key] = trip
                    return self.reply(201, dict(session=key, mode="walk", attempt=trip.log.stem))
                if mode != "drive":
                    raise ValueError("invalid_goal")
                if stops is not None:
                    selection = plan(road, stops, "drive", covers)
                    if selection.get("status") != "complete" or not selection["covered"]:
                        raise ValueError("outside_visual_coverage")
                trip = Trip(
                    road,
                    stops[0] if stops else payload["goal"],
                    covers,
                    access=access,
                    local_covers=global_search.covers if global_search else None,
                )
                if stops:
                    trip.next_stops = stops[1:]
                key = secrets.token_hex(24)
                trip.log = log_dir / (secrets.token_hex(12) + ".jsonl")
                sessions[key] = trip
                return self.reply(201, dict(session=key))
            key = self.headers.get("X-World-Session")
            if key not in sessions:
                return self.reply(409, dict(error="session_closed"))
            trip = sessions[key]
            trip.last_use = now
            if self.path == "/stop":
                finish_archive(trip)
                receipts = json.loads(raw)
                counts = {name: receipts.get(name, 0) for name in ("applied", "rejected")}
                if not all(type(v) is int and 0 <= v < 2**32 for v in counts.values()):
                    raise ValueError("invalid_receipts")
                with trip.log.open("a", encoding="utf8") as f:
                    evidence = receipts.get("client")
                    if isinstance(trip, WalkTrip) and isinstance(evidence, dict):
                        print(json.dumps(dict(event="client", t=now, **{
                            field: rows[:240] for field in ("contacts", "stages")
                            if isinstance(rows := evidence.get(field), list)
                        })), file=f)
                    print(json.dumps(dict(event="stop", t=now, deviceReceipts=counts)), file=f)
                if isinstance(trip, WalkTrip):
                    trip.cancel_plan()
                    if getattr(trip, "survey_map", None):
                        trip.survey_map.close()
                    if global_search:
                        global_search.stop_walk_search()
                if isinstance(trip, PositionSurvey):
                    trip.survey_map.close()
                    global_search.stop_walk_search()
                del sessions[key]
                return self.reply(200, dict(stopped=True))
            if isinstance(trip, PositionSurvey) and self.path != "/pause":
                return self.reply(409, dict(error="survey_only"))
            if self.path == "/pause" and isinstance(trip, (WalkTrip, PositionSurvey)):
                pause = json.loads(raw)
                reason = pause.get("reason")
                if reason not in ("video_gap", "decision_gap", "input_gap"):
                    raise ValueError("invalid_pause")
                if trip.paused_at is None:
                    trip.reset_visual_continuity()
                    if hasattr(trip, "source_search"):
                        trip.source_search.reset(keep_references=reason != "input_gap")
                    trip.last_media_time = None
                    trip.paused_at = now
                    with trip.log.open("a", encoding="utf8") as log:
                        print(json.dumps(dict(event="pause", t=now, reason=reason, stopIndex=trip.stop_index,
                                              hidden=pause.get("hidden") is True)), file=log)
                return self.reply(200, dict(paused=True, stopIndex=trip.stop_index))
            if not frame:
                return self.reply(404, dict(error="unknown_endpoint"))
            seq = int(self.headers.get("X-Frame-Sequence", "-1"))
            if not trip.last_sequence < seq < 2**53:
                return self.reply(409, dict(error="frame_sequence"))
            stamp = self.headers.get("X-Frame-Media-Time")
            clock = float(stamp) if stamp is not None else now
            if not math.isfinite(clock) or clock < 0:
                return self.reply(409, dict(error="frame_sequence"))
            if isinstance(trip, WalkTrip):
                if not trip.accept_frame_clock(clock, now):
                    trip.last_sequence = seq
                    reason = "position_unknown"
                    with trip.log.open("a", encoding="utf8") as f:
                        print(json.dumps(dict(
                            event="skipped_video_frame", t=now, sequence=seq,
                            mediaTime=clock, lastMediaTime=trip.last_media_time,
                        )), file=f)
                    return self.reply(200, dict(
                        sequence=seq, mode="walk", pose=None, remaining=None,
                        stick=[0.0, 0.0], lookRadians=0.0,
                        reason=reason, stopIndex=trip.stop_index, computeMs=0,
                    ))
            elif trip.last_media_time is not None and clock <= trip.last_media_time:
                return self.reply(409, dict(error="frame_sequence"))
            gray = decode_world_frame(raw, detailed=bool(global_search))
            # A resumed or re-buffered video must confirm its pose again.
            if (
                trip.last_media_time is not None
                and (
                    now - trip.frame_received > 1.2
                    or abs((clock - trip.last_media_time) - (now - trip.frame_received)) > 0.6
                )
            ):
                if isinstance(trip, WalkTrip):
                    trip.reset_visual_continuity()
                else:
                    trip.previous = None
                    trip.motion_origin = None
            trip.frame_received = now
            trip.last_media_time = clock
            trip.last_sequence = seq
            if isinstance(trip, WalkTrip):
                self.resume_video(trip, now)
                return self.walk_frame(trip, raw, gray, now, clock, seq)
            observed = locator.describe(gray)
            at_menu = menu is not None and menu.matches(observed)
            fix = (
                dict(pose=None, district=None, ambiguous=False)
                if at_menu
                else probe_atlases(gray, locator, drive_banks, observed=observed)
            )
            passive = False
            if (
                not at_menu
                and observed is not None
                and not fix["pose"]
                and not fix["ambiguous"]
                and search_only
                and now >= getattr(trip, "next_region_search", 0)
            ):
                trip.next_region_search = now + 0.8
                fix = probe_atlases(
                    gray, locator, search_only, observed=observed, include_main=False
                )
                if fix["pose"]:
                    passive = True
            if global_search and not at_menu and not fix["pose"] and not fix["ambiguous"]:
                pose = global_search.observe(raw, gray, observed)
                if pose:
                    fix.update(pose=pose, district="Поиск по всей карте")
            response = trip.decide(None if passive else fix["pose"], clock)
            if at_menu:
                response.update(reason="menu_backdrop")
            if passive:
                response.update(pose=fix["pose"], reason="outside_visual_coverage")
            if global_search:
                if fix["pose"] and trip.extend_visual:
                    global_search.collect(raw, gray)
                response["worldSearch"] = global_search.status(
                    seeking_view=response["reason"] == "position_unknown"
                )
            response.update(district=fix["district"], ambiguous=fix["ambiguous"])
            response["stopIndex"] = trip.stop_index
            if response["pose"] and trip.path is not None:
                if getattr(trip, "_display_source", None) is not trip.path:
                    xy = trip.path[:, :2].astype(np.float32)
                    # Preserve horizontal bends and retain the real elevation of each selected vertex.
                    indices = cv2.approxPolyDP(xy, 0.35, False).reshape(-1, 2)
                    cursor = 0
                    trip.display_path = []
                    for pt in indices:
                        i = int(np.argmin(np.linalg.norm(xy[cursor:] - pt, axis=1))) + cursor
                        trip.display_path.append(trip.path[i].tolist())
                        cursor = i
                    trip._display_source = trip.path
                response.update(
                    path=trip.display_path,
                    accessMeters=trip.access_m,
                    locallyTracked=trip.progressive,
                )
            response.update(sequence=seq, computeMs=round((time.monotonic() - now) * 1000, 1))
            with trip.log.open("a", encoding="utf8") as f:
                print(
                    json.dumps(
                        dict(
                            t=now,
                            goal=trip.goal.tolist(),
                            **{
                                k: v
                                for k, v in response.items()
                                if k != "path"
                                or getattr(trip, "logged_path", None) is not trip.path
                            },
                        ),
                        allow_nan=False,
                    ),
                    file=f,
                )
            if "path" in response:
                trip.logged_path = trip.path
            self.reply(200, response)

        def resume_video(self, trip, now):
            if trip.paused_at is None:
                return
            with trip.log.open("a", encoding="utf8") as log:
                print(json.dumps(dict(
                    event="resume", t=now, durationMs=round((now - trip.paused_at) * 1000),
                    stopIndex=trip.stop_index,
                )), file=log)
            trip.paused_at = None

        def log_survey(self, trip, now, pose, levels, ambiguous, *, phase,
                       compute_ms=None, search=None):
            if now - trip.last_survey_log < 1:
                return
            trip.last_survey_log = now
            search = search or {}
            check = getattr(getattr(trip, "source_search", None), "last_check", None)
            with trip.log.open("a", encoding="utf-8") as stream:
                print(json.dumps(dict(
                    event="survey", t=now, pose=pose, startLevels=levels, ambiguous=ambiguous,
                    phase=phase, computeMs=compute_ms, acceptingViews=search.get("acceptingViews"),
                    queuedViews=search.get("samples"), inFlightViews=search.get("inFlightViews"),
                    lastBatch=search.get("lastBatch"), visualCheck=check,
                    sequence=self.headers.get("X-Frame-Sequence", "")[:20],
                    mediaTime=self.headers.get("X-Frame-Media-Time", "")[:24],
                ), allow_nan=False), file=stream)

        def archive_frame(self, trip, raw, gray, sequence, clock, stage, now, *, pin=False):
            if not hasattr(trip, "frame_archive"):
                trip.frame_archive = WalkFrameArchive(trip.log, road.meta["placementRevision"], frame_writer)
            trip.frame_archive.observe(raw, gray, sequence, clock, stage, now, pin=pin)

        def source_pose(self, trip, raw, gray, clock, now):
            if not hasattr(trip, "source_search"):
                site = None
                recent = global_search.recent_walk if global_search else None
                if recent and recent.seed and time.time() < recent.seed_until:
                    distance, nearest = source_blocks.camera_tree.query(recent.seed["eye"])
                    if distance <= 30:
                        site = int(nearest)
                trip.source_search = FrameSearch(source_blocks, source_executor, prior_site=site)
            return trip.source_search.observe(gray, lambda: decode_world_frame(raw, detailed=True, max_width=960),
                                              clock, now, trip.reference_track, on_hypotheses=(
                                                  lambda proposals: global_search.add_walk_proposals(raw, proposals, gray=gray)
                                              ) if global_search else None)

        def walk_frame(self, trip, raw, gray, now, clock, seq):
            self.archive_frame(trip, raw, gray, seq, clock, "navigation", now)
            timings = []
            def mark(stage):
                timings.append((stage, time.monotonic()))
            anchor = trip.recent_navigation_anchor(now)
            trip.surveying = False
            pose = trip.reference_track.locate(gray, now)
            pose_source = "tracked_map_points" if pose is not None else None
            points = {}
            mark("optical")
            if global_search.dense_walk:
                global_search.recent_walk.keep_warm(global_search.cfg, road, walk_focal, now)
            candidate = None
            if global_search.dense_walk and (pose is None or pose["supports"] < 140):
                dense_points = {}
                candidate = global_search.recent_walk.observe(
                    raw, gray, global_search.cfg, road, inliers=dense_points, recovery_anchor=anchor,
                )
            mark("mesh")
            if (
                compatible_walk_lens(candidate) and walk_pose_plausible(trip.last_visual_fix, candidate, clock)
                and (pose is None or (candidate["supports"] >= max(60, 1.4 * pose["supports"])
                     and math.dist(candidate["eye"], pose["eye"]) <= .8
                     and abs(math.remainder(candidate["heading"] - pose["heading"], math.tau)) < .12))
                and (not source_blocks or not source_blocks.aliases
                     or source_blocks.aliases.competitor(candidate, dense_points) is None)
            ):
                pose = candidate
                trip.reference_track.seed(gray, None, pose, dense_points, now)
                pose_source = "local_mesh"
            mark("aliases")
            if pose is None and source_blocks:
                candidate, source = recover_walk_image(trip, raw, gray, clock, now, points)
                pose = track_archive_fix(trip.reference_track, gray, candidate, points,
                                         trip.last_visual_fix, clock, now)
                if pose is not None:
                    pose_source = source
            mark("archived")
            if pose is None:
                survey_map = getattr(trip, "survey_map", None)
                candidate = survey_map.locate(gray, points) if survey_map else None
                if candidate is not None and walk_pose_plausible(trip.last_visual_fix, candidate, clock):
                    pose = candidate
                    trip.reference_track.seed(gray, points.pop("bank"), pose, points, now)
                    pose_source = "survey_map"
            mark("survey")
            if source_blocks:
                # Source lookup seeds the same track used by the independent
                # current-frame fixes above. Roll it back if the new candidate
                # fails continuity, so an unrelated facade cannot cancel a fix.
                track = trip.reference_track
                previous_track = track.anchor, track.frame
                candidate = self.source_pose(trip, raw, gray, clock, now)
                if candidate and walk_pose_plausible(trip.last_visual_fix, candidate, clock) and (
                    pose is None or (
                        math.dist(candidate["eye"], pose["eye"]) <= .8
                        and abs(math.remainder(candidate["heading"] - pose["heading"], math.tau)) <= .12
                        and (candidate["supports"] >= pose["supports"] or previous_track[0] is None
                             or now - previous_track[0][0] > 3.2)
                    )
                ):
                    pose = candidate
                    pose_source = "source_geometry"
                elif candidate:
                    track.anchor, track.frame = previous_track
            mark("source")
            # Let fresh tracking frames continue between expensive recovery checks.
            wide_lookup = source_blocks is None
            if pose is None and wide_lookup:
                trip.next_walk_lookup = now + 6
                search_anchors = now >= trip.next_anchor_search
                if search_anchors:
                    trip.next_anchor_search = now + 0.35
                previous_eye = None
                continuity = None
                if trip.last_visual_fix is not None:
                    stamp, previous_eye, heading = trip.last_visual_fix
                    elapsed = clock - stamp
                    if 0 < elapsed <= 1.2:
                        continuity = previous_eye, heading, elapsed
                pose, _ = near_walk_fix(gray, inliers=points, descriptor_search=search_anchors,
                                        last_eye=previous_eye, continuity=continuity)
                if pose is not None and not walk_pose_plausible(trip.last_visual_fix, pose, clock):
                    pose = None
                if pose is not None:
                    trip.reference_track.seed(gray, points.pop("bank"), pose, points, now)
                    pose_source = "verified_view"
            at_menu = bool(pose is None and source_blocks and menu and menu.matches(locator.describe(gray)))
            collected = False
            normalized = False
            proposals = []
            search_due = trip.broad_search_due(now, clock)
            if pose is None and wide_lookup and (trip.pose_bank is not None or search_due):
                observed = locator.describe(gray)
                at_menu = menu is not None and menu.matches(observed)
                if not at_menu and trip.pose_bank is not None and observed is not None:
                    bank = trip.pose_bank
                    normalized = trip.normalized_pose_bank
                    image = walking_exposure(gray) if normalized else gray
                    features = bank.describe(image) if normalized and image is not None else observed
                    points.clear()
                    candidate = (
                        bank.locate_features(image, *features, inliers=points, camera=walk_camera)
                        if image is not None and features else None
                    )
                    if candidate and bank.covers([[*candidate["eye"][:2], candidate["eye"][2] - 1.45]]) and (
                        walk_pose_plausible(trip.last_visual_fix, candidate, clock)
                    ):
                        pose = candidate
                        trip.reference_track.seed(gray, bank, pose, points, now)
                        pose_source = "regional_map"
                if not at_menu and pose is None and search_due:
                    trip.next_search = now + 1.2
                    points.clear()
                    fix, normalized = walk_fix(gray, observed, inliers=points, proposals=proposals)
                    pose = fix["pose"]
                    if pose is not None and not walk_pose_plausible(trip.last_visual_fix, pose, clock):
                        fix = dict(fix, ambiguous=True)
                        pose = None
                    if pose is not None:
                        trip.pose_bank = walking_banks.get(fix["district"], locator)
                        trip.normalized_pose_bank = normalized
                        trip.reference_track.seed(gray, trip.pose_bank, pose, points, now)
                        pose_source = "regional_map"
                    elif not fix["ambiguous"]:
                        pose = global_search.observe(
                            raw, gray, observed, walking=True, walk_anchor=anchor, camera=walk_camera,
                            proposals=proposals, inliers=points,
                        )
                        collected = pose is None
                        if pose is not None and not walk_pose_plausible(trip.last_visual_fix, pose, clock):
                            pose = None
                        if pose is not None:
                            trip.pose_bank = points.pop("bank")
                            trip.reference_track.seed(gray, trip.pose_bank, pose, points, now)
                            trip.normalized_pose_bank = normalized = False
                            pose_source = "world_map"
            if pose is not None:
                trip.last_visual_fix = clock, pose["eye"], pose["heading"]
            mark("regional")
            if pose is None and not at_menu and not collected:
                global_search.collect(raw, gray, walking=True, walk_anchor=anchor, proposals=proposals)
            if at_menu:
                trip.reset_visual_continuity()
                if hasattr(trip, "source_search"):
                    trip.source_search.reset()
                trip.last_navigation_anchor = None
            decision_pose = walk_actor(pose) if avatar_feet else pose
            response = trip.decide(decision_pose, clock)
            before_preparation = response["reason"]
            if before_preparation == "walk_clearance_unknown" and pose_source == "tracked_map_points":
                # Drift within a visually repetitive verge can defeat the next
                # step without invalidating the whole certified route.
                trip.reference_track.clear()
            if global_search.dense_walk:
                response = trip.prepare_initial_turn(response, global_search.recent_walk.status(), now, clock)
            response = trip.continue_camera_turn(gray, now, response)
            mark("planning")
            if response["reason"] == "walking":
                self.archive_frame(trip, raw, gray, seq, clock, "walk_requested", now, pin=True)
            elif response["reason"] == "arrived":
                self.archive_frame(trip, raw, gray, seq, clock, "arrived", now, pin=True)
            trip.frame_archive.note_tracking(raw, gray, seq, clock, now, pose is not None,
                                             step_requested=response["reason"] == "walking")
            if pose is not None and before_preparation not in ("position_unknown", "confirming_position", "arrived"):
                if pose_source == "verified_view":
                    global_search.remember_walk_fix(pose)
                elif pose_source in ("regional_map", "world_map"):
                    global_search.recent_walk.remember(pose)
                if global_search.dense_walk and pose_source in ("verified_view", "tracked_map_points", "source_geometry",
                                                                "archived_map_points", "survey_map"):
                    global_search.recent_walk.refresh_from_fix(raw, gray, global_search.cfg, road, pose)
                if trip.path is not None and response["reason"] in (
                    "planning_walk", "walk_aligning", "walking", "walk_clearance_unknown", "stopping",
                ):
                    trip.last_navigation_anchor = now, tuple(pose["eye"])
            if at_menu:
                response["reason"] = "menu_backdrop"
            response.update(
                sequence=seq,
                computeMs=round((time.monotonic() - now) * 1000, 1),
                poseSource=pose_source,
                worldSearch=global_search.status(seeking_view=pose is None),
            )
            response["meshTracking"] = global_search.recent_walk.status()
            if response["computeMs"] >= 100:
                marks = [("received", now), *timings]
                response["stageMs"] = {label: round(1000*(at - marks[i][1]), 1)
                                       for i,(label,at) in enumerate(timings)}
            with trip.log.open("a", encoding="utf8") as stream:
                row = {k: v for k, v in response.items() if k != "path" or trip.path is not getattr(trip, "logged_path", None)}
                if proposals:
                    row["foregroundProposals"] = len(proposals)
                print(json.dumps(dict(t=now, **row), allow_nan=False), file=stream)
                trip.logged_path = trip.path
            return self.reply(200, response)

    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="walk-planner") as walk_planner, \
            ThreadPoolExecutor(max_workers=1, thread_name_prefix="walk-image-recovery") as recovery_executor, \
            ThreadPoolExecutor(max_workers=1, thread_name_prefix="source-landmarks") as source_executor, \
            ThreadPoolExecutor(max_workers=1, thread_name_prefix="walk-frame-history") as frame_writer:
        with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
            server.serve_forever()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--world-search-config", type=Path)
    p.add_argument("--survey-worker", type=Path)
    p.add_argument("--source-block-index", type=Path)
    p.add_argument("--source-knn-backend", choices=("flann", "hip"), default="flann")
    p.add_argument("--pedestrian-material-overlay", type=Path)
    p.add_argument("--menu-background", type=Path)
    p.add_argument("--atlas", type=Path, required=True)
    p.add_argument("--logs", type=Path, required=True)
    p.add_argument("--planner", default="http://127.0.0.1:8817")
    p.add_argument("--origin", default="http://127.0.0.1:3015")
    p.add_argument("--preview-origin", action="append", default=[], type=preview_origin)
    p.add_argument(
        "--search-atlas", action="append", nargs=2, default=[], metavar=("DISTRICT", "NPZ")
    )
    p.add_argument(
        "--walk-weather-atlas", action="append", nargs=2, default=[], metavar=("LABEL", "NPZ")
    )
    p.add_argument("--drive-region", action="append", default=[], metavar="DISTRICT")
    p.add_argument("--walk-reference-atlas", action="append", nargs=2, default=[], metavar=("LABEL", "NPZ"))
    p.add_argument("--walk-avatar-feet", nargs=2, type=float, metavar=("X", "Y"),
                   help="Calibrated normalized feet pixel for a fixed third-person view")
    p.add_argument("--search-hfov", action="append", type=float, default=[])
    p.add_argument("--detail-folder", type=Path)
    p.add_argument("--texture-pack", type=Path, help="Street textures for the same map revision")
    p.add_argument("--terrain-overview", type=Path, help="Verified map overview output directory")
    p.add_argument("--water", type=Path)
    p.add_argument("--port", type=int, default=8849)
    serve(p.parse_args())

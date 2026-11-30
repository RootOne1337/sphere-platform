"""Cold-start a HUD-free session from the source map and track new RGB frames against it."""

import argparse
import hashlib
import json
import math
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import cv2
import numpy as np
from PIL import Image

from scripts.pilot.world_map_lab.live_destination_atlas import Locator


class SearchCancelled(Exception):
    """The walking session ended before its pending search completed."""


def read_config(path):
    cfg = json.loads(path.read_bytes())
    for key in ("gpu", "source", "weights", "gallery", "index", "matcher", "folder"):
        cfg[key] = Path(cfg[key]).resolve(strict=True)
    for key in ("focalAt640", "walkFocalAt640"):
        if key == "walkFocalAt640" and key not in cfg:
            continue
        cfg[key] = float(cfg[key])
        if not math.isfinite(cfg[key]) or not 80 <= cfg[key] <= 1200:
            raise ValueError("invalid stream lens")
    if cfg.get("geometryVerifier", "roma") not in {"roma", "sparse"}:
        raise ValueError("invalid world geometry verifier")
    if cfg.get("materialIndex"):
        cfg["materialIndex"] = Path(cfg["materialIndex"]).resolve(strict=True)
    return cfg


def material_regions(coarse, cues, references):
    if (
        cues["revision"] != coarse["revision"]
        or [view["sha256"] for view in cues["frames"]] != coarse["frameDigests"]
    ):
        raise ValueError("material search does not match the RGB batch and map revision")
    extra = []
    for area in [row for row in cues["areas"] if row["materials"] >= 2][:2]:
        center = [area["x"], area["y"]]
        height = min(references, key=lambda p: math.dist(p[:2], center))[2]
        extra.append(dict(eye=[*center, height], source="material-correspondences"))
    # A common texture may have convincing matches kilometres away. Keep the
    # strongest multi-view image candidates in the first refinement pass.
    return {
        **coarse,
        "results": [
            {**group, "candidates": [*group["candidates"][:3], *extra, *group["candidates"][3:]]}
            for group in coarse["results"]
        ],
    }


def has_copied_facade(hints):
    return sum(item.get("copiedFacade") is True for item in hints) >= 2


def planar_hints(frames, proposals, revision, focal, *, prefer_recent=False):
    """Turn sparse foreground matches into seeds for independent dense verification."""
    from scripts.pilot.world_map_lab.world_scene_retrieval import infer_rotations

    groups, _ = infer_rotations([cv2.imread(str(frame)) for frame in frames], focal)
    results = []
    for group in groups:
        if len(group) < 2 or (prefer_recent and len(frames) - 1 not in group):
            continue
        ordered = sorted(
            ((index, item) for index in group for item in proposals[index]),
            key=lambda row: -row[1]["supports"],
        )
        candidates = []
        for index, pose in ordered:
            yaw = math.remainder(pose["heading"] - group[index], math.tau)
            if any(
                math.dist(other["eye"], pose["eye"]) < 1
                and abs(math.remainder(other["yaw"] - yaw, math.tau)) < 0.2
                for other in candidates
            ):
                continue
            candidates.append(dict(
                site=len(candidates), eye=pose["eye"], yaw=yaw, pitch=pose["pitch"],
            ))
            if len(candidates) == 3:
                break
        if candidates:
            results.append(dict(frames=list(group), relativeYaw=group, candidates=candidates))
    return dict(
        revision=revision, focalAt640=focal, results=results,
        frameDigests=[hashlib.sha256(frame.read_bytes()).hexdigest() for frame in frames],
    )


def independent_pair_hints(frames, proposals, revision, focal):
    """Seed two independent map solves when the screen images do not overlap."""
    if len(frames) != 2:
        return None
    digests = [hashlib.sha256(frame.read_bytes()).hexdigest() for frame in frames]
    if digests[0] == digests[1]:
        return None
    candidates = []
    # Preserve both districts when the source matcher reports a copied facade.
    for frame in range(2):
        for pose in proposals[frame]:
            view = dict(eye=pose["eye"], yaw=pose["heading"])
            existing = next((row for row in candidates if math.dist(row["eye"], pose["eye"]) < 1.0), None)
            if existing is not None:
                existing["views"].setdefault(str(frame), view)
            elif len(candidates) < 3:
                candidates.append(dict(site=len(candidates), eye=pose["eye"], yaw=pose["heading"],
                                       views={str(frame): view}))
    if not candidates:
        return None
    return dict(revision=revision, focalAt640=focal, frameDigests=digests,
                independentPair=True, results=[dict(frames=[0, 1], candidates=candidates)])


def walking_material_hints(hints, levels):
    """Keep height-inconsistent texture fits as region evidence only."""
    groups, neighborhoods, checked = [], [], {}
    for group in hints["results"]:
        admitted = []
        for candidate in group["candidates"]:
            x, y, z, *_ = candidate["materialCameraHint"]
            key = x, y, z
            if key not in checked:
                floor = levels(x, y, mode="walk")
                nearest = min(floor, key=lambda item: abs(z - item - 1.55), default=None)
                checked[key] = nearest is None or 0.85 <= z - nearest <= 2.55
                if not checked[key] and all(
                    math.hypot(x - other["eye"][0], y - other["eye"][1]) >= 45
                    for other in neighborhoods
                ):
                    neighborhoods.append(dict(eye=[x, y, nearest + 1.55], source="material-region"))
            if checked[key]:
                admitted.append(candidate)
        if admitted:
            groups.append({**group, "candidates": admitted})
    return {**hints, "results": groups}, neighborhoods[:2]


def material_render_hypotheses(hints, admitted, neighborhoods):
    """Use a walk-surface height to render a new view from a biased texture fit."""
    trusted = {
        tuple(group["frames"]): {row["site"] for row in group["candidates"]}
        for group in admitted["results"]
    }
    groups = []
    for group in hints["results"]:
        candidates = []
        usable = trusted.get(tuple(group["frames"]), set())
        for candidate in group["candidates"]:
            if candidate["eye"] != candidate["materialCameraHint"][:3]:
                continue
            if candidate["site"] in usable:
                candidates.append(candidate)
                continue
            eye = candidate["eye"]
            adjusted = next(
                (row["eye"] for row in neighborhoods
                 if row["eye"][:2] == eye[:2] and abs(row["eye"][2] - eye[2]) <= 4.0),
                None,
            )
            if adjusted is not None:
                # The planar match can pick the location to inspect. The new
                # image must establish independent 3D correspondences.
                candidates.append(dict(site=candidate["site"], eye=adjusted, yaw=candidate["yaw"]))
        if candidates:
            groups.append({**group, "candidates": candidates})
    return {**hints, "results": groups}


class ResidentSceneSearch:
    """Reuse the checked image encoder for consecutive global and local searches."""

    def __init__(self, cfg):
        from scripts.pilot.world_map_lab.world_scene_retrieval import Encoder

        self.encoder = None
        try:
            encoder = Encoder(cfg["source"], cfg["weights"])
            if encoder.device != "cuda":
                raise RuntimeError("no GPU available for resident scene retrieval")
            encoder.encode([np.full((112, 196, 3), 127, np.uint8)])
            self.encoder = encoder
        except (ImportError, OSError, RuntimeError) as exc:
            print(f"Resident scene retrieval unavailable: {exc}", flush=True)

    def run(self, gallery, operation, index_path, target, frames, focal, *, calibrated, cancelled=None):
        if self.encoder is None:
            return False
        from scripts.pilot.world_map_lab.world_scene_retrieval import index, retrieve

        def check_cancelled():
            if cancelled is not None and cancelled.is_set():
                raise SearchCancelled

        check_cancelled()
        try:
            if operation == "refine":
                index(SimpleNamespace(gallery=gallery, output=index_path, wait_seconds=0), self.encoder,
                      check_cancelled=check_cancelled)
            check_cancelled()
            retrieve(SimpleNamespace(gallery=gallery, index=index_path, output=target, frames=frames,
                                     calibrated_focal=focal if calibrated else None,
                                     stream_focal=focal), self.encoder, check_cancelled=check_cancelled)
            check_cancelled()
        except RuntimeError as exc:
            self.encoder = None
            print(f"Resident scene retrieval switched to subprocess: {exc}", flush=True)
            return False
        return True


def acquire(
    cfg,
    frames,
    output,
    planner,
    report,
    *,
    walk_anchor=None,
    walk_folder=None,
    wide_search=False,
    material_index=None,
    cancelled=None,
    proposals=None,
    refresh_ready=None,
    resident_search=None,
):
    """Retrieve a fresh world pose, optionally searching near a recent verified walking pose."""
    output.mkdir(parents=True, exist_ok=True)
    if not 1 <= len(frames) <= 24:
        raise ValueError("expected a bounded set of camera views")
    two_walk_views = walk_folder is not None and walk_anchor is None and len(frames) == 2
    if two_walk_views and frames[0].read_bytes() == frames[1].read_bytes():
        return dict(pose=None, ambiguous=False, candidatesChecked=0, framesWithPose=0,
                    confirmedFrames=0, reason="duplicate_views")
    if (wide_search or material_index) and walk_anchor is not None:
        raise ValueError("alternate search is only available for cold recognition")
    if wide_search and material_index:
        raise ValueError("choose one alternate search")
    prefix = "scripts.pilot.world_map_lab."

    def execute(executable, module, args):
        if cancelled is not None and cancelled.is_set():
            raise SearchCancelled
        started = time.monotonic()
        command = [str(executable), "-u", "-m", prefix + module, *map(str, args)]
        # Keep the final diagnostic log private to this process. Renderer
        # descendants can retain inherited handles briefly after cancellation.
        with tempfile.TemporaryFile(dir=output.parent) as capture:
            with subprocess.Popen(
                command,
                cwd=Path(__file__).resolve().parents[3],
                stdout=capture,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ) as child:
                try:
                    while True:
                        if cancelled is not None and cancelled.is_set():
                            raise SearchCancelled
                        remaining = 480 - (time.monotonic() - started)
                        if remaining <= 0:
                            raise subprocess.TimeoutExpired(command, 480)
                        try:
                            status = child.wait(timeout=min(remaining, .25) if cancelled is not None else remaining)
                            break
                        except subprocess.TimeoutExpired:
                            continue
                except (SearchCancelled, subprocess.TimeoutExpired):
                    if sys.platform == "win32" and child.poll() is None:
                        # Render and matching workers can launch Node, Chrome
                        # or GPU subprocesses that inherit the diagnostic log.
                        try:
                            subprocess.run(
                                ["taskkill.exe", "/PID", str(child.pid), "/T", "/F"],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=4,
                                creationflags=subprocess.CREATE_NO_WINDOW,
                            )
                        except (OSError, subprocess.TimeoutExpired):
                            pass
                    if child.poll() is None:
                        child.kill()
                    raise
            capture.seek(0)
            with (output / "search.log").open("ab") as log:
                shutil.copyfileobj(capture, log)
                log.write(f"{module} exited {status} after {time.monotonic() - started:.2f} s\n".encode("ascii"))
            if status:
                raise subprocess.CalledProcessError(status, command)

    def encode(gallery, operation, index_path, target):
        if resident_search is not None:
            started = time.monotonic()
            if resident_search.run(gallery, operation, index_path, target, frames, float(focal),
                                   calibrated=walk_focal is not None, cancelled=cancelled):
                with (output / "search.log").open("a", encoding="utf-8") as log:
                    log.write(f"Resident world_scene_retrieval {operation} after {time.monotonic() - started:.2f} s\n")
                return
        execute(
            cfg["gpu"],
            "world_scene_retrieval",
            [
                "--source",
                cfg["source"],
                "--weights",
                cfg["weights"],
                "--gallery",
                gallery,
                operation,
                *lens,
                index_path,
                target,
                *frames,
            ],
        )

    coarse = output / "global.json"
    walk_focal = cfg.get("walkFocalAt640") if walk_folder else None
    focal = str(walk_focal if walk_focal is not None else cfg["focalAt640"])
    lens = ["--calibrated-focal", focal] if walk_focal is not None else ["--stream-focal", focal]
    sparse = cfg.get("geometryVerifier") == "sparse"
    prefer_recent = walk_folder is not None and walk_anchor is None and not wide_search

    def verify(candidates, images, target, survey=None, limit=None, *, quick=False, detail_pair=False):
        use_sparse = sparse or quick
        execute(
            sys.executable,
            "verify_world_scene_sparse" if use_sparse else "verify_world_scene_candidates",
            [
                "--planner", planner,
                "--scene", cfg["folder"] / "journey/route.json",
                "--results", candidates,
                "--stream-focal", focal,
                *(["--instances", cfg["placementAliases"]]
                  if (quick or two_walk_views) and cfg.get("placementAliases") else []),
                *(["--detail-pair"] if detail_pair else []),
                *([] if use_sparse else [
                    "--candidates", limit or (24 if survey is None else 12), "--views", 6,
                    "--interpreter", cfg["gpu"], "--matcher", cfg["matcher"],
                    *(["--prefer-recent"] if prefer_recent else []),
                    *(["--survey", survey] if survey is not None else []),
                ]),
                "--output", target / "geometry.json",
                "--tracking-atlas", target / "tracking.npz",
                *images,
            ],
        )
        result = json.loads((target / "geometry.json").read_bytes())
        if two_walk_views and result.get("confirmedFrames", 0) < 2:
            return dict(result, pose=None, latestConfirmedPose=None, trackingAtlas=False)
        return result

    if walk_focal is not None and walk_anchor is None and not sparse and proposals and any(proposals):
        revision = json.loads((cfg["folder"] / "journey/route.json").read_bytes())["revision"]
        hints = planar_hints(frames, proposals, revision, walk_focal, prefer_recent=prefer_recent)
        if not hints["results"] and cfg.get("placementAliases"):
            hints = independent_pair_hints(frames, proposals, revision, walk_focal) or hints
        if hints["results"]:
            direct = output / "planar-geometry"
            direct.mkdir()
            candidates = direct / "candidates.json"
            candidates.write_text(json.dumps(hints, allow_nan=False), encoding="utf8")
            report("verifying_geometry")
            copied = any(has_copied_facade(rows) for rows in proposals)
            independent = hints.get("independentPair") is True
            if copied or independent or (two_walk_views and cfg.get("placementAliases")):
                quick_target = output / "planar-sparse"
                quick_target.mkdir()
                quick = verify(candidates, frames, quick_target, quick=True, detail_pair=two_walk_views)
                if quick.get("trackingAtlas") and quick["confirmedFrames"] >= 2:
                    (output / "geometry.json").write_text(json.dumps(quick, allow_nan=False), encoding="utf8")
                    (quick_target / "tracking.npz").replace(output / "tracking.npz")
                    return quick
                if refresh_ready is not None and refresh_ready(5):
                    # Retain the observed bearings for a bounded recheck with
                    # fresh views, including the competing district.
                    unresolved = dict(quick, pose=None, trackingAtlas=False, recheckCopiedViews=copied)
                    (output / "geometry.json").write_text(json.dumps(unresolved, allow_nan=False), encoding="utf8")
                    return unresolved
            if not independent:
                evidence = verify(candidates, frames, direct, limit=3)
                if evidence.get("pose") is not None and not evidence["ambiguous"]:
                    (direct / "geometry.json").replace(output / "geometry.json")
                    if evidence.get("trackingAtlas"):
                        (direct / "tracking.npz").replace(output / "tracking.npz")
                    return evidence

    material_cues = None
    material_neighborhoods = []
    if material_index and walk_folder and not sparse:
        from scripts.pilot.world_map_lab.live_destination import RoadMap
        from scripts.pilot.world_map_lab.world_material_pose import material_camera_hints
        from scripts.pilot.world_map_lab.world_material_search import search
        from scripts.pilot.world_map_lab.world_scene_retrieval import infer_frame_pitches, infer_rotations

        sample_ids = range(len(frames)) if len(frames) <= 4 else [i * (len(frames) - 1) // 3 for i in range(4)]
        sample = [frames[i] for i in sample_ids]
        # Use the same texture lookup for the direct hypotheses and geographic
        # reranking. Coarse image retrieval can start while that CPU job runs.
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="world-material") as pool:
            pending_material = pool.submit(search, material_index, frames, query_width=960,
                                           points=True, foreground=len(sample) >= 2)
            report("global_search")
            encode(cfg["gallery"], "search", cfg["index"], coarse)
            report("material_search")
            material_cues = pending_material.result()
        sampled_cues = dict(material_cues, frames=[material_cues["frames"][i] for i in sample_ids])
        (output / "material-sample.json").write_text(json.dumps(sampled_cues), encoding="utf8")
        hints = material_camera_hints(
            material_index, cfg["folder"] / "detail-scene.sqlite", sampled_cues, float(focal),
        )
        admitted, material_neighborhoods = walking_material_hints(hints, RoadMap(planner).levels)
        hints = material_render_hypotheses(hints, admitted, material_neighborhoods)
        if hints["results"]:
            images = [cv2.imread(str(frame)) for frame in sample]
            if prefer_recent:
                groups, _ = infer_rotations(images, float(focal))
                current = next(group for group in groups if len(sample) - 1 in group)
                hints["results"] = [group for group in hints["results"]
                                    if any(frame in current for frame in group["frames"])]
        if hints["results"]:
            hints["framePitchRadians"] = infer_frame_pitches(images, float(focal))
            direct = output / "material-geometry"
            direct.mkdir()
            candidates = direct / "candidates.json"
            candidates.write_text(json.dumps(hints, allow_nan=False), encoding="utf8")
            report("verifying_geometry")
            evidence = verify(candidates, sample, direct, limit=8)
            if evidence.get("pose") is not None and not evidence["ambiguous"]:
                (direct / "geometry.json").replace(output / "geometry.json")
                if evidence.get("trackingAtlas"):
                    (direct / "tracking.npz").replace(output / "tracking.npz")
                return evidence
            for view in sorted(
                evidence["comparisons"], key=lambda row: -row.get("geometricInliers", 0),
            ):
                if view.get("geometricInliers", 0) < 24:
                    break
                eye = view["sourceEye"]
                if all(math.dist(eye[:2], old["eye"][:2]) >= 45 for old in material_neighborhoods):
                    material_neighborhoods.append(dict(eye=eye, source="texture-geometry-neighborhood"))
                    if len(material_neighborhoods) >= 2:
                        break

    if walk_anchor is None:
        if material_index and material_cues is None:
            report("global_search")
            from scripts.pilot.world_map_lab.world_material_search import search

            # This pass reads CPU-side texture indexes. Run it alongside global GPU retrieval.
            with ThreadPoolExecutor(max_workers=1, thread_name_prefix="world-material") as pool:
                pending_material = pool.submit(search, material_index, frames, query_width=960)
                encode(cfg["gallery"], "search", cfg["index"], coarse)
                report("material_search")
                material_cues = pending_material.result()
        elif material_cues is None:
            report("global_search")
            encode(cfg["gallery"], "search", cfg["index"], coarse)
        if wide_search:
            spacing, regions, radius = 24, 12, 155
        elif material_index:
            (output / "materials.json").write_text(json.dumps(material_cues), encoding="utf8")
            refs = json.loads((cfg["gallery"] / "survey.json").read_bytes())["eyes"]
            merged = material_regions(json.loads(coarse.read_bytes()), material_cues, refs)
            for group in merged["results"]:
                ranked = group["candidates"]
                nearby, unconfirmed = [], []
                for item in material_neighborhoods[:2]:
                    destination = nearby if any(
                        math.dist(item["eye"][:2], known["eye"][:2]) <= 55 for known in ranked[:3]
                    ) else unconfirmed
                    destination.append(item)
                group["candidates"] = [*nearby, *ranked[:3], *unconfirmed, *ranked[3:]]
            coarse = output / "global-with-materials.json"
            coarse.write_text(json.dumps(merged), encoding="utf8")
            spacing, regions, radius = 12, 3, 110
        else:
            spacing, regions, radius = (10, 2, 75) if len(frames) == 1 else (10, 3, 110)
    else:
        anchor = np.asarray(walk_anchor, dtype=float)
        if anchor.shape != (3,) or not np.isfinite(anchor).all() or walk_folder is None:
            raise ValueError("walking recovery needs a verified eye position and walk mesh")
        revision = json.loads((cfg["folder"] / "journey/route.json").read_bytes())["revision"]
        coarse.write_text(
            json.dumps(
                {
                    "revision": revision,
                    "results": [
                        {
                            "frames": [0],
                            "distinctDirections": 1,
                            "candidates": [{"eye": anchor.tolist()}],
                        }
                    ],
                }
            ),
            encoding="utf8",
        )
        spacing, regions, radius = 4, 1, 16
    from scripts.pilot.world_map_lab.render_world_search_views import candidate_regions

    bounded_walk = walk_folder is not None and not wide_search
    offsets = (0, regions, 2 * regions) if bounded_walk and walk_anchor is None else (0,)
    coarse_result = json.loads(coarse.read_bytes())
    outcome = None
    passes = []
    for offset in offsets:
        if not candidate_regions(coarse_result, offset + regions, prefer_recent=prefer_recent)[offset:]:
            break
        target = output if offset == 0 else output / f"candidates-{offset}"
        target.mkdir(exist_ok=True)
        gallery, index, fine = target / "views", target / "local.npy", target / "local.json"
        report("rendering_candidates")
        execute(
            sys.executable,
            "render_world_search_views",
            [
                "--folder", cfg["folder"], "--planner", planner,
                *(["--surface", "walk", "--face-folder", walk_folder] if walk_folder else []),
                "--spacing", spacing, "--regions", regions, "--radius", radius,
                *(["--max-sites", 32, "--focus-seeds"] if bounded_walk and walk_anchor is None else []),
                *(["--max-sites", 32] if bounded_walk and walk_anchor is not None else []),
                *(["--focal-at-640", walk_focal] if walk_focal is not None else []),
                *(["--region-offset", offset] if offset else []),
                "--candidates", coarse, "--output", gallery,
            ],
        )
        report("local_search")
        encode(gallery, "refine", index, fine)
        report("verifying_geometry")
        outcome = verify(fine, frames, target, survey=gallery / "survey.json")
        passes.append(dict(
            offset=offset, candidatesChecked=outcome.get("candidatesChecked", 0),
            framesWithPose=outcome.get("framesWithPose", 0),
            confirmed=outcome.get("pose") is not None and not outcome["ambiguous"],
        ))
        (output / "search-passes.json").write_text(json.dumps(passes), encoding="utf8")
        if outcome.get("pose") is None or outcome["ambiguous"]:
            # A full new sweep can replace the failed batch after its first pass.
            # A partial sweep still leaves time to check the next ranked regions.
            if refresh_ready is not None and refresh_ready(8 if len(passes) == 1 else 4):
                break
            continue
        if target != output:
            for name in ("geometry.json", "tracking.npz", "local.json"):
                artifact = target / name
                if artifact.is_file():
                    artifact.replace(output / name)
        break
    return outcome or dict(pose=None, ambiguous=False, candidatesChecked=0, framesWithPose=0)


class RecentWalkProbe:
    """Try current geometry near a recent walking fix before searching the entire map."""

    def __init__(self, directory, revision):
        self.file = directory / "recent-walk-fix.json"
        self.revision = revision
        self.tracker = None
        self.tracker_focal = None
        self.project_actor = None
        self.ground_support = None
        self.surface = None
        self.seed = None
        self.attempt = 0
        self.heading_probe = 0
        self.live_recheck_until = 0.0
        self.deadline = 0.0
        self.seed_until = 0.0
        self.retry = 0.0
        self.last_saved = -math.inf
        try:
            data = json.loads(self.file.read_bytes())
            if (
                data["revision"] == revision
                and 0 <= time.time() - data["capturedUnix"] <= 1200
                and len(data["pose"]["eye"]) == 3
                and all(math.isfinite(x) for x in (*data["pose"]["eye"], data["pose"]["heading"]))
            ):
                self.seed = data["pose"]
                self.seed_until = data["capturedUnix"] + 1200
        except (OSError, ValueError, TypeError, KeyError):
            pass

    def remember(self, pose, *, seconds=1200, recheck_live_heading=False):
        self.seed = pose
        self.seed_until = time.time() + seconds
        if recheck_live_heading:
            self.heading_probe = 0
            self.live_recheck_until = time.monotonic() + 8

    def status(self):
        tracker = self.tracker
        if tracker is None:
            return None
        return {
            "phase": tracker.phase,
            "ready": tracker.ready.is_set() and not tracker.closed and tracker.failed is None,
            "failed": tracker.failed,
            "attempts": tracker.attempts,
            "observation": tracker.observation,
        }

    def _close_tracker(self):
        self.tracker.close()
        if self.surface is not None:
            self.surface.close()
        self.tracker = self.surface = None
        self.tracker_focal = None

    def _schedule_idle_close(self, tracker, delay):
        def retire():
            if self.tracker is not tracker:
                return
            remaining = self.deadline - time.monotonic()
            if remaining > 0:
                self._schedule_idle_close(tracker, remaining)
            else:
                tracker.close()

        timer = threading.Timer(delay, retire)
        timer.daemon = True
        timer.start()

    def warm(self, cfg, road, focal):
        if self.tracker is not None:
            self.tracker.invalidate()
        self.keep_warm(cfg, road, focal, time.monotonic())

    def keep_warm(self, cfg, road, focal, now):
        if self.tracker is None or self.tracker.closed or self.tracker.failed:
            self._tracker_for_seed(cfg, road, now, focal=focal)
        if self.tracker is not None and not self.tracker.closed:
            self.deadline = max(self.deadline, now + 18)

    def _tracker_for_seed(self, cfg, road, now, *, focal=None, allow_warming=False):
        from scripts.pilot.world_map_lab.walking_mesh_tracker import WalkingMeshTracker

        if focal is None:
            focal = (self.seed or {}).get("focalAt640", cfg["focalAt640"])
        if not math.isfinite(focal) or not 80 <= focal <= 1200:
            focal = cfg["focalAt640"]
        if self.tracker is not None and not math.isclose(self.tracker_focal, focal, abs_tol=0.5):
            self._close_tracker()
            self.retry = 0
        if self.tracker is None:
            if now < self.retry:
                return None
            self.tracker = WalkingMeshTracker({**cfg, "focalAt640": focal}, road.base)
            self.tracker_focal = focal
            self.deadline = now + 45
            self._schedule_idle_close(self.tracker, 45)
        tracker = self.tracker
        if now >= self.deadline or tracker.closed or tracker.failed:
            self.retry = now + (0 if tracker.closed and not tracker.failed else 20)
            self._close_tracker()
            return None
        if not allow_warming and not tracker.ready.is_set():
            return None
        return tracker

    def refresh_from_fix(self, raw, gray, cfg, road, pose):
        """Queue a new map reference while a fresh visual fix still exists."""
        self.remember(pose)
        now = time.monotonic()
        tracker = self._tracker_for_seed(cfg, road, now, allow_warming=True)
        if tracker is None:
            return
        tracker.note_fix(gray, pose, now)
        self._submit_frame(tracker, raw, pose, now)

    def _submit_frame(self, tracker, raw, pose, now, **kwargs):
        if now - tracker.last_submit < 0.4:
            return False
        image = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            return False
        self.deadline = now + 18
        tracker.submit(image, pose, **kwargs)
        return True

    def recovery_view(self, heading):
        pose = dict(self.seed, heading=heading)
        if self.project_actor is None:
            return pose, None
        actor = self.project_actor(self.seed)
        if actor is None:
            return pose, None
        eye, anchor = self.seed["eye"], actor["eye"]
        angle = heading - self.seed["heading"]
        c, s = math.cos(angle), math.sin(angle)
        dx, dy = eye[0] - anchor[0], eye[1] - anchor[1]
        pose["eye"] = [anchor[0] + c * dx - s * dy, anchor[1] + s * dx + c * dy, eye[2]]

        def nearby(candidate):
            adjusted = self.project_actor(candidate)
            return adjusted is not None and math.dist(adjusted["eye"], anchor) <= 1.8

        return pose, nearby

    def observe(self, raw, gray, cfg, road, *, inliers=None, recovery_anchor=None):
        if self.seed is None or time.time() > self.seed_until:
            return None
        now = time.monotonic()
        tracker = self._tracker_for_seed(cfg, road, now)
        if tracker is None:
            return None
        pose = tracker.locate(gray, inliers=inliers)
        if pose and math.dist(pose["eye"], self.seed["eye"]) < 10:
            if self.project_actor is not None:
                ground = self.project_actor(pose)
            elif self.ground_support is not None:
                ground = self.ground_support(pose["eye"], 1.55)
            else:
                if self.surface is None:
                    from scripts.pilot.world_map_lab.pedestrian_surface import FootSurface

                    self.surface = FootSurface(cfg["folder"], road, check_visibility=False)
                ground = self.surface.ground_support(pose["eye"], 1.55)
            if ground is not None:
                if self.attempt == 1:
                    print(
                        f"Recent walking position confirmed at {pose['supports']} points",
                        flush=True,
                    )
                self.seed = pose
                self.seed_until = time.time() + 1200
                if now - self.last_saved >= 5:
                    try:
                        pending = self.file.with_suffix(".pending")
                        pending.write_text(
                            json.dumps(
                                {
                                    "revision": self.revision,
                                    "capturedUnix": time.time(),
                                    "pose": pose,
                                }
                            )
                        )
                        pending.replace(self.file)
                        self.last_saved = now
                    except OSError:
                        pass
                self.attempt = 0
                self.heading_probe = 0
                self.live_recheck_until = 0.0
                self.deadline = now + 18
                self._submit_frame(tracker, raw, pose, now)
                return pose
        if now - tracker.last_submit >= 0.4:
            heading = tracker.heading_suggestion()
            if heading is None:
                near_route = recovery_anchor is not None and math.dist(recovery_anchor, self.seed["eye"]) <= 4
                if not (near_route or now < self.live_recheck_until) or now - tracker.last_submit < 0.75:
                    return None
                # Lost yaw is common when the scene changes during a large
                # turn. Test the latest image against nearby reference headings.
                # These hypotheses seed geometry only and cannot drive input.
                offsets = (0.7, -0.7, 1.4, -1.4, 2.1, -2.1, math.pi, 0.0)
                heading = math.remainder(self.seed["heading"] + offsets[self.heading_probe % len(offsets)], math.tau)
                self.heading_probe += 1
            acquired, recover_actor = self.recovery_view(heading)
            if self._submit_frame(tracker, raw, acquired, now, recover_actor=recover_actor):
                self.attempt += 1
        return None


def same_view(a, b):
    # Ignore uniform lighting shifts and moving objects confined to a few tiles.
    diff = a - b
    diff = np.abs(diff - np.median(diff))
    tiles = diff.reshape(6, 6, 8, 8).mean(axis=(1, 3))
    if np.median(tiles) >= 5:
        return False
    # A dark or sky-heavy scene can leave the global median nearly unchanged.
    # Use broad support across the horizon band, without treating one animated
    # object near the camera or a change in one patch of sky as a new view.
    central_changes = tiles[2:5] >= 6
    return np.count_nonzero(central_changes) < 7 or central_changes.any(axis=0).sum() < 4


class WorldAcquisition:
    """At most one GPU job. Historical results only seed a fresh per-frame geometric solve."""

    WALK_CACHE_LIMIT = 8

    def __init__(self, config, directory, planner, revision, *, resident_search=False):
        self.cfg = read_config(config)
        self.dense_walk = self.cfg.get("geometryVerifier") != "sparse"
        self.signature = hashlib.sha256(config.read_bytes()).hexdigest()
        manifest = json.loads((self.cfg["gallery"] / "survey.json").read_bytes())
        if manifest["revision"] != revision:
            raise ValueError("world search revision mismatch")
        self.resident_search = ResidentSceneSearch(self.cfg) if resident_search else None
        self.directory = directory / self.signature
        self.directory.mkdir(parents=True, exist_ok=True)
        self.planner, self.revision = planner, revision
        self.recent_walk = RecentWalkProbe(self.directory, revision)
        self.bank = None
        self.walk_cache = self.directory / "verified-walk"
        self.walk_banks = {}
        self.lock = threading.Lock()
        self.phase = "collecting_views"
        self.samples = []
        self.collecting_walk = False
        self.in_flight = []
        self.searched = []
        self.last_seen = self.last_sample = self.first_sample = self.retry = -math.inf
        self.last_walk_fix = -math.inf
        self.last_recovery_anchor = None
        self.busy = False
        self.pending_search = None
        self.last_batch = None
        self.copy_recheck_used = False
        self.last_detail = -math.inf
        self.detailed_samples = False
        existing = self.directory / "tracking.npz"
        if existing.exists():
            self.bank = Locator(existing, revision)
        if self.walk_cache.is_dir():
            saved = sorted(self.walk_cache.glob("sector-*.npz"), key=lambda file: file.stat().st_mtime)
            for file in saved[-self.WALK_CACHE_LIMIT:]:
                try:
                    self.walk_banks[file] = Locator(file, revision)
                except (OSError, ValueError, KeyError, BadZipFile):
                    continue

    @property
    def retrieval_backend(self):
        return "resident" if self.resident_search is not None and self.resident_search.encoder is not None else "subprocess"

    def store_walk_bank(self, source, bank, eye):
        self.walk_cache.mkdir(exist_ok=True)
        x, y, z = (math.floor(value / size) for value, size in zip(eye, (64, 64, 6), strict=True))
        content = source.read_bytes()
        identity = hashlib.sha256(content).hexdigest()[:16]
        destination = self.walk_cache / f"sector-{x}_{y}_{z}-{identity}.npz"
        if not destination.exists():
            pending = destination.with_suffix(".pending")
            pending.write_bytes(content)
            pending.replace(destination)
        else:
            destination.touch()
        self.walk_banks.pop(destination, None)
        self.walk_banks[destination] = bank
        while len(self.walk_banks) > self.WALK_CACHE_LIMIT:
            oldest = next(iter(self.walk_banks))
            oldest.unlink(missing_ok=True)
            del self.walk_banks[oldest]

    def covers(self, path):
        with self.lock:
            bank = self.bank
        return bank is not None and bank.covers(path)

    def status(self, *, seeking_view=False):
        with self.lock:
            # Keep the camera on its current view during geometric verification
            # so a fresh follow-up can match the views being verified.
            phase = self.phase
            preparing_walk_views = self.collecting_walk and phase in {
                "material_search", "global_search", "rendering_candidates", "local_search",
            }
            accepting_views = (
                seeking_view and phase != "verifying_geometry"
                and (preparing_walk_views or len(self.in_flight) < 4)
                and len(self.samples) < self._sample_limit()
            )
            return dict(
                phase="collecting_views" if accepting_views else phase,
                computePhase=phase,
                samples=len(self.samples),
                acceptingViews=accepting_views,
                inFlightViews=len(self.in_flight),
                busy=self.busy,
                lastBatch=self.last_batch,
                tracking=self.bank is not None or bool(self.walk_banks),
                detailWidth=1920,
            )

    def _sample_limit(self):
        return 8 if self.busy and self.collecting_walk else 10

    def match_walk_banks(self, match, inliers):
        with self.lock:
            banks = [self.bank, *reversed(tuple(self.walk_banks.values()))]
        found = []
        seen = set()
        for bank in banks:
            if bank is None or id(bank) in seen:
                continue
            seen.add(id(bank))
            points = {}
            pose = match(bank, points)
            if pose and bank.covers([[*pose["eye"][:2], pose["eye"][2] - 1.45]]):
                found.append((pose, bank, points))
        if not found:
            return None
        pose, bank, points = max(found, key=lambda row: row[0]["supports"])
        if any(
            math.dist(pose["eye"], other["eye"]) > 0.8
            or abs(math.remainder(pose["heading"] - other["heading"], math.tau)) > 0.14
            for other, _, _ in found
        ):
            return None
        if inliers is not None:
            inliers.update(points, bank=bank)
        return pose

    def match_verified_view(self, gray, *, inliers=None):
        return self.match_walk_banks(
            lambda bank, points: (
                bank.locate_near_verified_view(gray) if inliers is None
                else bank.locate_near_verified_view(gray, inliers=points)
            ), inliers,
        )

    def remember_walk_fix(self, pose):
        with self.lock:
            self.last_walk_fix = time.monotonic()
            self.samples.clear()
        self.recent_walk.remember(pose)

    def _reset_search(self):
        # Called with the lock held. Keep the verified atlas and let the old
        # worker retire before starting another GPU job.
        if self.pending_search is not None:
            self.pending_search.set()
        self.samples.clear()
        self.searched.clear()
        self.in_flight.clear()
        self.last_recovery_anchor = None
        self.last_sample = self.first_sample = self.retry = -math.inf
        self.last_detail = self.last_walk_fix = -math.inf
        self.detailed_samples = False
        self.phase = "collecting_views"
        self.last_batch = None
        self.copy_priority_used = False
        self.copy_recheck_used = False
        self.recent_walk.live_recheck_until = 0.0

    def start_walk_search(self):
        with self.lock:
            self._reset_search()
            self.seed_latest_verified_views()
            self.collecting_walk = True
            self.last_seen = time.monotonic()

    def seed_latest_verified_views(self):
        # A previous scan can already contain verified map views even if it
        # ended before any live image fell inside the confirmation window.
        if not self.dense_walk or self.bank is None or not self.bank.meta.get("independentScenery"):
            return
        try:
            stamp = (self.directory / "tracking.npz").stat().st_mtime
        except OSError:
            return
        try:
            if self.recent_walk.seed and self.recent_walk.file.stat().st_mtime >= stamp:
                return
        except OSError:
            pass
        if not 0 <= time.time() - stamp <= 1200:
            return
        latest = next((pose for pose in reversed(self.bank.meta.get("verifiedViews", [])) if pose), None)
        if latest is not None:
            self.recent_walk.remember(latest, seconds=45, recheck_live_heading=True)
            self.recent_walk.live_recheck_until = time.monotonic() + 18

    def stop_walk_search(self):
        with self.lock:
            if self.collecting_walk:
                self._reset_search()

    def observe(
        self, raw, gray, observed, *, walk_road=None, walking=False, walk_anchor=None,
        camera=None, proposals=(), inliers=None,
    ):
        with self.lock:
            bank = self.bank
        if walking and observed is not None:
            def match(reference, points):
                options = {"inliers": points} if inliers is not None else {}
                if camera is not None:
                    options["camera"] = camera
                return reference.locate_features(gray, *observed, **options)

            pose = self.match_walk_banks(match, inliers)
            if pose is not None:
                return pose
        elif bank is not None and observed is not None:
            pose = bank.locate_features(gray, *observed, **({"camera": camera} if camera is not None else {}))
            if pose and bank.covers([[*pose["eye"][:2], pose["eye"][2] - 1.45]]):
                return pose
        if walk_road is not None and self.dense_walk:
            pose = self.recent_walk.observe(raw, gray, self.cfg, walk_road)
            if pose:
                return pose
        self.collect(raw, gray, walking=walking, walk_anchor=walk_anchor, proposals=proposals)
        return None

    def collect(self, raw, gray, *, walking=False, walk_anchor=None, proposals=()):
        now = time.monotonic()
        with self.lock:
            if now - self.last_walk_fix < 3:
                return None
            if now - self.last_seen > 5 or self.collecting_walk != walking:
                self.samples.clear()
                self.searched.clear()
            self.collecting_walk = walking
            self.last_seen = now
            self._keep_view(raw, gray, proposals, now)
            count = len(self.samples)
            elapsed = now - self.first_sample
            cold_walk = walking and walk_anchor is None
            paired = [i for i, (_, _, hints) in enumerate(self.samples) if has_copied_facade(hints)]
            enough_views = count >= (6 if cold_walk else 4) or (
                count >= 2 and elapsed >= (8 if cold_walk else 4)
            )
            single_view = count == 1 and elapsed >= (9 if walking else 4)
            if not self.busy and now >= self.retry and (enough_views or single_view):
                anchor = None
                if walking and walk_anchor is not None:
                    tried = self.last_recovery_anchor
                    if tried is None or math.dist(walk_anchor, tried) >= 4:
                        anchor = self.last_recovery_anchor = walk_anchor
                # Bound verification work even if a sweep has already filled
                # the queue. Select across the interval rather than using only
                # the earliest views of a wall.
                limit = 8 if cold_walk and paired else 6
                keep = np.linspace(0, count - 1, min(count, limit), dtype=int)
                chosen = list(dict.fromkeys([*paired[-2:], *keep]))[:limit]
                batch = [self.samples[i] for i in sorted(chosen)]
                if cold_walk and paired:
                    self.copy_priority_used = True
                self.in_flight = [view for view, _, _ in batch]
                self.samples.clear()
                self.busy = True
                self.first_sample = -math.inf
                self.pending_search = threading.Event()
                threading.Thread(
                    target=self._run, args=(batch, walking, anchor, self.pending_search), daemon=True,
                ).start()
        return None

    def add_walk_proposals(self, raw, proposals, *, gray=None):
        # The regional worker can finish after a reset or a change of scene.
        # A hypothesis belongs to its exact image. Retain that image if a
        # similar, less informative view was queued in its place.
        with self.lock:
            if not self.collecting_walk:
                return
            paired = gray is not None and has_copied_facade(proposals)
            meaningful_view = gray is not None and any(pose["supports"] >= 36 for pose in proposals)
            slot = next((i for i, (_, sample, _) in enumerate(self.samples) if sample is raw), None)
            if slot is not None:
                thumb, _, existing = self.samples[slot]
                ranked = sorted([*proposals, *existing], key=lambda row: -row["supports"])
                ranked.sort(key=lambda row: not row.get("copiedFacade", False))
                self.samples[slot] = thumb, raw, ranked[:3]
            elif paired or meaningful_view:
                thumb = cv2.resize(gray, (64, 36), interpolation=cv2.INTER_AREA).astype(np.int16)
                similar = next((i for i, (old, _, _) in enumerate(self.samples) if same_view(thumb, old)), None)
                if similar is None:
                    self.samples.append((thumb, raw, proposals))
                    if len(self.samples) == 1:
                        self.first_sample = time.monotonic()
                    if len(self.samples) > self._sample_limit():
                        self.samples.pop(0)
                elif not self.samples[similar][2] or (paired and not has_copied_facade(self.samples[similar][2])):
                    self.samples[similar] = thumb, raw, proposals
            if (paired and len(self.samples) >= 4 and not self.copy_priority_used
                    and self.pending_search and not self.pending_search.is_set()
                    and self.phase in {"material_search", "global_search", "rendering_candidates", "local_search"}):
                # Supersede a broad, unfocused scan once per session. Both
                # hypotheses still need independent geometric verification.
                self.pending_search.set()

    def _keep_view(self, raw, gray, proposals, now):
        full = len(self.samples) >= self._sample_limit()
        if full and not (self.busy and self.collecting_walk):
            return
        with Image.open(BytesIO(raw)) as image:
            detailed = image.width >= 1280
        if detailed:
            self.detailed_samples = True
            self.last_detail = now
        elif now - self.last_detail < 2:
            return
        elif self.detailed_samples and now - self.last_detail > 5:
            self.detailed_samples = False
        if now - self.last_sample < (0.3 if detailed else 0.55):
            return
        self.last_sample = now
        thumb = cv2.resize(gray, (64, 36), interpolation=cv2.INTER_AREA).astype(np.int16)
        # Keep dark scenes that have a foreground proposal, and reject
        # frozen views and isolated changes before queuing a new search.
        proposed_batch = bool(proposals) or any(hints for _, _, hints in self.samples)
        if np.std(thumb) < (4 if proposed_batch else 8):
            return
        if (
            any(same_view(thumb, old) for old in self.in_flight)
            or any(same_view(thumb, old) for old in self.searched)
            or any(same_view(thumb, old) for old, _, _ in self.samples)
        ):
            return
        if not self.samples:
            self.first_sample = now
            if not self.busy:
                self.phase = "collecting_views"
        strongest = sorted(proposals, key=lambda row: -row["supports"])[:3]
        if full:
            self.samples.pop(0)
        self.samples.append((thumb, raw, strongest))

    def _phase(self, phase, cancelled):
        with self.lock:
            if cancelled.is_set():
                raise SearchCancelled
            self.phase = phase

    def _run(self, batch, walking, walk_anchor, cancelled):
        state = "no_verified_position"
        started = time.monotonic()
        result = None
        print(f"World search started: {len(batch)} distinct frames", flush=True)

        def fresh_walk_views_ready(minimum):
            with self.lock:
                return not cancelled.is_set() and self.collecting_walk and len(self.samples) >= minimum

        try:
            with tempfile.TemporaryDirectory(dir=self.directory, prefix="survey-") as tmp:
                folder = Path(tmp)
                frames = []
                for i, (_, raw, _) in enumerate(batch):
                    path = folder / f"frame-{i:02}.jpg"
                    path.write_bytes(raw)
                    frames.append(path)
                try:
                    material_index = self.cfg.get("materialIndex")
                    if walking:
                        from scripts.pilot.world_map_lab.serve_world_navmesh import pedestrian_release

                        walk_folder = pedestrian_release(self.cfg["folder"])
                    else:
                        walk_folder = None
                    result = acquire(
                        self.cfg, frames, folder, self.planner, lambda phase: self._phase(phase, cancelled),
                        walk_anchor=walk_anchor,
                        walk_folder=walk_folder,
                        material_index=None if walk_anchor is not None else material_index,
                        cancelled=cancelled,
                        proposals=[hints for _, _, hints in batch] if walking else None,
                        refresh_ready=fresh_walk_views_ready if walking else None,
                        resident_search=self.resident_search,
                    )
                    print(
                        "World search finished:",
                        {
                            key: result.get(key)
                            for key in ("candidatesChecked", "framesWithPose", "ambiguous")
                        },
                        flush=True,
                    )
                    # Dense geometry may verify the last camera direction even when
                    # that view has too few landmarks for the sparse tracking atlas.
                    seed = result.get("latestConfirmedPose")
                    with self.lock:
                        if cancelled.is_set():
                            raise SearchCancelled
                        if self.dense_walk and seed and result.get("pose") and not result["ambiguous"]:
                            self.recent_walk.remember(seed, seconds=60, recheck_live_heading=True)
                    if (
                        result.get("trackingAtlas")
                        and result.get("pose")
                        and not result["ambiguous"]
                    ):
                        bank = Locator(folder / "tracking.npz", self.revision)
                        with self.lock:
                            if cancelled.is_set():
                                raise SearchCancelled
                            if walking:
                                try:
                                    latest = self.directory / "tracking.npz"
                                    previous = self.bank
                                    # A one-view fix may be correct and still cover
                                    # fewer camera angles than the previous atlas.
                                    if previous is not None and previous not in self.walk_banks.values():
                                        trace = previous.meta.get("visualTrace", [])
                                        if trace and previous.meta.get("verifiedViews") and latest.exists():
                                            self.store_walk_bank(latest, previous, trace[0])
                                    self.store_walk_bank(folder / "tracking.npz", bank, result["pose"]["eye"])
                                except OSError as exc:
                                    print(f"Could not extend the verified walking cache: {exc}", flush=True)
                            (folder / "tracking.npz").replace(self.directory / "tracking.npz")
                            self.bank = bank
                        state = "tracking"
                finally:
                    with ZipFile(folder / "frames.zip", "w") as archive:
                        for frame in frames:
                            archive.write(frame, frame.name)
                    for name in (
                        "frames.zip",
                        "search.log",
                        "global.json",
                        "local.json",
                        "geometry.json",
                        "search-passes.json",
                    ):
                        if (folder / name).exists():
                            (folder / name).replace(self.directory / ("last-" + name))
                    survey = folder / "views/survey.json"
                    if survey.is_file():
                        survey.replace(self.directory / "last-survey.json")
        except SearchCancelled:
            print("World search cancelled", flush=True)
        except Exception as exc:
            print(f"World search failed: {type(exc).__name__}: {exc}", flush=True)
            state = "search_error"
        finally:
            with self.lock:
                was_cancelled = cancelled.is_set()
                if was_cancelled:
                    state = "collecting_views"
                elif result is not None:
                    self.last_batch = dict(
                        views=len(batch),
                        framesWithPose=result.get("framesWithPose", 0),
                        candidatesChecked=result.get("candidatesChecked", 0),
                        elapsedSeconds=round(time.monotonic() - started, 1),
                        ambiguous=result.get("ambiguous") is True,
                        confirmedViews=result.get("confirmedFrames", 0),
                        completedAt=round(time.monotonic() * 1000),
                    )
                recheck = (
                    not was_cancelled and result is not None and result.get("recheckCopiedViews")
                    and not self.copy_recheck_used and self.collecting_walk
                    and len(self.samples) >= 4 and time.monotonic() - self.last_seen <= 5
                )
                if recheck:
                    self.copy_recheck_used = True
                    old = np.linspace(0, len(batch) - 1, min(len(batch), 4), dtype=int)
                    new = np.linspace(0, len(self.samples) - 1, 4, dtype=int)
                    self.samples = [batch[i] for i in old] + [self.samples[i] for i in new]
                elif not was_cancelled and walk_anchor is not None and state != "tracking":
                    # Give the same recent views a global search if the nearby area failed.
                    if self.collecting_walk and time.monotonic() - self.last_seen <= 5:
                        self.samples = (batch + self.samples)[-10:]
                        self.first_sample = time.monotonic() - 9
                elif not was_cancelled and state != "search_error":
                    self.searched = (self.searched + self.in_flight)[-20:]
                self.in_flight = []
                self.phase, self.busy = state, False
                self.pending_search = None
                self.retry = time.monotonic() + (10 if state == "search_error" else 0)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--planner", default="http://127.0.0.1:8817")
    p.add_argument(
        "--walk-folder", type=Path, help="Refine visual matches on the published walking mesh"
    )
    alternate = p.add_mutually_exclusive_group()
    alternate.add_argument(
        "--wide-search",
        action="store_true",
        help="Verify more image-retrieved map areas with a coarser survey",
    )
    alternate.add_argument(
        "--material-index",
        type=Path,
        help="Rank areas using an additional index built from source-map textures",
    )
    p.add_argument("frames", type=Path, nargs="+")
    args = p.parse_args()
    result = acquire(
        read_config(args.config),
        args.frames,
        args.output,
        args.planner,
        lambda phase: print(phase, flush=True),
        walk_folder=args.walk_folder,
        wide_search=args.wide_search,
        material_index=args.material_index,
    )
    print(json.dumps({k: v for k, v in result.items() if k != "comparisons"}))

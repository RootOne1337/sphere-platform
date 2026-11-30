"""Verify globally retrieved locations by matching RGB against mesh-rendered RGB and depth."""

import argparse
import base64
import hashlib
import json
import math
import time
from itertools import combinations
from pathlib import Path

import cv2
import numpy as np
from playwright.sync_api import sync_playwright
from scipy.spatial import cKDTree

from scripts.pilot.route_roma_runtime import RomaProcess, Runtime
from scripts.pilot.world_map_lab.bake_world_course import renderer
from scripts.pilot.world_map_lab.check_destination_district import lift
from scripts.pilot.world_map_lab.live_destination_atlas import SIZE, Locator, features
from scripts.pilot.world_map_lab.source_place_aliases import PlaceAliases


def source_observation(page, pose, focal):
    jpg, packed = page.evaluate("p=>mapReferenceRGBD(p)", pose)
    bgr = cv2.imdecode(np.frombuffer(base64.b64decode(jpg), np.uint8), cv2.IMREAD_COLOR)
    depth = (
        np.frombuffer(base64.b64decode(packed), "<u2").reshape(SIZE[::-1]).astype(np.float32) / 128
    )
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    corners = cv2.goodFeaturesToTrack(gray, 3000, 0.002, 5)
    if corners is None:
        return None
    uv = corners[:, 0]
    x, y = uv.round().astype(int).T
    x = np.clip(x, 1, SIZE[0] - 2)
    y = np.clip(y, 1, SIZE[1] - 2)
    z = depth[y, x]
    change = np.maximum.reduce(
        [np.abs(depth[y + dy, x + dx] - z) for dx, dy in [(0, 1), (0, -1), (1, 0), (-1, 0)]]
    )
    keep = (z > 1) & (z < 180) & (change < 0.12 + 0.02 * z)
    if keep.sum() < 48:
        return None
    rgb = cv2.cvtColor(cv2.resize(bgr, (960, 540)), cv2.COLOR_BGR2RGB)
    return (
        rgb,
        ((uv[keep] + 0.5) * 1.5 - 0.5).astype(np.float32),
        lift(uv[keep], z[keep], focal, pose),
    )


def match_reference_views(worker, queries, observations, *, overlap=True):
    """Render one view ahead while the independent matcher process works."""
    observations = iter(observations)
    current = next(observations, None)
    while current is not None:
        frame, delta, yaw, rgb, pixels, world = current
        if not worker.submit(queries[frame], [(frame, rgb, pixels)]):
            raise RuntimeError("GPU matcher busy")
        upcoming = next(observations, None) if overlap else None
        reply = None
        while worker.status == "matching":
            reply = worker.poll()
            if reply is None and worker.status == "matching":
                time.sleep(0.005)
        if reply is None:
            raise RuntimeError(f"GPU matcher did not return correspondences ({worker.failure})")
        yield frame, delta, yaw, pixels, world, *reply[0]
        current = upcoming if overlap else next(observations, None)


def source_views(page, eye, heading, pitch, focal, views, frame_pitches=None):
    for frame, delta in views:
        yaw = heading + delta
        estimate = frame_pitches[frame] if frame_pitches else None
        obs = source_observation(page, [*eye, yaw, pitch if estimate is None else estimate], focal)
        if obs is not None:
            yield frame, delta, yaw, *obs


def consistent_with_material_hint(world, pixels, hint, focal):
    """Exclude weak dense matches far from a texture-derived projection."""
    x, y, z, yaw, pitch = hint
    rel = np.asarray(world) - [x, y, z]
    sy, cy = math.sin(yaw), math.cos(yaw)
    sp, cp = math.sin(pitch), math.cos(pitch)
    along = rel[:, 0] * cy + rel[:, 1] * sy
    depth = along * cp + rel[:, 2] * sp
    denominator = np.maximum(depth, 0.5)
    row = along * sp - rel[:, 2] * cp
    column = rel[:, 0] * sy - rel[:, 1] * cy
    expected = focal * np.column_stack((column, row)) / denominator[:, None] + [319.5, 179.5]
    limit = 28 + np.minimum(85, 420 / denominator)
    return (depth > 1.0) & (np.linalg.norm(expected - pixels, axis=1) <= limit)


def consistent_views(rows):
    confirmed = []
    for a, b in combinations(rows, 2):
        first, second = a["pose"], b["pose"]
        angle = math.remainder(a["delta"] - b["delta"], 2 * math.pi)
        independent_angles = a["frame"] != b["frame"] and abs(angle) >= 0.32
        # When parked, two spatially separated source cameras can independently
        # constrain the same live view. Require tighter agreement for this case.
        stereo = (
            a["frame"] == b["frame"]
            and a["site"] >= 0
            and b["site"] >= 0
            and a["site"] != b["site"]
            and math.dist(a["sourceEye"], b["sourceEye"]) >= 8
            and min(first["supports"], second["supports"]) >= 60
        )
        if not independent_angles and not stereo:
            continue
        residual = math.remainder(first["heading"] - second["heading"] - angle, 2 * math.pi)
        if math.dist(first["eye"], second["eye"]) <= (0.45 if stereo else 1) and abs(
            residual
        ) <= math.radians(2 if stereo else 5):
            confirmed.extend((first, second))
    return confirmed


def latest_confirmed_view(rows, confirmed):
    """Use the last geometrically agreed view to initialize a fresh local solve."""
    confirmed_ids = {id(pose) for pose in confirmed}
    newest = max(
        (r for r in rows if id(r["pose"]) in confirmed_ids),
        key=lambda r: (r["frame"], r["pose"]["supports"]),
        default=None,
    )
    return newest["pose"] if newest else None


def geometric_consensus(rows, confirmed):
    confirmed = list({id(pose): pose for pose in confirmed}.values())
    best = max(confirmed, key=lambda pose: pose["supports"], default=None)
    if best is None:
        return None, False
    if all(math.dist(a["eye"], b["eye"]) <= 1.5 for a, b in combinations(confirmed, 2)):
        return best, False
    if any(math.dist(best["eye"], pose["eye"]) > 0.9 for pose in confirmed):
        return None, True

    # Two edge estimates can exceed the pairwise diameter even though all
    # observations agree with a tightly supported center. Require three
    # distinct live directions around that center before resolving the spread.
    ids = {id(pose) for pose in confirmed}
    reference = next(row for row in rows if row["pose"] is best)
    bearings = []
    for row in rows:
        pose = row["pose"]
        if (
            row["group"] != reference["group"]
            or id(pose) not in ids
            or math.dist(pose["eye"], best["eye"]) > 0.35
        ):
            continue
        turn = math.remainder(row["delta"] - reference["delta"], math.tau)
        if abs(math.remainder(pose["heading"] - best["heading"] - turn, math.tau)) > math.radians(2):
            continue
        if all(abs(math.remainder(turn - other, math.tau)) >= 0.32 for other in bearings):
            bearings.append(turn)
    return (best, False) if len(bearings) >= 3 else (None, True)


def write_tracking_atlas(path, images, anchors, rows, pose, focal, revision, *, confirmed=()):
    """Only expose live appearance backed by measured 2D-to-source-mesh inliers."""
    detector = cv2.SIFT_create(nfeatures=2400, contrastThreshold=0.018)
    views, desc, xyz, ids, pixels, points, trace, verified = [], [], [], [], [], [], [], []
    confirmed_ids = {id(p) for p in confirmed}
    offsets = [0]
    for frame in sorted({r["frame"] for r in rows if r["pose"]}):
        choices = [
            (i, r)
            for i, r in enumerate(rows)
            if r["frame"] == frame and r["pose"] and math.dist(pose["eye"], r["pose"]["eye"]) <= 1
        ]
        if not choices:
            continue
        idx, row = max(choices, key=lambda item: (
            id(item[1]["pose"]) in confirmed_ids, item[1]["pose"]["supports"],
        ))
        uv, world = anchors[idx]["pixels"], anchors[idx]["world"]
        gray = cv2.resize(
            cv2.cvtColor(images[frame], cv2.COLOR_BGR2GRAY), SIZE, interpolation=cv2.INTER_AREA
        )
        keypoints, descriptors = features(gray, detector)
        distance, neighbor = cKDTree(uv).query(keypoints)
        keep = distance <= 1.7
        geometry = row["pose"] if id(row["pose"]) in confirmed_ids else None
        if keep.sum() < 10 and geometry is None:
            continue
        if keep.sum() >= 10:
            ids.append(np.full(keep.sum(), len(views), np.int16))
            desc.append(descriptors[keep])
            xyz.append(world[neighbor[keep]])
        verified.append(geometry)
        views.append(gray)
        pixels.append(uv)
        points.append(world)
        trace.append(row["pose"]["eye"])
        offsets.append(offsets[-1] + len(uv))
    if not desc:
        return False
    meta = dict(
        source="source-map-grid",
        independentScenery=True,
        revision=revision,
        coverageRadius=16.0,
        visualTrace=trace,
        verifiedViews=verified,
        trainingViews=len(views),
        landmarks=sum(len(a) for a in xyz),
        width=SIZE[0],
        height=SIZE[1],
    )
    tmp = path.with_suffix(".partial")
    with tmp.open("wb") as f:
        np.savez_compressed(
            f,
            desc=np.concatenate(desc),
            xyz=np.concatenate(xyz),
            views=np.stack(views),
            viewIds=np.concatenate(ids),
            trackOffsets=offsets,
            trackPixels=np.concatenate(pixels),
            trackXYZ=np.concatenate(points),
            meta=json.dumps(meta),
            intrinsics=[focal, focal, 319.5, 179.5],
        )
    tmp.replace(path)
    return True


def run(args):
    source = json.loads(args.results.read_bytes())
    if source.get("frameDigests") != [
        hashlib.sha256(p.read_bytes()).hexdigest() for p in args.frames
    ]:
        raise ValueError("query images or frame order differ from the retrieval")
    gallery = json.loads(args.survey.read_bytes()) if args.survey else None
    if gallery and gallery["revision"] != source["revision"]:
        raise ValueError("local survey and retrieval revision differ")
    meta = json.loads(args.scene.read_bytes())
    if source["revision"] != meta["revision"]:
        raise ValueError("map revision mismatch")
    instances = getattr(args, "instances", None)
    aliases = PlaceAliases(instances, source["revision"]) if instances else None
    if args.output.exists():
        raise FileExistsError(args.output)
    images = [cv2.imread(str(file)) for file in args.frames]
    if not images or any(im is None for im in images):
        raise ValueError("missing live RGB")
    cv2.setNumThreads(2)
    started_at = time.perf_counter()
    worker = RomaProcess(
        Runtime(args.interpreter.resolve(strict=True), args.matcher.resolve(strict=True)),
        match_timeout=12,
        cache_query=True,
    )
    evidence = []
    confirmed = []
    anchors = {}
    pnp_seconds = 0.0
    try:
        renderer_started_at = time.perf_counter()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, args=["--enable-gpu", "--use-angle=d3d11"])
            fq = source.get("focalAt640") or args.stream_focal
            if not fq:
                raise ValueError("stream lens required for a nonrotating frame")
            pitches = source.get("framePitchRadians")
            if pitches is not None and (len(pitches) != len(images) or any(
                p is not None and (not isinstance(p, (float, int)) or not math.isfinite(p) or abs(p) > .71)
                for p in pitches
            )):
                raise ValueError("invalid per-frame camera pitch")
            page, fr = renderer(browser, args.planner, args.scene, SIZE,
                                focal_at_640=fq if pitches and any(p is not None for p in pitches) else None)
            renderer_ready_at = time.perf_counter()
            # The matching child warms independently of Chrome and source tiles.
            while worker.status == "warming":
                worker.poll()
                if worker.status == "warming":
                    time.sleep(0.025)
            if not worker.available:
                raise RuntimeError(f"GPU matcher unavailable ({worker.failure})")
            verification_started_at = time.perf_counter()
            camera = np.float64([[fq, 0, 319.5], [0, fq, 179.5], [0, 0, 1.0]])
            # Approximate matched angular resolution for the dense image matcher.
            # Undo this crop before using the actual stream intrinsics for PnP.
            zoom = fr / fq
            affine = np.float32([[zoom, 0, (1 - zoom) * 479.5], [0, zoom, (1 - zoom) * 269.5]])
            queries = [
                cv2.warpAffine(
                    cv2.cvtColor(cv2.resize(im, (960, 540)), cv2.COLOR_BGR2RGB), affine, (960, 540)
                )
                for im in images
            ]
            groups = list(enumerate(source["results"]))
            if getattr(args, "prefer_recent", False):
                groups.sort(key=lambda item: max(item[1]["frames"], default=-1), reverse=True)
                if gallery:
                    groups = [item for item in groups if len(images) - 1 in item[1]["frames"]]
            for g, group in groups:
                views = []
                for k in group["frames"]:
                    a = group["relativeYaw"][str(k)]
                    if all(abs(math.remainder(a - b, 2 * math.pi)) > 0.32 for _, b in views):
                        views.append((k, a))
                # Use a measured one-view hypothesis to render closer to the query and
                # challenge it from other live directions before publishing any position.
                candidates = list(group["candidates"][: args.candidates])
                initial_count = len(candidates)
                tried_neighbors = refined_pose = False
                for rank, candidate in enumerate(candidates):
                    eye = candidate["eye"]
                    pitch = float(candidate.get("pitch", -0.015))
                    if not math.isfinite(pitch) or abs(pitch) > math.pi / 3:
                        raise ValueError("invalid reference pitch")
                    pitch_estimates = pitches if "pitch" not in candidate else None
                    observations = source_views(
                        page, eye, candidate["yaw"], pitch, fr,
                        views[: (12 if rank >= initial_count else args.views)], pitch_estimates,
                    )
                    for k, delta, yaw, px, xyz, ids, xy in match_reference_views(
                        worker, queries, observations
                    ):
                        dst = ((xy - [479.5, 269.5]) / zoom + [479.5, 269.5] + 0.5) / 1.5 - 0.5
                        # Require distinct image patches in both images before geometric fitting.
                        selected = []
                        refs = set()
                        targets = set()
                        hint = candidate.get("materialCameraHint")
                        relevant = None if hint is None else consistent_with_material_hint(xyz[ids], dst, hint, fq)
                        for n, j in enumerate(ids):
                            if relevant is not None and not relevant[n]:
                                continue
                            a = tuple((px[j] / 10).astype(int))
                            b = tuple((dst[n] / 7).astype(int))
                            if a in refs or b in targets:
                                continue
                            refs.add(a)
                            targets.add(b)
                            selected.append(n)
                        solver = Locator.__new__(Locator)
                        solver.meta = {"source": "source-map-grid", "independentScenery": True}
                        solver.origin = np.asarray(eye, dtype=np.float64)
                        src = xyz[ids[selected]]
                        pixels = dst[selected]
                        # Verified texture correspondences can complement points
                        # on the surrounding geometry, but cannot authorize a pose alone.
                        if hint is not None and len(selected) >= 24 and "materialWorld" in candidate:
                            material = np.asarray(candidate["materialWorld"])
                            live = np.asarray(candidate["materialPixels"])
                            already = np.any(
                                np.linalg.norm(live[:, None, :] - pixels[None, :, :], axis=2) < 3, axis=1
                            )
                            src = np.concatenate((src, material[~already]))
                            pixels = np.concatenate((pixels, live[~already]))
                        src = (src - solver.origin).astype(np.float32)
                        measured = {}
                        diagnostic = {"rejection": "insufficient_correspondences"} if len(src) < 24 else {}
                        pnp_started_at = time.perf_counter()
                        fix = (
                            solver.solve_with_camera(
                                camera,
                                src,
                                pixels.astype(np.float32),
                                None,
                                inliers=measured if args.tracking_atlas or aliases else None,
                                diagnostics=diagnostic,
                            )
                            if len(src) >= 24
                            else None
                        )
                        pnp_seconds += time.perf_counter() - pnp_started_at
                        if fix is not None and aliases is not None:
                            copy = aliases.competitor(fix, measured)
                            if copy is not None:
                                diagnostic["ambiguousCopy"] = copy.tolist()
                                fix = None
                        if measured:
                            anchors[len(evidence)] = measured
                        evidence.append(
                            dict(
                                group=g,
                                rank=rank,
                                site=candidate["site"],
                                sourceEye=eye,
                                sourceYaw=yaw,
                                sourcePitch=pitch if not pitch_estimates or pitch_estimates[k] is None else pitch_estimates[k],
                                frame=k,
                                delta=delta,
                                correspondences=len(src),
                                pose=fix,
                                **diagnostic,
                            )
                        )
                    if rank == len(candidates) - 1 and not refined_pose:
                        measured_rows = sorted(
                            (e for e in evidence if e["group"] == g and e["pose"]),
                            key=lambda e: -e["pose"]["supports"],
                        )
                        extra = []
                        for row in measured_rows:
                            fix = row["pose"]
                            heading = fix["heading"] - row["delta"]
                            if any(
                                math.dist(other["eye"], fix["eye"]) < 2
                                and math.cos(other["yaw"] - heading) > 0.99
                                for other in extra
                            ):
                                continue
                            extra.append(dict(
                                eye=fix["eye"], yaw=heading, pitch=fix["pitch"], site=-1 - len(extra),
                            ))
                            if len(extra) == 3:
                                break
                        if extra:
                            if len(views) == 1 and measured_rows[0]["pose"]["supports"] >= 60:
                                row = measured_rows[0]
                                fix = row["pose"]
                                eye = np.asarray(fix["eye"])
                                yaw = fix["heading"]
                                forward = np.array([math.cos(yaw), math.sin(yaw)])
                                side = np.array([-forward[1], forward[0]])
                                delta = eye[:2] - np.asarray(row["sourceEye"][:2])
                                if np.linalg.norm(delta) > 0.1:
                                    offset = 5.0 * delta / np.linalg.norm(delta)
                                else:
                                    offset = 9.0 * side
                                next_site = max(c["site"] for c in candidates) + 1
                                # A pair of nearer lateral views still has a
                                # nine-metre baseline and keeps more of the scene visible.
                                for step in (offset, 4.5 * side, -4.5 * side):
                                    aim = 25 * forward - step
                                    extra.append(dict(
                                        eye=[*(eye[:2] + step).tolist(), float(eye[2])],
                                        yaw=math.atan2(aim[1], aim[0]) - row["delta"],
                                        pitch=fix["pitch"], site=next_site,
                                    ))
                                    next_site += 1
                            refined_pose = True
                            candidates.extend(extra)
                        elif gallery and not tried_neighbors:
                            tried_neighbors = True
                            rows = [e for e in evidence if e["group"] == g]
                            best = max(rows, key=lambda e: e["correspondences"], default=None)
                            if best and best["correspondences"] >= 32:
                                parent = candidates[best["rank"]]
                                neighbors = sorted(
                                    enumerate(gallery["eyes"]),
                                    key=lambda item: math.dist(item[1], parent["eye"]),
                                )
                                for site, eye in neighbors:
                                    if len(candidates) >= initial_count + 6:
                                        break
                                    dist = math.dist(eye, parent["eye"])
                                    if dist < 3 or dist > 28 or abs(eye[2] - parent["eye"][2]) > 2:
                                        continue
                                    if any(
                                        c["site"] == site
                                        and math.cos(c["yaw"] - parent["yaw"]) > 0.995
                                        for c in candidates
                                    ):
                                        continue
                                    candidates.append(dict(site=site, eye=eye, yaw=parent["yaw"]))
                confirmed.extend(
                    consistent_views([e for e in evidence if e["group"] == g and e["pose"]])
                )
            verification_ready_at = time.perf_counter()
            browser.close()
    finally:
        worker.close()
    pose, ambiguous = geometric_consensus(evidence, confirmed)
    agreed = {id(item) for item in confirmed} if pose is not None else set()
    result = dict(
        candidatesChecked=len(evidence),
        confirmedFrames=len({row["frame"] for row in evidence if id(row["pose"]) in agreed}),
        framesWithPose=len({e["frame"] for e in evidence if e["pose"] is not None}),
        comparisonsWithPose=sum(e["pose"] is not None for e in evidence),
        pose=pose,
        latestConfirmedPose=None if ambiguous else latest_confirmed_view(evidence, confirmed),
        ambiguous=ambiguous,
        frameDigests=source["frameDigests"],
        timingMs=dict(
            rendererSetup=round(1000 * (renderer_ready_at - renderer_started_at), 1),
            remainingMatcherWarmup=round(1000 * (verification_started_at - renderer_ready_at), 1),
            candidateVerification=round(1000 * (verification_ready_at - verification_started_at), 1),
            pnpAndGeometry=round(1000 * pnp_seconds, 1),
            total=round(1000 * (time.perf_counter() - started_at), 1),
        ),
        comparisons=evidence,
    )
    if args.tracking_atlas and result["pose"]:
        result["trackingAtlas"] = write_tracking_atlas(
            args.tracking_atlas, images, anchors, evidence, result["pose"], fq, source["revision"],
            confirmed=confirmed,
        )
    args.output.write_text(json.dumps(result, allow_nan=False), encoding="utf8")
    print({k: v for k, v in result.items() if k != "comparisons"}, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("scene", "results", "interpreter", "matcher", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--survey", type=Path)
    parser.add_argument("--tracking-atlas", type=Path)
    parser.add_argument("--instances", type=Path)
    parser.add_argument("--planner", default="http://127.0.0.1:8817")
    parser.add_argument("--stream-focal", type=float)
    parser.add_argument("--views", type=int, default=5)
    parser.add_argument("--candidates", type=int, default=8)
    parser.add_argument("--prefer-recent", action="store_true")
    parser.add_argument("frames", type=Path, nargs="+")
    run(parser.parse_args())

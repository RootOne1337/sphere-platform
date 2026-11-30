"""Verify image-retrieved map candidates using RootSIFT and the source depth."""

import argparse
import base64
import hashlib
import json
import math
from itertools import combinations
from pathlib import Path

import cv2
import numpy as np
from playwright.sync_api import sync_playwright

from scripts.pilot.world_map_lab.bake_world_course import renderer
from scripts.pilot.world_map_lab.check_destination_district import lift
from scripts.pilot.world_map_lab.live_destination_atlas import SIZE, Locator, features
from scripts.pilot.world_map_lab.source_place_aliases import PlaceAliases
from scripts.pilot.world_map_lab.verify_world_scene_candidates import (
    consistent_views, latest_confirmed_view, write_tracking_atlas,
)
from scripts.pilot.world_map_lab.world_scene_retrieval import infer_frame_pitches


def detail_features(gray, detector):
    keys, desc = detector.detectAndCompute(gray, None)
    if desc is None:
        return np.empty((0, 2), np.float32), np.empty((0, 128), np.float32)
    pixels = np.float32([key.pt for key in keys])
    return pixels, np.sqrt(desc / np.maximum(desc.sum(1, keepdims=True), 1.0))


def reference(page, pose, focal, detector, contrast=None, *, detail=False):
    encoded, packed = page.evaluate("p=>mapReferenceRGBD(p)", pose)
    image = cv2.imdecode(np.frombuffer(base64.b64decode(encoded), np.uint8), 0)
    depth = np.frombuffer(base64.b64decode(packed), "<u2").reshape(image.shape) / 128.0
    gray = contrast.apply(image) if contrast else image
    pixels, descriptors = (detail_features(gray, detector) if detail else features(gray, detector))
    if not len(descriptors):
        return None
    x, y = pixels.round().astype(int).T
    x, y = np.clip(x, 1, image.shape[1] - 2), np.clip(y, 1, image.shape[0] - 2)
    z = depth[y, x]
    variation = np.maximum.reduce(
        [np.abs(depth[y + dy, x + dx] - z) for dx, dy in ((0, 1), (0, -1), (1, 0), (-1, 0))]
    )
    keep = (z > 1) & (z < 140) & (variation < 0.18 + 0.03 * z)
    if np.count_nonzero(keep) < 30:
        return None
    scale = SIZE[0] / image.shape[1]
    return lift((pixels[keep] + .5) * scale - .5, z[keep], focal * scale, pose), descriptors[keep]


def mutual_matches(matcher, left, right):
    if len(left) < 2 or len(right) < 2:
        return []

    def distinct(a, b):
        return {
            first.queryIdx: first.trainIdx
            for first, second in matcher.knnMatch(a, b, k=2)
            if first.distance < 0.78 * second.distance
        }

    backward = distinct(right, left)
    return [(i, j) for i, j in distinct(left, right).items() if backward.get(j) == i]


def independent_pair(rows):
    """Agree on location using two independently verified directions."""
    for first, second in combinations(rows, 2):
        if first["frame"] == second["frame"] or first["site"] != second["site"]:
            continue
        a, b = first["pose"], second["pose"]
        if (
            min(a["supports"], b["supports"]) >= 32
            and math.dist(a["eye"], b["eye"]) <= 1.0
            and abs(math.remainder(a["heading"] - b["heading"], math.tau)) >= .32
        ):
            yield a
            yield b


def confirm_pair(rows, independent):
    """A second pose can confirm a copy only when another frame identifies the site."""
    for first, second in combinations(rows, 2):
        if first["frame"] == second["frame"] or first.get("ambiguousCopy") and second.get("ambiguousCopy"):
            continue
        a, b = first["pose"], second["pose"]
        # A genuinely new capture can keep its camera still at a distinctive
        # site. Admit that case only with two large, unaliased geometry solves.
        if (
            not (first.get("ambiguousCopy") or second.get("ambiguousCopy"))
            and min(a["supports"], b["supports"]) >= 160
            and math.dist(a["eye"], b["eye"]) <= .35
            and abs(math.remainder(a["heading"] - b["heading"], math.tau)) <= .045
            and (independent or abs(math.remainder(first["delta"] - second["delta"], math.tau)) <= .05)
        ):
            yield a
            yield b
            continue
        pair = [first, second]
        yield from independent_pair(pair) if independent else consistent_views(pair)


def reference_views(target, frame, delta, independent):
    if independent:
        fixed = target["views"].get(str(frame))
        if fixed is None:
            # Another image placed the camera here. Test map directions
            # without inferring a rotation from unrelated screen pixels.
            for offset in (0, .8, -.8, 1.6, -1.6, 2.4, -2.4, math.pi):
                yield target["eye"], target["yaw"] + offset
            return
        for offset in (0, -.18, .18):
            yield fixed["eye"], fixed["yaw"] + offset
        return
    for offset in (0, -.18, .18):
        yield target["eye"], target["yaw"] + delta + offset


def run(args):
    retrieved = json.loads(args.results.read_bytes())
    scene = json.loads(args.scene.read_bytes())
    if retrieved["revision"] != scene["revision"] or retrieved["frameDigests"] != [
        hashlib.sha256(path.read_bytes()).hexdigest() for path in args.frames
    ]:
        raise ValueError("scene or RGB differs from the retrieval inputs")
    fq = retrieved.get("focalAt640") or args.stream_focal
    if not fq or not 80 <= fq <= 1200 or args.output.exists():
        raise ValueError("expected calibrated RGB and a fresh output")
    images = [cv2.imread(str(path)) for path in args.frames]
    if any(image is None for image in images):
        raise ValueError("missing query image")
    cv2.setNumThreads(2)
    detail = getattr(args, "detail_pair", False) and len(images) == 2
    size = (960, 540) if detail else SIZE
    pitches = infer_frame_pitches(images, fq) if detail else (None,) * len(images)
    contrast = cv2.createCLAHE(2.5, (8, 8)) if detail else None
    detector = cv2.SIFT_create(nfeatures=3300 if detail else 1800, contrastThreshold=0.016)
    matcher = cv2.BFMatcher()
    grays = [cv2.resize(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), size, interpolation=cv2.INTER_AREA)
             for im in images]
    query = []
    for gray in grays:
        obs = contrast.apply(gray) if contrast else gray
        px, desc = detail_features(obs, detector) if detail else features(obs, detector)
        query.append(((px+.5) * (SIZE[0] / size[0]) - .5, desc))
    camera = np.float64([[fq, 0, 319.5], [0, fq, 179.5], [0, 0, 1]])
    instances = getattr(args, "instances", None)
    aliases = PlaceAliases(instances, retrieved["revision"]) if instances else None
    independent = retrieved.get("independentPair") is True
    if independent and (len(images) != 2 or not aliases or retrieved["frameDigests"][0] == retrieved["frameDigests"][1]):
        raise ValueError("independent pair requires two distinct RGB images and the source alias index")
    pair = len(images) == 2 and retrieved["frameDigests"][0] != retrieved["frameDigests"][1]
    evidence, anchors, confirmed = [], {}, []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--enable-gpu", "--use-angle=d3d11"])
        try:
            page, source_focal = renderer(browser, args.planner, args.scene, size,
                                          focal_at_640=fq if detail else None)
            for group_id, group in enumerate(retrieved["results"]):
                observations = []
                for target in group["candidates"][:6]:
                    for index in group["frames"][:6]:
                        pixels, desc = query[index]
                        if desc is None:
                            continue
                        delta = 0.0 if independent else group["relativeYaw"][str(index)]
                        for eye, yaw in reference_views(target, index, delta, independent):
                            pitch = pitches[index] if pitches[index] is not None else -0.045
                            ref_pose = [*eye, yaw, pitch]
                            ref = reference(page, ref_pose, source_focal, detector, contrast, detail=detail)
                            if ref is None:
                                continue
                            points, other = ref
                            pairs = mutual_matches(matcher, other, desc)
                            fix, inliers = None, {}
                            if len(pairs) >= 24:
                                a, b = np.array(pairs).T
                                solver = Locator.__new__(Locator)
                                solver.meta = {"source": "source-map-grid", "independentScenery": True}
                                solver.origin = np.asarray(eye, dtype=float)
                                fix = solver.solve_with_camera(
                                    camera, (points[a] - solver.origin).astype(np.float32),
                                    pixels[b].astype(np.float32), None, inliers=inliers,
                                )
                            row = dict(group=group_id, site=target["site"], sourceEye=eye,
                                       frame=index, delta=delta, pairs=len(pairs), pose=fix)
                            if fix and aliases:
                                copy = aliases.competitor(fix, inliers)
                                if copy is not None:
                                    row["ambiguousCopy"] = copy.tolist()
                                    if not pair:
                                        row["pose"] = fix = None
                            if fix:
                                anchors[len(evidence)] = inliers
                                observations.append(row)
                            evidence.append(row)
                            if fix and "ambiguousCopy" not in row:
                                break
                confirmed.extend(confirm_pair(observations, independent) if pair else consistent_views(observations))
        finally:
            browser.close()
    ambiguous = any(math.dist(a["eye"], b["eye"]) > 1.5 for a, b in combinations(confirmed, 2))
    pose = None if ambiguous else max(confirmed, key=lambda item: item["supports"], default=None)
    agreed = {id(item) for item in confirmed} if pose is not None else set()
    for row in evidence:
        if "ambiguousCopy" in row and id(row["pose"]) not in agreed:
            row["pose"] = None
    result = dict(method="rootsift", candidatesChecked=len(evidence), pose=pose, ambiguous=ambiguous,
                  latestConfirmedPose=latest_confirmed_view(evidence, confirmed) if agreed else None,
                  confirmedFrames=len({row["frame"] for row in evidence if id(row["pose"]) in agreed}),
                  framesWithPose=len({row["frame"] for row in evidence if row["pose"]}), comparisons=evidence)
    if args.tracking_atlas and pose:
        result["trackingAtlas"] = write_tracking_atlas(
            args.tracking_atlas, images, anchors, evidence, pose, fq, retrieved["revision"],
            confirmed=confirmed,
        )
    args.output.write_text(json.dumps(result, allow_nan=False), encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("scene", "results", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--tracking-atlas", type=Path)
    parser.add_argument("--instances", type=Path)
    parser.add_argument("--planner", default="http://127.0.0.1:8817")
    parser.add_argument("--stream-focal", type=float)
    parser.add_argument("--detail-pair", action="store_true")
    parser.add_argument("frames", type=Path, nargs="+")
    answer = run(parser.parse_args())
    print({key: value for key, value in answer.items() if key != "comparisons"}, flush=True)

"""Register an RGB landmark map to road coordinates and localize a HUD-free game frame."""

import argparse
import json
import math
from pathlib import Path

import cv2
import numpy as np
from scipy.spatial import cKDTree

from scripts.pilot.world_map_lab.export_full_game_world import digest
from scripts.pilot.world_map_lab.walking_camera_rotation import projected_turn, yaw_projection

SIZE = (640, 360)


def similarity(a, b):
    x, y = a - a.mean(0), b - b.mean(0)
    u, singular, v = np.linalg.svd(x.T @ y)
    signs = np.array([1.0, 1.0, np.linalg.det(u @ v)])
    rotation = (u * signs) @ v
    scale = (singular * signs).sum() / (x * x).sum()
    return scale, rotation, b.mean(0) - scale * a.mean(0) @ rotation


def registration(geometry, observations):
    cameras = geometry["cameras"]
    ts = np.array([c["ticks_90k"] / 90000 for c in cameras])
    centers = np.array([c["center"] for c in cameras])
    rows = [r for r in observations["rows"] if r.get("xyz") and ts[0] <= r["capture_s"] <= ts[-1]]
    a = np.array([[np.interp(r["capture_s"], ts, column) for column in centers.T] for r in rows])
    b = np.array([r["xyz"] for r in rows])
    if len(rows) < 24 or np.any(np.diff(ts) <= 0):
        raise ValueError("insufficient registered camera pairs")
    train = np.arange(len(rows)) % 3 != 0
    pool = np.flatnonzero(train)
    best = np.zeros(len(rows), bool)
    rng = np.random.default_rng(0)
    for _ in range(1500):
        ids = rng.choice(pool, 3, replace=False)
        if np.linalg.norm(np.cross(a[ids[1]] - a[ids[0]], a[ids[2]] - a[ids[0]])) < 0.005:
            continue
        scale, rot, offset = similarity(a[ids], b[ids])
        good = train & (np.linalg.norm(scale * a @ rot + offset - b, axis=1) < 1.0)
        if good.sum() > best.sum():
            best = good
    if (
        best.sum() < 0.75 * train.sum()
        or np.linalg.svd(a[best] - a[best].mean(0), compute_uv=False)[1] < 0.5
    ):
        raise ValueError("map anchors are insufficient or collinear")
    scale, rot, offset = similarity(a[best], b[best])
    error = np.linalg.norm(scale * a[~train] @ rot + offset - b[~train], axis=1)
    if np.percentile(error, 95) > 2.5:
        raise ValueError("registration disagreement on unused anchors")
    return (
        scale,
        rot,
        offset,
        dict(
            pairs=len(rows),
            heldout=len(error),
            p50=float(np.median(error)),
            p95=float(np.percentile(error, 95)),
        ),
    )


def features(gray, detector):
    keys, desc = detector.detectAndCompute(
        cv2.resize(gray, SIZE, interpolation=cv2.INTER_AREA), None
    )
    if desc is None:
        return np.empty((0, 2), np.float32), np.empty((0, 128), np.float32)
    return np.array([k.pt for k in keys], np.float32), np.sqrt(
        desc / np.maximum(desc.sum(1, keepdims=True), 1.0)
    )


def build(route_dir, geometry_path, observations_path, recording, revision, output):
    route = json.loads((route_dir / "route.json").read_bytes())
    geometry = json.loads(geometry_path.read_bytes())
    observations = json.loads(observations_path.read_bytes())
    cache = route_dir / route["cache_file"]
    if digest(cache) != route["cache_sha256"] or digest(recording) != observations["videoSha256"]:
        raise ValueError("recording or landmark cache differs from registration inputs")
    if geometry["source_manifest_sha256"] != digest(recording.with_name("manifest.json")):
        raise ValueError("recording manifest differs from camera reconstruction")
    cameras = geometry["cameras"]
    if route["reference_names"] != [c["image"] for c in cameras] or not np.allclose(
        route["camera_trace"], [c["center"] for c in cameras], atol=1e-6, rtol=0
    ):
        raise ValueError("camera geometry differs from indexed observations")
    scale, rot, offset, report = registration(geometry, observations)
    views, view_ids, tracked_pixels, tracked_world = [], [], [], []
    track_offsets = [0]
    packed = []
    points = []
    detector = cv2.SIFT_create(nfeatures=2000, contrastThreshold=0.018)
    with np.load(cache, allow_pickle=False) as data:
        grays, offsets, pixels, xyz = (data[n] for n in ("grays", "offsets", "pixels", "xyz"))
    h, w = grays.shape[1:]
    resize = np.array(SIZE) / [w, h]
    for i in range(0, len(grays), 2):
        start, end = offsets[i : i + 2]
        if end - start < 12:
            continue
        uv, desc = features(grays[i], detector)
        dist, idx = cKDTree((pixels[start:end] + 0.5) * resize - 0.5).query(uv)
        keep = dist < 1.6
        if keep.any():
            points.append((scale * xyz[start:end][idx[keep]] @ rot + offset).astype(np.float32))
            packed.append(desc[keep])
            view_ids.append(np.full(keep.sum(), len(views), dtype=np.int16))
            views.append(cv2.resize(grays[i], SIZE, interpolation=cv2.INTER_AREA))
            ref_pixels = ((pixels[start:end] + 0.5) * resize - 0.5).astype(np.float32)
            # Select distributed observations, bounding the per-candidate flow cost.
            _, sample = np.unique(np.floor(ref_pixels / 10).astype(int), axis=0, return_index=True)
            tracked_pixels.append(ref_pixels[sample])
            tracked_world.append((scale * xyz[start:end][sample] @ rot + offset).astype(np.float32))
            track_offsets.append(track_offsets[-1] + len(sample))
    desc = np.concatenate(packed)
    world = np.concatenate(points)
    intr = np.array(route["intrinsics"], float)
    intr[:2] *= resize
    intr[2:] = (intr[2:] + 0.5) * resize - 0.5
    trace = scale * np.array([camera["center"] for camera in cameras]) @ rot + offset
    meta = dict(
        visualTrace=trace.round(3).tolist(),
        coverageRadius=8.0,
        revision=revision,
        source=digest(recording),
        geometry=digest(geometry_path),
        registration=report,
        landmarks=len(world),
        trainingViews=len(grays[::2]),
        width=SIZE[0],
        height=SIZE[1],
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.with_suffix(".partial").open("wb") as f:
        np.savez_compressed(
            f,
            desc=desc,
            xyz=world,
            intrinsics=intr,
            meta=json.dumps(meta),
            views=np.stack(views),
            viewIds=np.concatenate(view_ids),
            trackOffsets=track_offsets,
            trackPixels=np.concatenate(tracked_pixels),
            trackXYZ=np.concatenate(tracked_world),
        )
    output.with_suffix(".partial").replace(output)
    return meta


def distributed_surface_support(world, pixels):
    """Reject a cold fix explained by just one repeated wall or road surface."""
    rng = np.random.default_rng(42)
    a, b, c = world[rng.integers(len(world), size=(96, 3))].transpose(1, 0, 2)
    normals = np.cross(b - a, c - a)
    lengths = np.linalg.norm(normals, axis=1)
    usable = lengths > 0.01
    if not usable.any():
        return False
    normals = normals[usable] / lengths[usable, None]
    distances = np.abs(normals @ world.T - np.sum(normals * a[usable], axis=1)[:, None])
    dominant = np.argmax((distances < 0.7).sum(1))
    # Six off-plane matches can constrain another pose independently. A tiny
    # cluster at one window edge is insufficient to resolve repeated facades.
    others = pixels[distances[dominant] > 0.7]
    return len(others) >= 6 and len(np.unique((others // 64).astype(int), axis=0)) >= 3


class MenuBackdrop:
    """Recognize the fixed launcher camera, including when the UI is absent from the stream."""

    def __init__(self, gray):
        sift = cv2.SIFT_create(nfeatures=1600, contrastThreshold=0.018)
        self.pixels, self.descriptors = features(gray, sift)
        if len(self.pixels) < 64:
            raise ValueError("launcher reference has too few visual landmarks")
        self.matcher = cv2.FlannBasedMatcher(dict(algorithm=1, trees=4), dict(checks=32))
        self.matcher.add([self.descriptors])
        self.matcher.train()

    def matches(self, observed):
        if observed is None:
            return False
        pixels, descriptors = observed
        if len(pixels) < 48:
            return False
        fixed = {}
        for first, second in self.matcher.knnMatch(descriptors, k=2):
            if first.distance >= 0.74 * second.distance:
                continue
            original = self.pixels[first.trainIdx]
            if np.linalg.norm(pixels[first.queryIdx] - original) <= 2.0:
                fixed[first.trainIdx] = (int(original[0]) // 160, int(original[1]) // 120)
        return len(fixed) >= 48 and len(set(fixed.values())) >= 6


class Locator:
    def __init__(self, path, revision):
        with np.load(path, allow_pickle=False) as bank:
            self.meta = json.loads(str(bank["meta"]))
            if self.meta["revision"] != revision:
                raise ValueError("visual and road map revisions differ")
            self.trace = np.array(self.meta["visualTrace"])
            self.world = bank["xyz"]
            self.views = bank["views"]
            self.view_ids = bank["viewIds"]
            self.track_offsets = bank["trackOffsets"]
            self.track_pixels = bank["trackPixels"]
            self.track_xyz = bank["trackXYZ"]
            fx, fy, cx, cy = bank["intrinsics"]
            self.k = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1]], dtype=np.float64)
            self.matcher = cv2.FlannBasedMatcher(dict(algorithm=1, trees=4), dict(checks=48))
            self.matcher.add([bank["desc"]])
            self.matcher.train()
        self.detector = cv2.SIFT_create(nfeatures=1600, contrastThreshold=0.018)
        self.origin = self.world.mean(0, dtype=np.float64)
        self.track_xyz = np.asarray(self.track_xyz - self.origin, dtype=np.float32)
        self.relative = np.asarray(self.world - self.origin, dtype=np.float32)
        self.verified_views = [
            (i, pose, self._appearance(self.views[i]))
            for i, pose in enumerate(self.meta.get("verifiedViews", []))
            if pose is not None
        ]

    @staticmethod
    def _appearance(gray):
        view = cv2.resize(gray, (160, 90), interpolation=cv2.INTER_AREA)[8:78, 5:155]
        return view, cv2.Laplacian(view, cv2.CV_32F)

    def locate_near_verified_view(self, gray, *, inliers=None, continuity=None):
        """Check the latest frame against geometrically verified reference pixels."""
        if not self.verified_views:
            return None
        view, edge = self._appearance(gray)
        if view.std() < 10 or edge.std() < 4:
            return None
        current = cv2.resize(gray, SIZE, interpolation=cv2.INTER_AREA)
        for i, prior, (reference, ref_edge) in self.verified_views:
            adjoining = continuity is not None and math.dist(prior["eye"], continuity[0]) <= 6.0
            appearance = cv2.matchTemplate(view, reference, cv2.TM_CCOEFF_NORMED)[0, 0]
            edge_match = cv2.matchTemplate(edge, ref_edge, cv2.TM_CCOEFF_NORMED)[0, 0]
            same_angle = appearance >= 0.95 and edge_match >= 0.73
            if not same_angle and (appearance < 0.80 or edge_match < 0.16) and (
                not adjoining or appearance < 0.68 or edge_match < 0.10
            ):
                continue
            start, end = self.track_offsets[i : i + 2]
            pixels = self.track_pixels[start:end]
            opts = (dict(winSize=(25, 25), maxLevel=4) if adjoining else
                    dict(winSize=(21, 21), maxLevel=2) if same_angle else
                    dict(winSize=(25, 25), maxLevel=3))
            moved, ok, _ = cv2.calcOpticalFlowPyrLK(self.views[i], current, pixels, None, **opts)
            if moved is None or ok is None:
                continue
            back, seen, _ = cv2.calcOpticalFlowPyrLK(current, self.views[i], moved, None, **opts)
            if back is None or seen is None:
                continue
            displacement = 72 if adjoining else 12 if same_angle else 48
            good = (
                ok.ravel().astype(bool)
                & seen.ravel().astype(bool)
                & (np.linalg.norm(back - pixels, axis=1) < 0.65)
                & (np.linalg.norm(moved - pixels, axis=1) < displacement)
            )
            minimum = max(100, 0.33 * len(pixels)) if adjoining else max(
                36 if same_angle else 60, 0.60 * len(pixels)
            )
            if good.sum() < minimum:
                continue
            matches = {} if inliers is not None else None
            found = self.solve_with_camera(
                self.k, self.track_xyz[start:end][good], moved[good], None, inliers=matches
            )
            if found is None:
                continue
            same_station = (
                math.dist(found["eye"], prior["eye"]) <= (1.0 if same_angle else 0.60)
                and abs(math.remainder(found["heading"] - prior["heading"], math.tau))
                <= (0.07 if same_angle else 0.15)
            )
            if not same_station:
                if not adjoining:
                    continue
                previous_eye, previous_yaw, elapsed = continuity
                if (
                    found["supports"] < 100
                    or math.dist(found["eye"], prior["eye"]) > 6.0
                    or math.dist(found["eye"], previous_eye) > 0.28 + 3.6 * elapsed
                    or abs(found["eye"][2] - previous_eye[2]) > 0.30 + 0.18 * elapsed
                    or abs(math.remainder(found["heading"] - previous_yaw, math.tau)) > 0.18 + elapsed
                ):
                    continue
            if inliers is not None:
                inliers.update(matches)
            return found
        return None

    def covers(self, path):
        # Sample full segments, including long shortcuts between two mapped endpoints.
        # Use height as well as horizontal distance so stacked roads do not share coverage.
        path = np.asarray(path, float)
        for a, b in zip(path, np.vstack((path[1:], path[-1]))):
            samples = np.linspace(a, b, max(2, math.ceil(np.linalg.norm(b - a) / 2) + 1))
            delta = self.trace[None, :, :] - samples[:, None, :]
            nearby = (np.linalg.norm(delta[:, :, :2], axis=2) <= self.meta["coverageRadius"]) & (
                np.abs(delta[:, :, 2] - 1.45) <= 2.0
            )
            if not nearby.any(axis=1).all():
                return False
        return True

    def describe(self, gray):
        h, w = gray.shape
        if not h or abs(w / h - SIZE[0] / SIZE[1]) > 0.01:
            return None
        return features(gray, self.detector)

    def locate(self, gray):
        observed = self.describe(gray)
        return self.locate_features(gray, *observed) if observed is not None else None

    def locate_features(self, gray, uv, desc, *, inliers=None, camera=None, proposals=None):
        if len(uv) < 24:
            return None
        matches = self.matcher.knnMatch(desc, k=8)
        picked = {}
        for row in matches:
            top = row[0]
            p = self.relative[top.trainIdx]
            rival = next(
                (r for r in row[1:] if np.max(np.abs(p - self.relative[r.trainIdx])) > 0.35), None
            )
            if rival is None or top.distance >= 0.77 * rival.distance:
                continue
            cell = tuple(np.rint(p * 5).astype(int))
            if cell not in picked or picked[cell].distance > top.distance:
                picked[cell] = top
        if len(picked) < 10:
            return None
        obj = np.array([self.relative[m.trainIdx] for m in picked.values()])
        px = np.array([uv[m.queryIdx] for m in picked.values()])
        if len(obj) >= 26:
            result = self.solve(obj, px, inliers=inliers, camera=camera, proposals=proposals)
            if result:
                return result
        votes = np.bincount(
            [self.view_ids[m.trainIdx] for m in picked.values()], minlength=len(self.views)
        )
        votes = np.convolve(np.pad(votes, 1), [1, 2, 1], mode="valid")
        gray = cv2.resize(gray, SIZE, interpolation=cv2.INTER_AREA)
        for view in np.argsort(votes)[-4:][::-1]:
            if votes[view] < 6:
                break
            start, end = self.track_offsets[view : view + 2]
            ref = self.track_pixels[start:end]
            opts = dict(winSize=(21, 21), maxLevel=3)
            nxt, ok, _ = cv2.calcOpticalFlowPyrLK(self.views[view], gray, ref, None, **opts)
            if nxt is None or ok is None:
                continue
            back, again, _ = cv2.calcOpticalFlowPyrLK(gray, self.views[view], nxt, None, **opts)
            if back is None or again is None:
                continue
            keep = (
                ok.ravel().astype(bool)
                & again.ravel().astype(bool)
                & (np.linalg.norm(back - ref, axis=1) < 0.7)
            )
            if keep.sum() < 36:
                continue
            # Optical flow alone can lock onto a repeated facade. Require independent
            # descriptor matches in this live image to reproject into the same pose.
            result = self.solve(
                self.track_xyz[start:end][keep], nxt[keep], (obj, px), inliers=inliers,
                camera=camera, proposals=proposals,
            )
            if result:
                return result
        return None

    def configure_search_lenses(self, stream_camera, hfovs):
        """Set known capture and renderer lenses for passive source-map search."""
        cameras = [self.k]
        lenses = [stream_camera.copy()]
        for hfov in hfovs:
            if not math.isfinite(hfov) or not 0 < hfov < 180:
                raise ValueError("invalid horizontal camera field of view")
            camera = stream_camera.copy()
            camera[0, 0] = camera[1, 1] = SIZE[0] / (2 * math.tan(math.radians(hfov) / 2))
            cameras.append(camera)
        for camera in cameras:
            if not any(np.allclose(camera, current) for current in lenses):
                lenses.append(camera)
        self.search_lenses = lenses

    def solve(self, obj, px, descriptor_check=None, *, inliers=None, camera=None, proposals=None):
        if camera is not None:
            options = {"proposals": proposals} if proposals is not None else {}
            return self.solve_with_camera(camera, obj, px, descriptor_check, inliers=inliers, **options)
        cameras = getattr(self, "search_lenses", None)
        if not cameras:
            return self.solve_with_camera(self.k, obj, px, descriptor_check, inliers=inliers)
        solutions = []
        for camera in cameras:
            matches = {} if inliers is not None else None
            pose = self.solve_with_camera(camera, obj, px, descriptor_check, inliers=matches)
            if pose is None:
                continue
            for other, _ in solutions:
                if (
                    math.dist(other["eye"], pose["eye"]) > 1.0
                    or math.cos(other["heading"] - pose["heading"]) < 0.9925
                ):
                    return None
            solutions.append((pose, matches))
        best = max(solutions, key=lambda solution: solution[0]["supports"], default=None)
        if best is None:
            return None
        pose, matches = best
        if inliers is not None:
            inliers.update(matches)
        return pose

    def solve_with_camera(
        self, camera, obj, px, descriptor_check, *, inliers=None, diagnostics=None,
        tracked_surface=False, proposals=None,
    ):
        def reject(reason):
            if diagnostics is not None:
                diagnostics["rejection"] = reason
            return None

        ok, r, t, idx = cv2.solvePnPRansac(
            obj,
            px,
            camera,
            None,
            iterationsCount=450,
            reprojectionError=2.6,
            confidence=0.999,
            flags=cv2.SOLVEPNP_AP3P,
        )
        count = 0 if idx is None else len(idx)
        if diagnostics is not None:
            diagnostics["geometricInliers"] = count
        if not ok or count < 24 or count < 0.30 * len(obj):
            return reject("insufficient_pnp_inliers")
        obj, px = obj[idx.ravel()], px[idx.ravel()]
        proposal_only = (
            not tracked_surface and self.meta.get("source") == "source-map-grid"
            and not distributed_surface_support(obj, px)
        )
        if proposal_only and (proposals is None or count < 48):
            return reject("insufficient_surface_spread")
        if cv2.contourArea(cv2.convexHull(px)) < 0.05 * math.prod(SIZE):
            return reject("insufficient_image_coverage")
        r, t = cv2.solvePnPRefineLM(obj, px, camera, None, r, t)
        R = cv2.Rodrigues(r)[0]
        # In the map Z is up and the image y-axis is down. An upside-down frame
        # can have excellent descriptor matches but reverses the steering convention.
        if R[1, 2] > -0.65 or abs(R[2, 2]) > 0.65:
            return reject("invalid_camera_orientation")
        eye = -R.T @ t[:, 0]
        if self.meta.get("independentScenery") and not tracked_surface and not proposal_only:
            depth = (obj - eye) @ R[2]
            # Two walls on one nearby kiosk can constrain a precise but wrong pose.
            # Verify street context beyond that object before accepting a cold fix.
            background = px[depth > max(10.0, np.percentile(depth, 15) + 4.0)]
            if len(background) < 6 or len(np.unique((background // 64).astype(int), axis=0)) < 3:
                return reject("insufficient_background")
        reproj = cv2.projectPoints(obj, r, t, camera, None)[0][:, 0]
        if (
            np.median(np.linalg.norm(reproj - px, axis=1)) > 1.7
            or np.mean(obj @ R[2] + t[2, 0] > 0) < 0.98
        ):
            return reject("reprojection")
        if descriptor_check is not None:
            verify_points, verify_px = descriptor_check
            projected = cv2.projectPoints(verify_points, r, t, camera, None)[0][:, 0]
            supported = (np.linalg.norm(projected - verify_px, axis=1) < 3.0) & (
                (verify_points @ R[2] + t[2, 0]) > 0
            )
            if supported.sum() < max(18, 0.20 * len(verify_points)) or cv2.contourArea(
                cv2.convexHull(verify_px[supported])
            ) < 0.015 * math.prod(SIZE):
                return reject("insufficient_descriptor_confirmation")
            ok, vr, vt = cv2.solvePnP(
                verify_points[supported],
                verify_px[supported],
                camera,
                None,
                flags=cv2.SOLVEPNP_SQPNP,
            )
            if not ok:
                return reject("descriptor_pose_failed")
            verified_rotation = cv2.Rodrigues(vr)[0]
            if (
                np.linalg.norm(-verified_rotation.T @ vt[:, 0] - eye) > 0.65
                or verified_rotation[2] @ R[2] < 0.9985
            ):
                return reject("descriptor_pose_disagrees")
        pattern = (px[:, 0] // 64 + px[:, 1] // 48) % 2 == 0
        for mask in (pattern, ~pattern):
            if mask.sum() < 8:
                return reject("insufficient_independent_cells")
            ok, rr, tt = cv2.solvePnP(obj[mask], px[mask], camera, None, flags=cv2.SOLVEPNP_SQPNP)
            if not ok:
                return reject("cell_pose_failed")
            q = cv2.Rodrigues(rr)[0]
            if np.linalg.norm(-q.T @ tt[:, 0] - eye) > 0.72 or q[2] @ R[2] < 0.998:
                return reject("cell_pose_disagrees")
        pose = dict(
            eye=(eye + self.origin).tolist(),
            heading=math.atan2(R[2, 1], R[2, 0]),
            pitch=math.asin(float(np.clip(R[2, 2], -1, 1))),
            focalAt640=float(camera[0, 0]),
            supports=len(obj),
        )
        if proposal_only:
            proposals.append(pose)
            return reject("insufficient_surface_spread")
        if inliers is not None:
            keep = (np.linalg.norm(reproj - px, axis=1) <= 1.8) & (obj @ R[2] + t[2, 0] > 0)
            inliers.update(pixels=px[keep], world=(obj[keep] + self.origin).astype(np.float32), camera=camera)
        return pose


class WalkingReferenceTrack:
    """Track verified source-map points across small, consecutive camera changes."""

    def __init__(self):
        self.anchor = None
        self.frame = None

    def clear(self):
        self.anchor = self.frame = None

    def seed(self, gray, bank, pose, points, clock):
        anchor_age = points.get("anchorAge", 0.0)
        if len(points.get("pixels", ())) < 24 or anchor_age >= 4.0:
            return
        if bank is None:
            # The local mesh tracker returns absolute points in the same map frame.
            bank = Locator.__new__(Locator)
            bank.origin = np.asarray(pose["eye"])
            bank.trace = np.array([pose["eye"]])
            bank.meta = dict(source="source-map-grid", independentScenery=True, coverageRadius=4.0)
        self.anchor = clock - anchor_age, pose, bank, points["camera"]
        self.frame = clock, pose, gray, dict(points)

    def locate(self, gray, clock):
        if self.anchor is None:
            return None
        started, initial, bank, camera = self.anchor
        stamp, previous, old, matches = self.frame
        elapsed = clock - stamp
        if not 0 < elapsed <= 0.9 or clock - started > 4.0:
            self.clear()
            return None
        if gray.shape != old.shape:
            self.clear()
            return None
        pixels = np.ascontiguousarray(matches["pixels"], dtype=np.float32)
        opts = dict(winSize=(25, 25), maxLevel=3)
        cylinder = yaw_projection(float(camera[0, 0]))
        measured_yaw = cylinder.delta(cylinder.strip(old), cylinder.strip(gray))
        rotating = measured_yaw is not None and abs(measured_yaw) >= .035
        if rotating:
            opts["flags"] = cv2.OPTFLOW_USE_INITIAL_FLOW
        prediction = projected_turn(pixels, camera, measured_yaw) if rotating else None
        moved, forward, _ = cv2.calcOpticalFlowPyrLK(old, gray, pixels, prediction, **opts)
        if moved is None or forward is None:
            return None
        prediction = projected_turn(moved, camera, -measured_yaw) if rotating else None
        returned, backward, _ = cv2.calcOpticalFlowPyrLK(gray, old, moved, prediction, **opts)
        if returned is None or backward is None:
            return None
        keep = forward.ravel().astype(bool) & backward.ravel().astype(bool)
        keep &= np.linalg.norm(returned - pixels, axis=1) <= 0.85
        if keep.sum() < max(24, 0.5 * len(pixels)):
            return None
        fit = {}
        world = (matches["world"][keep] - bank.origin).astype(np.float32)
        pose = bank.solve_with_camera(camera, world, moved[keep], None, inliers=fit)
        if pose is None and clock - started <= 2.5 and keep.sum() >= 64:
            # These are still the original absolute 3D points. A weak view can
            # extend a verified track briefly, with no new world-point assignment.
            pose = bank.solve_with_camera(
                camera, world, moved[keep], None, inliers=fit, tracked_surface=True,
            )
            if pose is not None and (
                pose["supports"] < 60
                or math.dist(pose["eye"], previous["eye"]) > 0.14 + 2.2 * elapsed
                or abs(math.remainder(pose["heading"] - previous["heading"], math.tau)) > 0.09 + elapsed
            ):
                return None
        if pose is None or len(fit["pixels"]) < 24:
            return None
        eye = pose["eye"]
        angle = math.remainder(pose["heading"] - previous["heading"], math.tau)
        agrees_with_image = rotating and abs(angle - measured_yaw) <= .055
        if (
            math.dist(eye, previous["eye"]) > 0.25 + 2.8 * elapsed
            or abs(eye[2] - previous["eye"][2]) > 0.35
            or math.dist(eye, initial["eye"]) > 4.0
            or (abs(angle) > 0.18 + elapsed and not agrees_with_image)
            or not bank.covers([[eye[0], eye[1], eye[2] - 1.45]])
        ):
            return None
        self.frame = clock, pose, gray, fit
        return pose


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("route_dir", "geometry_path", "observations_path", "recording", "output"):
        p.add_argument("--" + name.replace("_", "-"), type=Path, required=True)
    p.add_argument("--revision", required=True)
    cv2.setNumThreads(3)
    print(json.dumps(build(**vars(p.parse_args()))))

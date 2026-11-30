"""Cold localization against RGB-D features rendered from the source map."""

import json
import hashlib
import logging
import math
from pathlib import Path
from collections import OrderedDict, deque

import cv2
import numpy as np

from scripts.pilot.world_map_lab.live_destination_atlas import Locator, WalkingReferenceTrack


def rootsift(d):
    return np.sqrt(d / np.maximum(d.sum(axis=1, keepdims=True), 1)).astype("f")


def flann_neighbors(features):
    return cv2.flann_Index(features, dict(algorithm=1, trees=3))


class HipLocalSearch:
    def __init__(self):
        try:
            import torch
        except ImportError as exc:
            raise RuntimeError("The HIP search backend requires PyTorch with ROCm") from exc
        if not torch.version.hip or not torch.cuda.is_available():
            raise RuntimeError("The HIP search backend requires an available ROCm GPU")
        self.torch = torch
        self.active = True
        # Keep full precision for the local feature distance ratios.
        torch.backends.cuda.matmul.allow_tf32 = False
        with torch.inference_mode():
            warm = torch.ones((64, 128), device="cuda")
            (warm @ warm.T).topk(8)
        torch.cuda.synchronize()

    def index(self, features):
        return HipNeighbors(self, features) if self.active else flann_neighbors(features)

    def disable(self, error):
        self.active = False
        logging.getLogger(__name__).warning("Source landmark HIP search switched to FLANN: %s", error)


class HipNeighbors:
    def __init__(self, backend, features):
        self.backend = backend
        self.features = features
        self.reference = None
        self.norms = None
        self.cpu = None

    def knnSearch(self, descriptors, k, params):
        if self.backend.active:
            try:
                return self.search(descriptors, k)
            except RuntimeError as exc:
                self.backend.disable(exc)
        self.reference = self.norms = None
        if self.cpu is None:
            self.cpu = flann_neighbors(self.features)
        return self.cpu.knnSearch(descriptors, k, params=params)

    def search(self, descriptors, k):
        torch = self.backend.torch
        with torch.inference_mode():
            if self.reference is None:
                self.reference = torch.from_numpy(self.features).to("cuda")
                self.norms = self.reference.square().sum(1)
            query = torch.from_numpy(descriptors).to(self.reference.device)
            indices, distances = [], []
            # Bound the temporary score matrix to at most about 24 MiB.
            score_budget = 24 * 1024**2
            row_bytes = len(self.reference) * self.reference.element_size()
            batch_size = min(128, max(1, score_budget // row_bytes))
            for block in query.split(batch_size):
                scores = torch.addmm(self.norms.expand(len(block), -1), block, self.reference.T, alpha=-2)
                values, nearest = scores.topk(k, dim=1, largest=False, sorted=True)
                indices.append(nearest)
                distances.append((values + block.square().sum(1, keepdim=True)).clamp_min_(0))
            return torch.cat(indices).cpu().numpy(), torch.cat(distances).cpu().numpy()


class SourceBlockLocator:
    def __init__(self, folder, revision, focal, *, local_backend="flann"):
        if local_backend not in ("flann", "hip"):
            raise ValueError("unknown local landmark search backend")
        root = Path(folder)
        meta = json.loads((root / "index.json").read_bytes())
        self.signature = hashlib.sha256((root / "index.json").read_bytes()).hexdigest()
        if meta["revision"] != revision or abs(meta["focal"] - focal) > 0.001:
            raise ValueError("source landmark index calibration differs")

        def read(name):
            return np.load(root / (name + ".npy"), mmap_mode="r", allow_pickle=False)

        self.mean, self.axes = read("mean"), read("axes")
        self.coarse = read("coarse")
        self.xyz, self.desc, self.labels = read("xyz"), read("desc"), read("labels")
        self.cameras, self.offsets = read("cameras"), read("offsets")
        from scipy.spatial import cKDTree

        self.camera_tree = cKDTree(self.cameras)
        self.aliases = None
        if "instances" in meta:
            from scripts.pilot.world_map_lab.source_place_aliases import PlaceAliases

            path = root / "instances.npz"
            if hashlib.sha256(path.read_bytes()).hexdigest() != meta["instances"]["sha256"]:
                raise ValueError("placement table checksum mismatch")
            self.aliases = PlaceAliases(path, revision)
        self.neighbours = self.camera_tree.query_ball_point(self.cameras, r=29, return_sorted=True)
        self.coarse_index = cv2.flann_Index()
        if not self.coarse_index.load(self.coarse, str(root / "coarse.idx")):
            raise ValueError("unreadable source landmark index")
        self.det = cv2.SIFT_create(nfeatures=1600, contrastThreshold=0.012)
        self.cache = OrderedDict()
        self.focal = focal
        self.hip = HipLocalSearch() if local_backend == "hip" else None

    @property
    def local_backend(self):
        return "hip" if self.hip is not None and self.hip.active else "flann"

    def neighborhood(self, site):
        if site not in self.cache:
            ids = self.neighbours[site]
            rows = np.concatenate([np.arange(self.offsets[i], self.offsets[i + 1]) for i in ids])
            features = np.ascontiguousarray(self.desc[rows], dtype="f")
            index = self.hip.index(features) if self.hip is not None else flann_neighbors(features)
            bank = Locator.__new__(Locator)
            bank.origin = self.cameras[site].astype("d")
            bank.trace = self.cameras[ids]
            bank.meta = dict(source="source-map-grid", independentScenery=True, coverageRadius=25.0)
            self.cache[site] = (bank, features, index, self.xyz[rows])
            if len(self.cache) > 6:
                self.cache.popitem(last=False)
        self.cache.move_to_end(site)
        return self.cache[site]

    def locate(self, image, points, *, diagnostics=None, preferred=None, history=None, local=False):
        h, w = image.shape
        if w < 640 or w * 9 != h * 16:
            return None
        views = [image]
        if w > 640:
            views.append(cv2.resize(image, (640, 360), interpolation=cv2.INTER_AREA))
        coordinates, descriptors = [], []
        for view in views:
            keys, values = self.det.detectAndCompute(view, None)
            if values is not None:
                coordinates.append((np.float32([k.pt for k in keys]) + .5) * (640 / view.shape[1]) - .5)
                descriptors.append(values)
        if not descriptors or sum(len(v) for v in descriptors) < 24:
            return None
        uv, desc = np.concatenate(coordinates), np.concatenate(descriptors)
        if local and preferred is not None:
            _, neighbours = self.camera_tree.query(self.cameras[preferred], k=min(8, len(self.cameras)))
            order = np.atleast_1d(neighbours)
        else:
            order = self.rank(desc, history)
        if preferred is not None:
            order = np.r_[preferred, order]
        return self.verify(order, desc, uv, points, diagnostics, history)

    def locate_with_exposure(self, image, points, *, diagnostics, preferred=None, history=None, local=False):
        digest = None
        if history is not None:
            previous = history.pop("lastUnresolvedFrame", None)
            if preferred is None and not local:
                # The decoder can deliver the very same pixels with new timestamps.
                # Counting them again changes the district votes without a new view.
                digest = (image.shape, hashlib.blake2b(np.ascontiguousarray(image), digest_size=16).digest())
                if previous is not None and digest == previous[0]:
                    history["lastUnresolvedFrame"] = previous
                    diagnostics.update(previous[1], repeatedImage=True)
                    return None
        pose = self.locate(image, points, diagnostics=diagnostics, preferred=preferred, history=history, local=local)
        if pose is not None and (local or pose["supports"] >= 36):
            return pose
        if local and np.median(image[::8, ::8]) >= 95:
            return pose
        enhanced = cv2.createCLAHE(2.5, (8, 8)).apply(image)
        alternate_points, alternate = {}, {}
        fit = self.locate(enhanced, alternate_points, diagnostics=alternate, preferred=preferred, local=local)
        if pose is not None and fit is not None and math.dist(pose["eye"], fit["eye"]) > 2:
            # Hand competing locations to the batch verifier instead of
            # extending a potentially wrong pose with optical flow.
            diagnostics["viewHypotheses"] = [fit, pose]
            points.clear()
            return None
        if fit is not None and (pose is None or fit["supports"] > pose["supports"]):
            points.update(alternate_points)
            diagnostics.update(alternate, exposureNormalized=True)
            return fit
        if pose is None and alternate.get("copyHypotheses") and not diagnostics.get("copyHypotheses"):
            diagnostics.update(alternate, exposureNormalized=True)
        if digest is not None and pose is None and not diagnostics.get("copyHypotheses"):
            history["lastUnresolvedFrame"] = (digest, diagnostics.copy())
        return pose

    def rank(self, desc, history):
        reduced = np.ascontiguousarray((rootsift(desc) - self.mean) @ self.axes.T)
        ids, dist = self.coarse_index.knnSearch(reduced, 6, params=dict(checks=56))
        sites = self.labels[ids]
        weights = 1 / np.maximum(0.01, dist) ** 2
        # One repeated corner or road stripe can have neighbours in many districts.
        # Limit its total vote. Accumulate support across new views of the same scene.
        weights /= np.maximum(weights.sum(axis=1, keepdims=True), 1e-12)
        votes = np.bincount(sites.ravel(), weights=weights.ravel(), minlength=len(self.cameras))
        spatial = np.array([np.mean(votes[ids]) for ids in self.neighbours])
        votes = votes + spatial
        if history is not None:
            votes /= max(1.0, votes.max())
            if "votes" in history:
                votes += 0.7 * history["votes"]
            history["votes"] = votes.copy()
        # Nearby viewpoints see many of the same physical landmarks.
        return np.argsort(-votes)

    def verify(self, order, desc, uv, points, diagnostics, history):
        selected = []
        camera = np.array([[self.focal, 0, 319.5], [0, self.focal, 179.5], [0, 0, 1.0]])
        fixes = []
        quality = []
        for site in order:
            if any(np.linalg.norm(self.cameras[site] - self.cameras[j]) < 23 for j in selected):
                continue
            selected.append(site)
            bank, features, index, world = self.neighborhood(int(site))
            nearest, ds = index.knnSearch(desc, 8, params=dict(checks=64))
            xyz = world[nearest[:, 0]]
            separated = np.linalg.norm(world[nearest] - xyz[:, None], axis=2) > 0.85
            rivals = np.where(separated, ds, np.inf).min(1)
            ratios = ds[:, 0] / np.maximum(1, rivals)
            good = np.flatnonzero((ratios < 0.84**2) & np.isfinite(rivals))
            good = good[np.argsort(ratios[good], kind="stable")]
            quality.append([int(site), len(good), 0, None])
            if len(good) >= 12:
                _, unique = np.unique(np.rint(xyz[good] * 4).astype(int), axis=0, return_index=True)
                good = good[np.sort(unique)]
                obj = np.float32(xyz[good] - bank.origin)
                px = uv[good]
                if len(obj) >= 12:
                    ok, rot, t, ix = cv2.solvePnPRansac(
                        obj,
                        px,
                        camera,
                        None,
                        iterationsCount=800,
                        reprojectionError=2.5,
                        flags=cv2.USAC_PROSAC,
                    )
                    quality[-1][2] = 0 if ix is None else len(ix)
                    if ok and ix is not None and len(ix) >= 8:
                        rot_matrix = cv2.Rodrigues(rot)[0]
                        offset = -(rot_matrix.T @ t).ravel()
                        if (
                            history is not None and "votes" in history
                            and len(ix) >= 12
                            and rot_matrix[1, 2] < -0.65
                            and abs(offset[2]) < 3
                            and np.linalg.norm(offset[:2]) < 40
                        ):
                            # A proposal can prioritize locations but cannot seed tracking.
                            _, nearest_site = self.camera_tree.query(bank.origin + offset)
                            history["votes"][nearest_site] += min(0.50, len(ix) / 100)
                            # A single facade may be duplicated. Expose a render seed only
                            # to a caller that will verify other views against the 3D map.
                            if "renderSeeds" in history:
                                direction = rot_matrix[2]
                                history["renderSeeds"].append(dict(
                                    eye=(bank.origin + offset).tolist(),
                                    heading=math.atan2(direction[1], direction[0]),
                                    pitch=math.asin(float(np.clip(direction[2], -1, 1))),
                                    supports=len(ix),
                                ))
                        ix = ix.ravel()
                        match = {}
                        rejection = {}
                        pose = (
                            bank.solve_with_camera(
                                camera, obj[ix], px[ix], None, inliers=match, diagnostics=rejection
                            )
                            if len(ix) >= 24
                            else None
                        )
                        if pose is None:
                            pose = self.guided(
                                bank,
                                world,
                                nearest,
                                ds,
                                uv,
                                good[ix],
                                rot,
                                t,
                                camera,
                                match,
                                rejection,
                            )
                        quality[-1][3] = rejection.get("rejection")
                        if pose and bank.covers([[*pose["eye"][:2], pose["eye"][2] - 1.45]]):
                            bank.site = int(site)
                            fixes.append((pose, bank, match))
            if len(selected) >= (4 if fixes else 6):
                break
        if diagnostics is not None:
            diagnostics.update(
                sites=[self.cameras[i].tolist() for i in selected],
                supports=[v[0]["supports"] for v in fixes],
                quality=quality,
            )
        if not fixes:
            return None
        pose, bank, match = max(fixes, key=lambda v: v[0]["supports"])
        if any(
            math.dist(pose["eye"], p["eye"]) > 2
            or abs(math.remainder(pose["heading"] - p["heading"], math.tau)) > 0.12
            for p, _, _ in fixes
        ):
            return None
        if self.aliases is not None:
            copies = [] if diagnostics is not None else None
            other_eye = self.aliases.competitor(pose, match, hypotheses=copies)
            if other_eye is not None:
                if history is not None and "votes" in history:
                    distance, other_site = self.camera_tree.query(other_eye)
                    if distance < 35:
                        history["votes"][other_site] += .5
                if diagnostics is not None:
                    diagnostics["ambiguousCopy"] = other_eye.tolist()
                    diagnostics["competingSite"] = pose["eye"]
                    diagnostics["copyHypotheses"] = copies
                return None
        points.update(match, bank=bank)
        return pose

    @staticmethod
    def guided(bank, world, nearest, distances, uv, seeds, rot, t, camera, match, diagnostics):
        # Verify a sparse proposal against descriptor neighbours from other image cells.
        # Repeated observations of one physical corner count only once.
        rotation = cv2.Rodrigues(rot)[0]
        eye = bank.origin - (rotation.T @ t).ravel()
        if rotation[1, 2] > -0.65 or np.linalg.norm(eye[:2] - bank.origin[:2]) > 45:
            return None
        xyz = world[nearest] - bank.origin
        cam = xyz @ rotation.T + t.ravel()
        depth = cam[:, :, 2]
        predicted = (
            cam[:, :, :2] * camera[0, 0] / np.maximum(depth, 0.001)[:, :, None] + camera[:2, 2]
        )
        err = np.linalg.norm(predicted - uv[:, None], axis=2)
        valid = (
            (err < 2.8)
            & (depth > 1)
            & (distances < 0.86 * 250000)
            & (distances <= 1.22 * distances[:, :1] + 1)
        )
        ix = np.flatnonzero(valid.any(1))
        if len(ix) < 30:
            return None
        pick = np.where(valid, distances, np.inf).argmin(1)
        points = xyz[ix, pick[ix]]
        order = np.argsort(distances[ix, pick[ix]])
        _, keep = np.unique(np.rint(points[order] * 4).astype(int), axis=0, return_index=True)
        use = order[np.sort(keep)]
        independent = ~np.isin(ix[use], seeds)
        if independent.sum() < 14:
            return None
        # Fit independent, interleaved groups and retain the standard geometry checks.
        return bank.solve_with_camera(
            camera,
            np.float32(points[use]),
            uv[ix[use]],
            None,
            inliers=match,
            diagnostics=diagnostics,
        )


def reference_from_points(gray, bank, pose, points):
    ref = Locator.__new__(Locator)
    ref.origin, ref.meta, ref.trace = bank.origin, bank.meta, bank.trace
    ref.k, ref.views = points["camera"], [gray]
    ref.track_pixels = points["pixels"]
    ref.track_xyz = (points["world"] - bank.origin).astype(np.float32)
    ref.track_offsets = [0, len(ref.track_pixels)]
    ref.verified_views = [(0, pose, ref._appearance(gray))]
    return ref


class WalkRecoverySearch:
    """Find reference points off-thread and require a new solve on the current image."""

    def __init__(self, executor):
        self.executor = executor
        self.pending = None
        self.reference = None
        self.last_media = None
        self.next_lookup = 0.

    def reset(self):
        if self.pending:
            self.pending[0].cancel()
        self.pending = self.reference = self.last_media = None
        self.next_lookup = 0.

    def observe(self, gray, media, now, lookup, points):
        if self.last_media is not None and not 0 < media - self.last_media <= 1.2:
            self.reset()
        self.last_media = media
        if self.pending and self.pending[0].done():
            future, started, seed = self.pending
            self.pending = None
            result = future.result()
            if result and now - started <= 6:
                pose, bank, matches, label = result
                if len(matches.get("pixels", ())) >= 36:
                    ref = reference_from_points(seed, bank, pose, matches)
                    self.reference = ref, bank, label, started
        if self.pending is None and now >= self.next_lookup:
            self.pending = self.executor.submit(lookup), now, gray
            self.next_lookup = now + .45
        if self.reference:
            ref, bank, label, started = self.reference
            if now - started > 6:
                self.reference = None
            else:
                candidate = ref.locate_near_verified_view(gray, inliers=points)
                if candidate:
                    points["bank"] = bank
                    return candidate, label
        return None, None


class FrameSearch:
    """Run coarse matching outside frame handling. Recheck all intervening camera images."""

    REFERENCE_TTL = 30.0

    def __init__(self, index, executor, prior_site=None):
        self.index = index
        self.executor = executor
        self.frames = deque(maxlen=16)
        self.job = None
        self.preferred = None
        self.prior_site = prior_site
        self.last_verified = float("-inf")
        self.evidence = {}
        self.last_clock = None
        self.references = deque(maxlen=8)
        self.archive_views = deque(maxlen=8)
        self.last_check = None

    def remember_view(self, seed, bank, pose, points, stamp):
        if len(points.get("pixels", ())) < 36:
            return
        # Save geometric observations of a past image, never its pose as a
        # steering decision. A later image must solve against those points again.
        ref = reference_from_points(seed, bank, pose, points)
        self.references.append((stamp, bank, ref))
        if not any(math.dist(pose["eye"], old["eye"]) < 0.9 and
                   abs(math.remainder(pose["heading"] - old["heading"], math.tau)) < .30
                   for _, old, _ in self.archive_views):
            self.archive_views.append((seed, pose, {"pixels": points["pixels"], "world": points["world"]}))

    def match_view(self, gray, now, track):
        while self.references and now - self.references[0][0] > self.REFERENCE_TTL:
            self.references.popleft()
        for _, bank, ref in reversed(self.references):
            points = {}
            pose = ref.locate_near_verified_view(gray, inliers=points)
            if pose is None or (self.index.aliases is not None and self.index.aliases.competitor(pose, points) is not None):
                continue
            track.seed(gray, bank, pose, points, now)
            return pose
        return None

    def observe(self, raw_gray, detail, clock, now, track, *, on_hypotheses=None):
        if self.last_clock is not None and not 0 < clock - self.last_clock <= 1.2:
            self.reset(keep_references=clock > self.last_clock)
        self.last_clock = clock
        self.frames.append((clock, now, raw_gray))
        if self.job and self.job[0].done():
            future, first, stamp, seed, points, diagnostics, publish = self.job
            self.job = None
            pose = future.result()
            self.last_check = dict(diagnostics, found=pose is not None, media=first,
                                   ms=round((now-stamp)*1000))
            hypotheses = [pose] if pose is not None else (
                diagnostics.get("viewHypotheses") or diagnostics.get("copyHypotheses")
            )
            if hypotheses and publish is not None and now - stamp <= 3.5:
                publish(hypotheses)
            if pose is not None and now - stamp <= self.REFERENCE_TTL:
                bank = points.pop("bank")
                self.preferred = bank.site
                self.last_verified = stamp
                self.remember_view(seed, bank, pose, points, stamp)
            if pose is not None and now - stamp <= 3.5:
                replay = WalkingReferenceTrack()
                replay.seed(seed, bank, pose, points, stamp)
                for media, wall, gray in self.frames:
                    if media <= first:
                        continue
                    pose = replay.locate(gray, wall)
                    if pose is None:
                        break
                if pose is not None and replay.frame and replay.frame[0] == now:
                    track.anchor, track.frame = replay.anchor, replay.frame
                    return pose
        if self.job is None:
            points, diagnostics = {}, {}
            site = self.preferred if self.preferred is not None else self.prior_site
            future = self.executor.submit(
                self.index.locate_with_exposure, detail(), points, preferred=site, history=self.evidence, diagnostics=diagnostics,
                local=self.preferred is not None and now - self.last_verified < 5,
            )
            self.prior_site = None
            self.job = future, clock, now, raw_gray, points, diagnostics, on_hypotheses
        if self.references and (track.frame is None or track.frame[0] != now):
            return self.match_view(raw_gray, now, track)
        return None

    def reset(self, *, keep_references=False):
        self.frames.clear()
        if not keep_references:
            self.references.clear()
        if self.job:
            self.job[0].cancel()
        self.job = None
        self.preferred = None
        self.last_verified = float("-inf")
        self.evidence = {}
        self.last_clock = None
        self.last_check = None

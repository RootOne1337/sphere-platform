"""Current-image correspondence proposals for the isolated vehicle replay."""

from itertools import product

import cv2 as cv
import numpy as np

from motor_worker.route_localization import inlier_spatial_support
from motor_worker.route_reference_lk import SIZE
from scripts.pilot.route_mask_raster import reconstruction_mask
from scripts.pilot.route_masks import VEHICLE_MIRROR, WATERMARK, _precise_hud


class GradientRanks:
    size = (160, 90)
    cells = (16, 9)
    shifts = tuple(product((-2, -1, 0, 1, 2), (-1, 0, 1)))
    bins = 9

    def __init__(self, grays, query_mask):
        eroded = cv.erode(query_mask, np.ones((31, 31), np.uint8),
                          borderType=cv.BORDER_CONSTANT, borderValue=0)
        self.safe = cv.resize(eroded, self.size, interpolation=cv.INTER_AREA) == 255
        self.cell_safe = cv.resize(self.safe.astype(np.uint8) * 255, self.cells, interpolation=cv.INTER_AREA) > 150
        features = [self.features(gray) for gray in grays]
        self.reference = np.asarray([descriptor.ravel() for descriptor, _ in features], np.float32)
        self.energy = np.asarray([energy.ravel() for _, energy in features], np.float32)

    def features(self, gray):
        small = cv.resize(gray, self.size, interpolation=cv.INTER_AREA).astype(np.float32)
        dx = cv.Sobel(small, cv.CV_32F, 1, 0, ksize=1)
        dy = cv.Sobel(small, cv.CV_32F, 0, 1, ksize=1)
        magnitude, angle = cv.cartToPolar(dx, dy, angleInDegrees=True)
        angle = np.remainder(angle, 180.) * (self.bins / 180.)
        magnitude = np.sqrt(magnitude) * self.safe
        histogram = np.stack([cv.resize(
            magnitude * np.maximum(0, 1 - np.minimum(abs(angle - b), self.bins - abs(angle - b))),
            self.cells, interpolation=cv.INTER_AREA) for b in range(self.bins)], axis=-1)
        energy = np.linalg.norm(histogram, axis=-1)
        weight = np.minimum(1., energy / 2) * self.cell_safe
        normalized = histogram / np.maximum(energy[..., None], 1e-3)
        return normalized * weight[..., None], weight * weight

    @staticmethod
    def shifted(tensor, dx, dy):
        shifted = np.roll(tensor, (dy, dx), axis=(0, 1))
        if dy > 0:
            shifted[:dy] = 0
        if dy < 0:
            shifted[dy:] = 0
        if dx > 0:
            shifted[:, :dx] = 0
        if dx < 0:
            shifted[:, dx:] = 0
        return shifted

    def rank(self, gray):
        descriptor, energy = self.features(gray)
        queries = np.stack([self.shifted(descriptor, *move).ravel() for move in self.shifts])
        weights = np.stack([self.shifted(energy, *move).ravel() for move in self.shifts])
        visible = np.stack([self.shifted(self.cell_safe, *move).ravel() for move in self.shifts])
        reference_energy = self.energy @ visible.T.astype(np.float32)
        query_energy = weights @ self.cell_safe.ravel().astype(np.float32)
        scores = self.reference @ queries.T / np.maximum(np.sqrt(reference_energy * query_energy), 1e-6)
        scores -= .008 * np.asarray([abs(dx) + abs(dy) for dx, dy in self.shifts], np.float32)
        return np.argsort(-scores.max(axis=1), kind='stable')


def allowed(points, mask):
    inside = np.isfinite(points).all(1) & (points >= 0).all(1) & (points < SIZE).all(1)
    pixels = np.minimum(np.rint(points[inside]).astype(np.int32), np.asarray(SIZE) - 1)
    inside[inside] = mask[pixels[:, 1], pixels[:, 0]] == 255
    return inside


def epipolar_warp(reference, query):
    """Fit a seed only after distributed epipolar support on measured pixels."""
    if len(reference) < 14:
        return None
    cv.setRNGSeed(17)
    fundamental, inliers = cv.findFundamentalMat(reference, query, cv.USAC_MAGSAC, 2., .998, 800)
    if fundamental is None or inliers is None:
        return None
    keep = inliers.ravel() > 0
    if keep.sum() < 14 or not inlier_spatial_support(query[keep]):
        return None
    cv.setRNGSeed(17)
    warp, inliers = cv.findHomography(reference[keep], query[keep], cv.USAC_MAGSAC, 3.5,
                                     maxIters=800, confidence=.998)
    if (warp is None or inliers is None or inliers.sum() < 12
            or not inlier_spatial_support(query[keep][inliers.ravel() > 0])):
        return None
    return int(inliers.sum()), int(keep.sum()), warp


def track_warp(reference, query, xy, warp, mask):
    guess = cv.perspectiveTransform(xy.reshape(-1, 1, 2), warp).reshape(-1, 2)
    use = np.flatnonzero(allowed(guess, mask))
    if len(use) < 12:
        return use[:0], xy[:0]
    old, initial = xy[use], guess[use]
    options = dict(winSize=(21, 21), maxLevel=2, flags=cv.OPTFLOW_USE_INITIAL_FLOW,
                   criteria=(cv.TERM_CRITERIA_COUNT | cv.TERM_CRITERIA_EPS, 24, .01))
    pixels, forward, error = cv.calcOpticalFlowPyrLK(reference, query, old, initial, **options)
    if pixels is None or forward is None or error is None:
        return use[:0], xy[:0]
    back, backward, _ = cv.calcOpticalFlowPyrLK(query, reference, pixels, old.copy(), **options)
    if back is None or backward is None:
        return use[:0], xy[:0]
    keep = ((forward.ravel() > 0) & (backward.ravel() > 0) & (error.ravel() <= 25)
            & (np.linalg.norm(back - old, axis=1) <= 1.25) & allowed(pixels, mask))
    return use[keep], pixels[keep]


class EpipolarProposals:
    """Keep hypotheses from different views separate for the stock pose verifier."""

    feature_size = (640, 360)

    def __init__(self, bank, *, exact_local=False):
        self.exact_local = exact_local
        hud = reconstruction_mask(tuple(dict.fromkeys((*_precise_hud(), VEHICLE_MIRROR, WATERMARK))), SIZE)
        kernel = np.ones((17, 17), np.uint8)
        self.query_mask, reference_mask = [cv.erode(mask, kernel, borderType=cv.BORDER_CONSTANT, borderValue=0)
                                           for mask in (hud, bank['mask'])]
        self.detect = cv.SIFT_create(nfeatures=600, contrastThreshold=.018)
        self.normalize = cv.createCLAHE(clipLimit=2., tileGridSize=(8, 8)).apply
        self.index = cv.FlannBasedMatcher(dict(algorithm=1, trees=4), dict(checks=24))
        self.views = []
        cv.setRNGSeed(17)
        for index, image in enumerate(bank['grays']):
            image = self.normalize(image)
            points, desc = self.features(image, reference_mask)
            if len(desc) < 2:
                raise ValueError('epipolar_replay_empty_reference')
            self.index.add([desc])
            start, end = map(int, bank['offsets'][index:index + 2])
            native = bank['pixels'][start:end].astype(np.float32)
            keep = allowed(native, reference_mask)
            self.views.append((image, points, desc, np.arange(start, end, dtype=np.int64)[keep], native[keep]))
        self.index.train()
        self.gradient = GradientRanks(bank['grays'], hud)

    def features(self, image, mask):
        small = cv.resize(image, self.feature_size, interpolation=cv.INTER_AREA)
        allowed_mask = cv.resize(mask, self.feature_size, interpolation=cv.INTER_NEAREST)
        keypoints, desc = self.detect.detectAndCompute(small, allowed_mask)
        if desc is None:
            return np.empty((0, 2), np.float32), np.empty((0, 128), np.float32)
        pixels = np.asarray([point.pt for point in keypoints], np.float32)
        return (pixels + .5) * (SIZE[0] / self.feature_size[0]) - .5, np.sqrt(
            desc / np.maximum(desc.sum(axis=1, keepdims=True), 1e-8))

    def measure(self, gray):
        query = self.normalize(gray)
        points, desc = self.features(query, self.query_mask)
        if len(desc) < 2:
            return
        votes = np.zeros(len(self.views))
        for group in self.index.knnMatch(desc, k=12):
            if not group:
                continue
            cutoff = min(.59, group[0].distance + .08)
            seen = set()
            for hit in group:
                if hit.distance <= cutoff and hit.imgIdx not in seen:
                    seen.add(hit.imgIdx)
                    votes[hit.imgIdx] += max(0., .62 - hit.distance)
        ranked = np.argsort(-votes, kind='stable')
        refs = dict.fromkeys([*ranked[:5], *self.gradient.rank(gray)[:3]])
        index = None
        if not self.exact_local:
            cv.setRNGSeed(17)
            index = cv.FlannBasedMatcher(dict(algorithm=1, trees=4), dict(checks=48))
            index.add([desc])
            index.train()
        exact = cv.BFMatcher(cv.NORM_L2)
        proposals = []
        for ref in refs:
            _, reference_points, reference_desc, _, _ = self.views[ref]
            if index is None:
                outward = exact.knnMatch(reference_desc, desc, k=2)
            else:
                outward = index.knnMatch(reference_desc, k=2)
            inward = exact.match(desc, reference_desc)
            pairs = [(a.queryIdx, a.trainIdx) for pair in outward if len(pair) == 2 for a, b in [pair]
                     if a.distance < .80 * b.distance and inward[a.trainIdx].trainIdx == a.queryIdx]
            if len(pairs) < 14:
                continue
            left, right = np.asarray(pairs).T
            result = epipolar_warp(reference_points[left], points[right])
            if result is not None:
                support, epipolar, warp = result
                proposals.append((-support, -epipolar, int(ref), warp))
        for _, _, ref, warp in sorted(proposals, key=lambda row: row[:3])[:3]:
            image, _, _, rows, native = self.views[ref]
            keep, pixels = track_warp(image, query, native, warp, self.query_mask)
            yield rows[keep], pixels

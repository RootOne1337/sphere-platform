"""Compare nominal and estimated query focus on archived, source-bound browser frames."""

import argparse
import hashlib
import re
from copy import copy
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import cv2 as cv
import numpy as np

from motor_worker.policy import PolicyFrame
from motor_worker.route_localization import (
    RouteLocalizer,
    SparseRoute,
    extract_gray_features,
    prepare_feature_gray,
)
from motor_worker.route_tracking import AnchoredRouteLocalizer
from scripts.pilot.atomic_json import write_json
from scripts.pilot.browser_route_lab.audit_drive_poses import (
    fit_viewer_alignment,
    map_source,
    read_bound,
)
from scripts.pilot.browser_route_lab.capture_world import read_share
from scripts.pilot.browser_route_lab.focal_recovery import (
    MIN_FIT,
    MIN_HELD,
    fit_partition,
    fit_query_focal,
    prefer_adaptive,
    query_calibration,
    score_fixed_query,
)
from scripts.pilot.browser_route_lab.follow_world import file_sha


class FocalReplayLocalizer(AnchoredRouteLocalizer):
    """Reuse exact production matching and tracking with independent replay calibration."""

    batches = None

    def _verify_correspondences(self, world, pixels):
        if self.batches is not None:
            self.batches.append((world, pixels))
            return None
        return super()._verify_correspondences(world, pixels)

    def proposals(self, gray):
        self.last_diagnostic = {}
        self.batches = []
        try:
            RouteLocalizer._solve(self, *extract_gray_features(gray, self.mask))
            batches = sorted(self.batches, key=lambda pair: -len(pair[0]))[:3]
        finally:
            self.batches = None
        nominal, adaptive = [], []
        for world, pixels in batches:
            fit = fit_partition(pixels)
            if fit.sum() < MIN_FIT or (~fit).sum() < MIN_HELD:
                continue
            baseline = self._verify_correspondences(world[fit], pixels[fit])
            if baseline is not None:
                evidence = score_fixed_query(world, pixels, fit, *baseline[:2], self.K)
                if evidence is not None:
                    nominal.append((evidence, world, pixels))
            evidence = fit_query_focal(world, pixels, self.K)
            if evidence is not None:
                adaptive.append((evidence, world, pixels))
        return self._select(nominal), self._select(adaptive)

    def _select(self, candidates):
        ranked = sorted((item for item in candidates if self._nearest(item[0].center) is not None),
                        key=lambda item: (-item[0].held_inliers, item[0].held_error_px, -item[0].inliers.sum()))
        if not ranked:
            return None
        best = ranked[0][0]
        if any(self._competing_pose((best.center, best.rotation, best.held_inliers),
                                   (other.center, other.rotation, other.held_inliers))
               for other, _, _ in ranked[1:]):
            return None
        return ranked[0]

    def recheck(self, previous, current, seed, factor):
        evidence, world, pixels = seed
        keep = np.flatnonzero(evidence.inliers)
        keep = keep[np.linspace(0, len(keep)-1, min(512, len(keep)), dtype=int)]
        probe = copy(self)
        probe.xyz = world[keep]
        probe.K = query_calibration(self.K, factor)
        probe.last_diagnostic = {}
        probe._gray = current
        probe._anchors = (previous, pixels[keep].astype(np.float32).reshape(-1, 1, 2), np.arange(len(keep)))
        return probe._flow()


def read_frame(run, row, epoch):
    sequence = row['sequence']
    name = f'frames/{sequence:06}.jpg'
    if row['frame'] != name:
        raise ValueError('Archived frame path does not match the receipt sequence')
    data = (run / name).read_bytes()
    image = cv.imdecode(np.frombuffer(data, np.uint8), cv.IMREAD_COLOR)
    if image is None or image.shape != (540, 960, 3):
        raise ValueError('Unexpected archived frame geometry')
    rgb = cv.cvtColor(image, cv.COLOR_BGR2RGB).tobytes()
    if hashlib.sha256(rgb).hexdigest() != row['pose']['source_rgb_sha256']:
        raise ValueError('Decoded image differs from the live localization input')
    return prepare_feature_gray(PolicyFrame(epoch, sequence, 1., 960, 540, rgb))


def replay(run, window, sequences):
    progress = run / 'progress.json'
    receipt_sha = file_sha(progress)
    receipt = read_bound(progress, receipt_sha)
    if (receipt['schema'] != 'sphere-browser-faggio-closed-loop-v1' or receipt['completeEvidence'] is not True
            or not 0 <= window < len(receipt['windowMaps'])):
        raise ValueError('Expected a final browser receipt and a known map window')
    capture_path = Path(receipt['reference']) / 'capture.json'
    capture_sha = file_sha(capture_path)
    capture = read_bound(capture_path, capture_sha)
    item = receipt['windowMaps'][window]
    binding, route_sha, source_frames = map_source(item, capture, capture_sha, None)
    route_name = next(name for name in item['sourceHashes'] if re.fullmatch(r'navigation/[0-9a-f]{32}/route.json', name))
    route = SparseRoute.load(Path(item['job']) / route_name, sha256=route_sha)
    epoch = str(uuid4())
    solver = FocalReplayLocalizer(route, capture_epoch=epoch, episode_id=epoch, goal_revision=epoch, candidate_limit=8)
    solver.DESCRIPTOR_MATCH_RATIO = receipt['descriptorMatchRatio']
    frames = receipt['observations']
    indices = [i for i, row in enumerate(frames) if row['window'] == window and row['frame']
               and (not sequences or row['sequence'] in sequences)]
    if sequences and {frames[i]['sequence'] for i in indices} != sequences:
        raise ValueError('A requested frame was not archived in the selected window')
    if not indices:
        raise ValueError('No archived frames in the selected window')
    if len(indices) > 64:
        indices = [indices[i] for i in np.linspace(0, len(indices) - 1, 64, dtype=int)]

    # Only the post-solve report uses the viewer's positions.
    alignment = fit_viewer_alignment(binding['camera_trace'], [read_share(frame['shareUrl'])['at'] for frame in source_frames])
    linear, offset, alignment_metrics = alignment

    def error(center, row):
        return None if row['at'] is None else float(np.linalg.norm((linear @ center + offset)[:2] - row['at']))

    def summarize(proposal, row):
        if proposal is None:
            return None
        evidence = proposal[0]
        return dict(factor=evidence.factor, fitInliers=evidence.fit_inliers, heldInliers=evidence.held_inliers,
                    heldErrorPx=evidence.held_error_px, inliers=int(evidence.inliers.sum()),
                    focalSensitivityPx=evidence.focal_sensitivity_px, xyErrorMapUnits=error(evidence.center, row))

    observations = []
    for i in indices:
        row = frames[i]
        gray = read_frame(run, row, epoch)
        started = perf_counter()
        nominal, adaptive = solver.proposals(gray)
        solve_ms = (perf_counter() - started) * 1000
        adjusted = adaptive is not None and prefer_adaptive(adaptive[0], nominal[0] if nominal else None)
        observation = dict(sequence=row['sequence'], solveMs=solve_ms, nominal=summarize(nominal, row),
                           adaptive=summarize(adaptive, row), useAdaptiveProposal=adjusted, nextFrame=None)
        if adjusted and i + 1 < len(frames):
            successor = frames[i + 1]
            earlier_pose, later_pose = row['pose'], successor['pose']
            if (successor['frame'] and successor['window'] == window
                    and later_pose['capture_epoch'] == earlier_pose['capture_epoch']
                    and 0 < successor['sourceBrowserMs'] - row['sourceBrowserMs'] <= 250
                    and later_pose['source_rgb_sha256'] != earlier_pose['source_rgb_sha256']):
                image = read_frame(run, successor, epoch)
                check = dict(sequence=successor['sequence'])
                for label, factor in (('nominal', 1.), ('adaptive', adaptive[0].factor)):
                    started = perf_counter()
                    pose = solver.recheck(gray, image, adaptive, factor)
                    elapsed = (perf_counter() - started) * 1000
                    check[label] = dict(computeMs=elapsed, inliers=0 if pose is None else int(pose[2]),
                                        xyErrorMapUnits=None if pose is None else error(pose[0], successor))
                observation['nextFrame'] = check
        observations.append(observation)
    warm = [row['solveMs'] for row in observations[1:]]
    next_frames = [row['nextFrame'] for row in observations if row['nextFrame'] is not None]
    continuation = [row['adaptive']['computeMs'] for row in next_frames]
    return dict(schema='sphere-browser-query-focal-replay-v1', reportOnly=True, receiptSha256=receipt_sha,
                routeSha256=route_sha, captureSha256=capture_sha, window=window,
                timing=dict(firstSearchMs=observations[0]['solveMs'],
                            warmSearchP95Ms=float(np.percentile(warm, 95)) if warm else None,
                            adaptiveContinuationP95Ms=float(np.percentile(continuation, 95)) if continuation else None),
                alignment=alignment_metrics, observations=observations)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', type=Path, required=True)
    parser.add_argument('--window', type=int, required=True)
    parser.add_argument('--sequence', type=int, action='append', default=[])
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if len(args.sequence) > 64 or args.output.exists():
        parser.error('Supply at most 64 sequences and a new output file')
    cv.setNumThreads(2)
    write_json(args.output, replay(args.run, args.window, set(args.sequence)))


if __name__ == '__main__':
    main()

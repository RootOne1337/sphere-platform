"""Measured full-frame pose recovery for a separately audited map overlap."""

import json
import math
import time
from dataclasses import replace

import numpy as np

from motor_worker.route_confirmation import _BoundedConfirmationMixin
from motor_worker.route_localization import SparseRoute, trace_step_scale
from motor_worker.route_reference_lk import ReferenceLKLocalizer
from scripts.pilot.browser_route_lab.focal_recovery import fit_partition, score_fixed_query
from scripts.pilot.check_route_coarse_retrieval import evaluate_reference
from scripts.pilot.route_epipolar_proposals import GradientRanks


def load_alignment(path, digest, primary_hashes, primary_capture, alternate_job, alternate_capture):
    from scripts.pilot.browser_route_lab.follow_world import file_sha

    if path.stat().st_size > 2_000_000 or file_sha(path) != digest:
        raise ValueError('Unverified reserve alignment file')
    report = json.loads(path.read_bytes())
    alternate = report['alternateMapSha256']
    alternate_maps = list((alternate_job / 'navigation').glob('*/route.json'))
    if len(alternate_maps) != 1:
        raise ValueError('Reserve requires one bound alternate sparse map')
    manifest_path = alternate_job / 'input/manifest.json'
    manifest = json.loads(manifest_path.read_bytes())
    receipt = json.loads((alternate_capture / 'capture.json').read_bytes())
    primary_map, = (value for key, value in primary_hashes.items() if key.endswith('/route.json'))
    if (report['schema'] != 'sphere-lab-cross-capture-calibrated-sim3-audit-v1'
            or report['accepted'] is not True or report['teacherTelemetryUsed'] is not False
            or report['oldFailureJpegsUsed'] is not False or report['primaryMapSha256'] != primary_map
            or report['primaryGeometrySha256'] != primary_hashes['geometry.json']
            or report['primaryCaptureSha256'] != primary_capture
            or report['alternateGeometrySha256'] != file_sha(alternate_job / 'geometry.json')
            or report['alternateCaptureSha256'] != manifest['diagnosticSource']['captureReceiptSha256']
            or report['alternateCaptureSha256'] != file_sha(alternate_capture / 'capture.json')
            or receipt['videoSha256'] != manifest['files']['video.h264']['sha256']
            or receipt['videoSha256'] != file_sha(alternate_capture / 'video.h264')):
        raise ValueError('Reserve alignment uses different measured maps or source captures')
    selected, = (row for row in report['candidates'] if row['focus'] == report['selectedFocal'])
    held, mapping = selected['held'], selected['mapping']
    if (held['views'] < 6 or held['blocks'] < 3 or not 0 <= held['centerP95'] <= 1.5
            or not 0 <= held['angleP95'] <= 6):
        raise ValueError('Reserve alignment lacks independent geometric support')
    focal_key = str(report['selectedFocal'])
    support_times = [row['results'][focal_key]['primarySeconds'] for row in report['samples']
                     if row['fold'] == 'held' and focal_key in row['results']]
    if not support_times or any(not math.isfinite(at) or at < 0 for at in support_times):
        raise ValueError('Reserve alignment has no measured primary time interval')
    bounds = min(support_times), max(support_times)
    if bounds[0] >= bounds[1]:
        raise ValueError('Reserve alignment interval has no extent')
    scale = mapping['scale']
    rotation = np.asarray(mapping['rotation'], np.float64)
    translation = np.asarray(mapping['translation'], np.float64)
    if (not math.isfinite(scale) or scale <= 0 or rotation.shape != (3, 3)
            or translation.shape != (3,) or not np.isfinite(translation).all()
            or not np.allclose(rotation @ rotation.T, np.eye(3), rtol=0., atol=1e-6)
            or not math.isclose(np.linalg.det(rotation), 1., abs_tol=1e-6)):
        raise ValueError('Reserve alignment is not a proper similarity')
    sparse = SparseRoute.load(alternate_maps[0], sha256=alternate)
    manifest_sha = file_sha(manifest_path)
    if sparse.source_capture_sha256 != manifest_sha:
        raise ValueError('Alternate sparse route uses a different capture')
    files = {path: digest, alternate_maps[0]: alternate, manifest_path: manifest_sha,
             alternate_job / 'geometry.json': report['alternateGeometrySha256'],
             alternate_capture / 'capture.json': report['alternateCaptureSha256'],
             alternate_capture / 'video.h264': receipt['videoSha256']}
    return (scale, rotation, translation), bounds, sparse, files


class _FullFrameSearch(ReferenceLKLocalizer):
    def __init__(self, route, *, primary, alignment, bounds, **kwargs):
        super().__init__(route, **kwargs)
        self.primary = primary
        self.scale, self.rotation, self.translation = alignment
        self.bounds = bounds
        try:
            self.ranks = GradientRanks(self._cache.arrays['grays'], self.mask)
        except BaseException:
            self.close()
            raise
        self.current_pixels = None
        self.canonical_envelope = None

    def _canonical(self, center):
        transformed = self.scale * (self.rotation @ center) + self.translation
        return transformed, self.primary._nearest(transformed)

    def _verify_held(self, world, pixels):
        fit = fit_partition(pixels)
        if fit.sum() < 16 or (~fit).sum() < 8:
            return None
        verified = self._verify_correspondences(world[fit], pixels[fit])
        if verified is None:
            return None
        if score_fixed_query(world, pixels, fit, *verified[:2], self.K) is None:
            self.last_diagnostic['heldSupportRejected'] = self.last_diagnostic.get('heldSupportRejected', 0) + 1
            return None
        center, nearest = self._canonical(verified[0])
        if (nearest is None or nearest[2] > 5 * trace_step_scale(self.primary.lengths)
                or not self.covers(self.np.interp(nearest[1], self.primary.cumulative, self.primary.reference_times))
                or not self.canonical_envelope(center, nearest[1], self.last_received)):
            self.last_diagnostic['canonicalRejected'] = self.last_diagnostic.get('canonicalRejected', 0) + 1
            return None
        return verified

    def covers(self, local_seconds):
        return self.bounds[0] <= local_seconds <= self.bounds[1]

    def _solve(self, *_unused):
        began = time.perf_counter()
        candidates = self.ranks.rank(self._gray)[:4].tolist()
        retained, proposals = [], []
        for index in candidates:
            count, verified = evaluate_reference(self, self._gray, index, verify=self._verify_held)
            retained.append(count)
            if verified is not None:
                proposals.append(verified[:4])
        self.last_diagnostic.update(method='full_frame_gradient_lk',
                                    candidateReferenceIndices=candidates, flowRetainedByCandidate=retained,
                                    verifiedCandidateCount=len(proposals),
                                    candidateMatchPnPMs=(time.perf_counter() - began) * 1000)
        return self._rank_proposals(proposals) if proposals else None

    def canonical_pose(self, pose):
        route = self.primary.route
        binding = dict(route_id=route.id, world_revision=route.world_revision)
        if pose.center is None:
            return replace(pose, **binding)
        center, (segment, progress, distance) = self._canonical(np.asarray(pose.center))
        rotation = np.asarray(pose.rotation).reshape(3, 3) @ self.rotation.T
        return replace(pose, **binding, center=tuple(center.tolist()), rotation=tuple(rotation.ravel().tolist()),
                       segment=segment, progress_units=progress, cross_track_units=distance,
                       polyline_px=self.primary._project(center, rotation, segment) if pose.state == 'localized' else ())


class FullFrameReserve(_BoundedConfirmationMixin, _FullFrameSearch):
    """Keep the ordinary three independent current observations before control."""

    verification_policy = _BoundedConfirmationMixin.verification_policy + ':gradient4_held_tiles'

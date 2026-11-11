"""Measure whether consecutive browser maps agree on a shared recording interval."""

import argparse
import json
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from motor_worker.route_localization import SparseRoute
from motor_worker.route_reference_view import reference_rotations
from scripts.pilot.atomic_json import write_json
from scripts.pilot.browser_route_lab.follow_world import file_sha


def read(path):
    return json.loads(path.read_bytes())


@dataclass(frozen=True)
class Window:
    job: Path
    route: SparseRoute
    rotations: tuple
    frames: dict
    first: int
    last: int
    map_sha: str
    geometry_sha: str | None = None


def open_window(job, parent, parent_hash):
    manifest_path = job / 'input/manifest.json'
    manifest = read(manifest_path)
    partition = manifest['diagnosticSource']['captureSlice']
    first, last = partition['firstFrameIndex'], partition['lastFrameIndex']
    frames = parent['frames']
    if (partition['sourceVideoSha256'] != parent['videoSha256']
            or partition['sourceCaptureReceiptSha256'] != parent_hash
            or not 0 <= first < last < len(frames)
            or partition['firstTimestampUs'] != frames[first]['timestampUs']
            or partition['lastTimestampUs'] != frames[last]['timestampUs']):
        raise ValueError('Window does not bind to the original recording')
    active = read(job / 'navigation/active.json')['id']
    if not re.fullmatch(r'[0-9a-f]{32}', active):
        raise ValueError('Invalid navigation attempt identity')
    folder = job / 'navigation' / active
    if read(folder / 'state.json')['phase'] != 'ready':
        raise ValueError('The window has no prepared localization map')
    receipt = read(folder / 'receipt.json')
    route = SparseRoute.load(folder / 'route.json', sha256=receipt['sha256'])
    if route.source_capture_sha256 != file_sha(manifest_path):
        raise ValueError('The map belongs to a different window')
    rotations = reference_rotations(job / 'geometry.json', route, receipt['geometry_sha256'])
    if rotations is None:
        raise ValueError('Missing source-bound camera orientations')
    camera_by_frame = {}
    for index, (local, seconds) in enumerate(zip(route.source_frame_indices, route.source_seconds, strict=True)):
        absolute = first + local
        if (not first <= absolute <= last or absolute in camera_by_frame
                or abs(seconds - (frames[absolute]['timestampUs'] - frames[first]['timestampUs']) / 1e6) > .00003):
            raise ValueError('A camera is not bound to its source frame and time')
        camera_by_frame[absolute] = index
    return Window(job, route, rotations, camera_by_frame, first, last, receipt['sha256'], receipt['geometry_sha256'])


def compare(before, after, frames, *, prefer_early=False):
    if not before.first < after.first <= before.last < after.last:
        raise ValueError('Expected consecutive windows with forward overlap')
    ids = sorted(before.frames.keys() & after.frames.keys())
    seconds = np.array([frames[index]['timestampUs'] / 1e6 for index in ids])
    ai = [before.frames[i] for i in ids]
    bi = [after.frames[i] for i in ids]
    if any(before.route.reference_rgb_sha256[a] != after.route.reference_rgb_sha256[b]
           for a, b in zip(ai, bi, strict=True)):
        raise ValueError('A shared source frame decodes differently between windows')
    held = np.arange(len(ids)) % 3 == 1
    full = fit_interval(before, after, ai, bi, seconds, held)
    if full['reason'] == 'overlap_alignment_disagrees':
        # Test the two fixed edges with the same original holdout partition.
        late = int(np.searchsorted(seconds, seconds[-1] - 5.5))
        early = int(np.searchsorted(seconds, seconds[0] + 5.5, side='right'))
        # With sparse exact matches, extend an edge only to satisfy the original
        # count and span requirements. Cap that extension at nine seconds.
        late = max(int(np.searchsorted(seconds, seconds[-1] - 9.)),
                   min(late, len(seconds) - 9, int(np.searchsorted(seconds, seconds[-1] - 5., side='right')) - 1))
        early = min(int(np.searchsorted(seconds, seconds[0] + 9., side='right')),
                    max(early, 9, int(np.searchsorted(seconds, seconds[0] + 5.)) + 1))
        edges = [('late_overlap', slice(late, None)), ('early_overlap', slice(0, early))]
        if prefer_early:
            edges.reverse()
        for label, region in edges:
            if len(seconds[region]) == len(seconds):
                continue
            edge = fit_interval(before, after, ai[region], bi[region], seconds[region], held[region])
            if edge['passed']:
                return dict(edge, qualificationInterval=label, fullOverlap=full)
    return dict(full, qualificationInterval='full_overlap')


def fit_interval(before, after, ai, bi, seconds, held):
    result = dict(before=str(before.job), after=str(after.job), beforeMapSha256=before.map_sha,
                  afterMapSha256=after.map_sha, beforeGeometrySha256=before.geometry_sha,
                  afterGeometrySha256=after.geometry_sha, sharedCameras=len(ai), passed=False)
    if len(ai) < 9 or seconds[-1] - seconds[0] < 5:
        return dict(result, reason='insufficient_identical_source_frames')
    target = np.asarray(before.route.camera_trace)[ai]
    source = np.asarray(after.route.camera_trace)[bi]
    transforms = np.asarray(before.rotations)[ai].transpose(0, 2, 1) @ np.asarray(after.rotations)[bi]
    u, _, vt = np.linalg.svd(transforms[~held].sum(axis=0))
    rotation = u @ np.diag([1., 1., np.linalg.det(u @ vt)]) @ vt
    aligned = source @ rotation.T
    x, y = aligned[~held], target[~held]
    centered = x - x.mean(axis=0)
    variance = np.sum(centered**2)
    if variance < 1e-10:
        return dict(result, reason='alignment_has_no_translation_baseline')
    scale = float(np.sum(centered * (y - y.mean(axis=0))) / variance)
    translation = y.mean(axis=0) - scale * x.mean(axis=0)
    steps = np.linalg.norm(np.diff(np.asarray(before.route.camera_trace), axis=0), axis=1)
    moving = steps[steps > 1e-6]
    if not len(moving) or not np.isfinite(scale) or scale <= 0:
        return dict(result, reason='alignment_scale_invalid')
    step = float(np.median(moving))
    residuals = np.linalg.norm(scale * aligned[held] + translation - target[held], axis=1) / step
    angles = np.degrees(np.arccos(np.clip((np.trace(rotation.T @ transforms[held], axis1=1, axis2=2) - 1) / 2,
                                          -1, 1)))
    center_p95, angle_p95 = float(np.percentile(residuals, 95)), float(np.percentile(angles, 95))
    passed = center_p95 <= 1.5 and angle_p95 <= 6
    return dict(result, passed=passed, reason='shared_geometry_consistent' if passed else 'overlap_alignment_disagrees',
                firstSharedSeconds=float(seconds[0]), lastSharedSeconds=float(seconds[-1]),
                fitViews=int((~held).sum()), heldOutViews=int(held.sum()), centerP95ReferenceSteps=center_p95,
                orientationP95Degrees=angle_p95, previousReferenceStep=step,
                nextToPrevious=dict(scale=scale, rotation=rotation.tolist(), translation=translation.tolist()))


def audit(parent_folder, jobs, *, prefer_early=False):
    parent_path = parent_folder / 'capture.json'
    parent = read(parent_path)
    parent_hash = file_sha(parent_path)
    if file_sha(parent_folder / 'video.h264') != parent['videoSha256']:
        raise ValueError('Original recording differs from its receipt')
    windows = [open_window(job, parent, parent_hash) for job in jobs]
    comparisons = [compare(a, b, parent['frames'], prefer_early=prefer_early) for a, b in zip(windows, windows[1:])]
    return dict(schema='sphere-browser-route-overlap-audit-v1', sourceCaptureSha256=parent_hash,
                sourceVideoSha256=parent['videoSha256'], comparisons=comparisons,
                completeRecording=windows[0].first == 0 and windows[-1].last == len(parent['frames']) - 1,
                allOverlapsPassed=all(row['passed'] for row in comparisons))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--parent', required=True, type=Path)
    parser.add_argument('--job', required=True, action='append', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--prefer-early-overlap', action='store_true', help='when both edges qualify, select the earlier one')
    args = parser.parse_args()
    if not 2 <= len(args.job) <= 8 or args.output.exists():
        parser.error('Supply two to eight consecutive prepared jobs and a new output path')
    write_json(args.output, audit(args.parent, args.job, prefer_early=args.prefer_early_overlap))


if __name__ == '__main__':
    main()

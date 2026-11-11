"""Score archived browser poses against independent viewer positions after a drive."""

import argparse
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path

import numpy as np

from scripts.pilot.atomic_json import write_json
from scripts.pilot.browser_route_lab.capture_world import read_share
from scripts.pilot.browser_route_lab.follow_world import file_sha


def read_bound(path, expected=None):
    data = path.read_bytes()
    if expected is not None and hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f'Archived artifact changed: {path}')
    return json.loads(data)


def checked_digest(hashes, name):
    digest = hashes.get(name)
    if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest):
        raise ValueError(f'Missing recorded digest: {name}')
    return digest


def map_source(item, capture, capture_sha, native):
    job, hashes = Path(item['job']), item['sourceHashes']
    routes = [name for name in hashes if re.fullmatch(r'navigation/[0-9a-f]{32}/route.json', name)]
    if len(routes) != 1:
        raise ValueError('Expected exactly one map pinned in the drive receipt')
    route_sha = checked_digest(hashes, routes[0])
    route = read_bound(job / routes[0], route_sha)
    manifest_sha = checked_digest(hashes, 'input/manifest.json')
    manifest = read_bound(job / 'input/manifest.json', manifest_sha)
    if route['source_capture_sha256'] != manifest_sha:
        raise ValueError('Map and input manifest do not match')
    source = manifest['diagnosticSource']
    frames = capture['frames']
    partition = source.get('captureSlice')
    if partition is None:
        if (source['captureReceiptSha256'] != capture_sha
                or manifest['files']['video.h264']['sha256'] != capture['videoSha256']):
            raise ValueError('The map was built from a different recording')
        first, last = 0, len(frames) - 1
    else:
        first, last = partition['firstFrameIndex'], partition['lastFrameIndex']
        if (not 0 <= first < last < len(frames)
                or partition['sourceCaptureReceiptSha256'] != capture_sha
                or partition['sourceVideoSha256'] != capture['videoSha256']
                or partition['firstTimestampUs'] != frames[first]['timestampUs']
                or partition['lastTimestampUs'] != frames[last]['timestampUs']):
            raise ValueError('The map window does not bind to the original recording')
    binding = route
    if native is not None:
        native_sha = checked_digest(native, 'sha256')
        binding = read_bound(Path(native['route']), native_sha)
        if (binding['source_geometry_sha256'] != checked_digest(hashes, 'geometry.json')
                or any(binding[key] != route[key] for key in (
                    'source_capture_sha256', 'camera_trace', 'source_seconds', 'source_frame_indices',
                    'reference_rgb_sha256', 'intrinsics', 'profile'))):
            raise ValueError('Native references and the archived map use different coordinates or images')
        route_sha = native_sha
    indices = route['source_frame_indices']
    seconds = route['source_seconds']
    if (len(indices) != len(route['camera_trace']) or len(seconds) != len(indices)
            or any(type(index) is not int or not 0 <= index <= last - first for index in indices)
            or any(b <= a for a, b in zip(indices, indices[1:]))
            or any(not np.isfinite(sec) or abs(
                (frames[first + index]['timestampUs'] - frames[first]['timestampUs']) / 1e6 - sec
            ) > .00003 for index, sec in zip(indices, seconds, strict=True))):
        raise ValueError('Camera times are not bound to the source frame index')
    return binding, route_sha, [frames[first + index] for index in indices]


def fit_viewer_alignment(trace, positions):
    """Keep every third reference for a check of the report coordinate system."""
    trace, positions = np.asarray(trace, float), np.asarray(positions, float)
    if (trace.ndim != 2 or trace.shape[1] != 3 or positions.shape != trace.shape
            or len(trace) < 9 or not np.isfinite(trace).all() or not np.isfinite(positions).all()):
        raise ValueError('Alignment requires at least nine finite paired 3D reference positions')
    held = np.arange(len(trace)) % 3 == 1
    x, y = trace[~held], positions[~held]
    cx, cy = x.mean(axis=0), y.mean(axis=0)
    x, y = x - cx, y - cy
    u, singular, vt = np.linalg.svd(y.T @ x)
    if singular[0] <= 0 or singular[1] <= singular[0] * 1e-6:
        raise ValueError('Reference alignment is degenerate')
    rotation = u @ np.diag([1., 1., np.linalg.det(u @ vt)]) @ vt
    scale = np.sum((x @ rotation.T) * y) / np.sum(x**2)
    if not np.isfinite(scale) or scale <= 0:
        raise ValueError('Reference alignment has no positive scale')
    linear = scale * rotation
    translation = cy - linear @ cx
    error = np.linalg.norm((trace[held] @ linear.T + translation - positions[held])[:, :2], axis=1)
    return linear, translation, dict(fitCameras=int((~held).sum()), heldOutCameras=int(held.sum()),
                                     p95MapUnits=float(np.percentile(error, 95)),
                                     maximumMapUnits=float(error.max()))


def positions_summary(rows, budget):
    errors = np.asarray([row['errorMapUnits'] for row in rows])
    if not len(errors):
        return dict(scored=0, overBudget=None, medianMapUnits=None, p95MapUnits=None, maximumMapUnits=None)
    return dict(scored=len(errors), overBudget=int((errors > budget).sum()), medianMapUnits=float(np.median(errors)),
                p95MapUnits=float(np.percentile(errors, 95)), maximumMapUnits=float(errors.max()))


def score_window(rows, binding, linear, translation):
    scored = []
    for row in rows:
        pose = row['pose']
        if ((pose['route_id'], pose['world_revision']) != (binding['id'], binding['world_revision'])
                or pose['receiver_sequence'] != row['sequence']):
            raise ValueError('Drive observation does not belong to its recorded map and sequence')
        if pose['state'] != 'localized' or row['at'] is None:
            continue
        center = np.asarray(pose['center'], float)
        observed = np.asarray(row['at'], float)
        if (center.shape != (3,) or observed.shape != (2,)
                or not np.isfinite(center).all() or not np.isfinite(observed).all()):
            raise ValueError('Invalid localized center or independent viewer position')
        estimated = (linear @ center + translation)[:2]
        age = row['decisionBrowserMs'] - row['sourceBrowserMs']
        following = (row['plan']['phase'] == 'following' and row['plan']['speedAccepted']
                     and not row.get('rejectedLate') and not row.get('vehicleLost') and 0 <= age < 250)
        scored.append(dict(sequence=row['sequence'], wallSeconds=row['seconds'],
                           sourceSeconds=row['referenceSeconds'], following=following, browserAgeMs=age,
                           inliers=pose['inliers'], errorMapUnits=float(np.linalg.norm(estimated - observed)),
                           estimatedXY=estimated.tolist(), observedXY=observed.tolist()))
    return scored


def audit(teacher, drive_receipt, budget):
    capture_path = teacher / 'capture.json'
    capture_sha, receipt_sha = file_sha(capture_path), file_sha(drive_receipt)
    capture, drive = read_bound(capture_path, capture_sha), read_bound(drive_receipt, receipt_sha)
    if (drive['schema'] != 'sphere-browser-faggio-closed-loop-v1' or drive['completeEvidence'] is not True
            or drive['coordinatesUsedForControl'] is not False):
        raise ValueError('Expected a completed evidence receipt with separate viewer diagnostics')
    if file_sha(teacher / 'video.h264') != capture['videoSha256']:
        raise ValueError('Teacher video differs from its capture receipt')
    if file_sha(Path(drive['reference']) / 'capture.json') != capture_sha:
        raise ValueError('Teacher recording does not match the drive')
    windows = drive['windowMaps']
    native = {row['job']: row for row in drive.get('referenceLKMaps', [])}
    if (len(native) != len(drive.get('referenceLKMaps', []))
            or not native.keys() <= {row['job'] for row in windows}):
        raise ValueError('Unexpected native map references')
    recovery = set(drive.get('referenceRecoveryJobs', []))
    if not recovery <= native.keys():
        raise ValueError('Recovery requires a bound native reference')
    observations = defaultdict(list)
    previous = 0
    for row in drive['observations']:
        sequence, window = row['sequence'], row['window']
        if sequence <= previous or not 0 <= window < len(windows):
            raise ValueError('Unordered observations or an unknown map window')
        previous = sequence
        observations[window].append(row)
    results = []
    for index, item in enumerate(windows):
        if not observations[index]:
            continue
        binding, digest, source_frames = map_source(item, capture, capture_sha, native.get(item['job']))
        recovery_digest = None
        if item['job'] in recovery:
            # Validate the alternate source above, then score the canonical
            # sparse identity used by the driver before and after recovery.
            recovery_digest = digest
            binding, digest, source_frames = map_source(item, capture, capture_sha, None)
        viewer = [read_share(row['shareUrl']) for row in source_frames]
        if any(sample is None for sample in viewer):
            raise ValueError('Missing independent position on a source camera frame')
        linear, translation, alignment = fit_viewer_alignment(binding['camera_trace'],
                                                             [sample['at'] for sample in viewer])
        rows = score_window(observations[index], binding, linear, translation)
        localized = sum(row['pose']['state'] == 'localized' for row in observations[index])
        results.append(dict(window=index, mapSha256=digest, recoveryMapSha256=recovery_digest,
                            observations=len(observations[index]),
                            localized=localized, missingViewerPosition=localized - len(rows),
                            calibration=alignment, calibrationWithinBudget=alignment['p95MapUnits'] <= budget,
                            localizedPositions=positions_summary(rows, budget),
                            followingPositions=positions_summary([row for row in rows if row['following']], budget),
                            positions=rows))
    return dict(schema='sphere-browser-drive-pose-audit-v1', reportOnly=True, phase=drive['phase'],
                driveReceiptSha256=receipt_sha, teacherCaptureSha256=capture_sha,
                teacherVideoSha256=capture['videoSha256'], videoOnly=drive['controlInputs']['videoOnly'],
                errorBudgetMapUnits=budget, windows=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--teacher', type=Path, required=True)
    parser.add_argument('--run', type=Path, required=True)
    parser.add_argument('--error-budget', type=float, required=True, help='XY error in viewer map units')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists() or not np.isfinite(args.error_budget) or args.error_budget <= 0:
        parser.error('Supply a new output file and a positive finite error budget')
    write_json(args.output, audit(args.teacher, args.run / 'progress.json', args.error_budget))


if __name__ == '__main__':
    main()

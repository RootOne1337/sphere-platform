"""Build measured intermediate appearances for a source-bound browser lab map."""

from __future__ import annotations

import argparse
import hashlib
from collections import Counter
from contextlib import closing
from itertools import accumulate
from pathlib import Path
from uuid import uuid4

import cv2 as cv
import numpy as np

from motor_worker.browser_teach import decoded_browser, validate_browser
from motor_worker.policy import PolicyFrame
from motor_worker.route_localization import (
    inlier_spatial_support,
    prepare_feature_gray,
    trace_step_scale,
)
from motor_worker.route_reference_lk import ReferenceLKLocalizer, ReferenceLKRoute
from scripts.pilot.atomic_json import write_json
from scripts.pilot.browser_route_lab.audit_window_overlap import file_sha, open_window
from scripts.pilot.browser_route_lab.limits import MAX_VIDEO_BYTES
from scripts.pilot.browser_route_lab.relight_capture import read_receipt

SCHEMA = 'sphere-lab-reference-midpoints-v1'
SIDECAR = 'midpoints.npz'
MAX_VIEWS = 24
MAX_VIEW_ROWS = 512


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def select_midpoints(source_indices, timestamps, left_views):
    if (not 1 <= len(left_views) <= MAX_VIEWS or len(set(left_views)) != len(left_views)
            or any(type(index) is not int or not 0 <= index < len(source_indices) - 1 for index in left_views)):
        raise ValueError(f'Choose between one and {MAX_VIEWS} distinct pairs of consecutive measured views')
    pairs = {}
    for left in sorted(left_views):
        first, last = source_indices[left:left + 2]
        if last - first < 2:
            raise ValueError('A measured view pair has no intermediate source frame')
        middle = (timestamps[first] + timestamps[last]) / 2
        index = min(range(first + 1, last), key=lambda candidate: abs(timestamps[candidate] - middle))
        pairs[index] = (left, left + 1)
    return pairs


def _track(before, after, pixels, mask):
    old = np.asarray(pixels, dtype=np.float32).reshape(-1, 1, 2)
    options = dict(winSize=(21, 21), maxLevel=3,
                   criteria=(cv.TERM_CRITERIA_EPS | cv.TERM_CRITERIA_COUNT, 30, .01))
    current, status, error = cv.calcOpticalFlowPyrLK(before, after, old, None, **options)
    if current is None or status is None or error is None:
        return []
    xy = current.reshape(-1, 2)
    width, height = after.shape[1], after.shape[0]
    inside = np.isfinite(xy).all(axis=1) & (xy >= 0).all(axis=1) & (xy < (width, height)).all(axis=1)
    indices = np.flatnonzero(inside)
    if not len(indices):
        return []
    back, back_status, _ = cv.calcOpticalFlowPyrLK(after, before, current[inside], None, **options)
    if back is None or back_status is None:
        return []
    x, y = np.minimum(np.rint(xy[inside]).astype(int), (width - 1, height - 1)).T
    discrepancy = np.linalg.norm(back.reshape(-1, 2) - old[inside].reshape(-1, 2), axis=1)
    errors = error.ravel()[inside]
    keep = ((status.ravel()[inside] == 1) & (back_status.ravel() == 1) & (mask[y, x] != 0)
            & np.isfinite(discrepancy) & (discrepancy <= 1.) & np.isfinite(errors) & (errors <= 12.))
    return list(zip(indices[keep], xy[inside][keep].astype(float), (errors + discrepancy)[keep], strict=True))


def _unique_observations(groups):
    candidates = []
    conflicts = 0
    for identity, group in groups.items():
        if len(group) > 1 and np.linalg.norm(group[0][1] - group[1][1]) > 1.:
            conflicts += 1
            continue
        row, pixel, quality = min(group, key=lambda item: (item[2], item[0]))
        candidates.append((identity, row, pixel, quality))
    rounded = Counter(tuple(np.rint(item[2]).astype(int)) for item in candidates)
    unique = [item for item in candidates if rounded[tuple(np.rint(item[2]).astype(int))] == 1]
    return sorted(unique, key=lambda item: (item[3], item[0]))[:MAX_VIEW_ROWS], conflicts


def _measure_source(tracker, gray, parents, evidence):
    arrays = tracker._cache.arrays
    groups = {}
    retained = {}
    for view in parents:
        start, end = map(int, arrays['offsets'][view:view + 2])
        tracked = _track(arrays['grays'][view], gray, arrays['pixels'][start:end], tracker.mask)
        retained[str(view)] = len(tracked)
        for index, pixel, quality in tracked:
            row = int(start + index)
            groups.setdefault(int(arrays['native_ids'][row]), []).append((row, pixel, quality))
    matches, conflicts = _unique_observations(groups)
    rows = np.asarray([item[1] for item in matches], dtype='<i8')
    ids = np.asarray([item[0] for item in matches], dtype='<u8')
    pixels = np.asarray([item[2] for item in matches], dtype=np.float64).reshape(-1, 2)
    world = arrays['xyz'][rows]
    train = np.asarray([hashlib.sha256(str(int(identity)).encode()).digest()[0] < 179 for identity in ids], dtype=bool)
    held = ~train
    evidence.update(retainedByParent=retained, conflictingIds=conflicts,
                    trainCount=int(train.sum()), heldoutCount=int(held.sum()))
    if train.sum() < 24 or held.sum() < 20:
        return None, 'insufficient_disjoint_rows'

    tracker.last_diagnostic = {}
    cv.setRNGSeed(17)
    pose = tracker._verify_correspondences(world[train], pixels[train])
    if pose is None:
        evidence['geometry'] = tracker.last_diagnostic
        return None, 'fit_geometry'
    center, rotation, inliers, _, _ = pose
    nearest = tracker._nearest(center)
    if nearest is None:
        return None, 'source_pose_outside_brackets'
    estimated = float(np.interp(nearest[1], tracker.cumulative, tracker.reference_times))
    evidence.update(estimatedSeconds=estimated, trainInliers=inliers)
    if (not tracker.reference_times[parents[0]] - .25 <= estimated <= tracker.reference_times[parents[1]] + .25
            or nearest[2] > trace_step_scale(tracker.lengths) * 2):
        return None, 'source_pose_outside_brackets'

    camera = (world - center) @ rotation.T
    projected = camera @ tracker.K.T
    with np.errstate(divide='ignore', invalid='ignore'):
        error = np.linalg.norm(projected[:, :2] / projected[:, 2:3] - pixels, axis=1)
    valid = (camera[:, 2] > 1e-5) & np.isfinite(error) & (error <= 3.)
    held_inliers = held & valid
    count = int(held_inliers.sum())
    evidence['heldoutInliers'] = count
    if (count < 20 or count * 2 < held.sum() or not inlier_spatial_support(pixels[held_inliers])
            or np.median(error[held_inliers]) > 2.):
        return None, 'heldout_geometry'
    evidence.update(inliers=int(valid.sum()), heldoutMedianErrorPx=float(np.median(error[held_inliers])))
    return (gray, rows[valid], pixels[valid].astype('<f4'), ids[valid]), None


def _verify_source_packets(source_video, parent, window, capture):
    offsets = list(accumulate((row['bytes'] for row in parent['frames']), initial=0))
    if offsets[-1] != source_video.stat().st_size or offsets[-1] > MAX_VIDEO_BYTES:
        raise ValueError('Original video extent does not match the capture')
    if file_sha(source_video) != parent['videoSha256']:
        raise ValueError('Original video hash does not match the capture')
    expected = parent['frames'][window.first:window.last + 1]
    if len(expected) != len(capture.frames):
        raise ValueError('Window frame count does not match the source')
    first_us = expected[0]['timestampUs']
    with source_video.open('rb') as video:
        video.seek(offsets[window.first])
        for original, frame in zip(expected, capture.frames, strict=True):
            unit = video.read(original['bytes'])
            ticks = round((original['timestampUs'] - first_us) * 90 / 1000)
            if (original['bytes'] != frame['bytes'] or original['key'] != frame['key']
                    or ticks != frame['relative_ticks_90k'] or _sha(unit) != frame['sha256']):
                raise ValueError('Window video packet does not match the source frame')


def build_midpoints(job, source, native_path, native_sha256, output, left_views):
    if output.exists() or source.name != 'capture.json':
        raise ValueError('Use a new output directory and the original capture.json')
    parent, parent_hash = read_receipt(source.parent)
    window = open_window(job, parent, parent_hash)
    capture = validate_browser(job / 'input')
    manifest_sha = _sha(capture.originals['manifest.json'])
    source_video = source.parent / 'video.h264'
    _verify_source_packets(source_video, parent, window, capture)
    timestamps = [row['timestampUs'] for row in parent['frames'][window.first:window.last + 1]]
    cameras = window.route
    targets = select_midpoints(cameras.source_frame_indices, timestamps, left_views)
    entries, rejected, views, seen = [], [], [], set()
    with closing(ReferenceLKRoute.load(native_path, sha256=native_sha256)) as native:
        if (native.source_capture_sha256 != manifest_sha or native.source_geometry_sha256 != window.geometry_sha
                or native.camera_trace != cameras.camera_trace or native.intrinsics != cameras.intrinsics
                or native.source_seconds != cameras.source_seconds
                or native.source_frame_indices != cameras.source_frame_indices
                or native.reference_rgb_sha256 != cameras.reference_rgb_sha256):
            raise ValueError('Native landmarks do not bind to the window and source cameras')
        epoch = str(uuid4())
        with closing(ReferenceLKLocalizer(native, capture_epoch=epoch, episode_id=epoch, goal_revision=epoch)) as tracker:
            for row, frame in decoded_browser(capture):
                index = row['index']
                if index not in targets:
                    continue
                seen.add(index)
                rgb = frame.to_ndarray(format='rgb24')
                if rgb.shape[:2] != (540, 960):
                    raise ValueError('Source frame geometry differs from the native map')
                rgb_bytes = rgb.tobytes()
                gray = prepare_feature_gray(PolicyFrame(epoch, index + 1, 0., 960, 540, rgb_bytes))
                parents = targets[index]
                view = dict(sourceIndex=index, sourceSeconds=row['relative_ticks_90k'] / 90000,
                            parentIndices=list(parents), sourceAccessUnitSha256=row['sha256'],
                            sourceRgbSha256=_sha(rgb_bytes), sourceGraySha256=_sha(gray.tobytes()))
                if view['sourceRgbSha256'] in native.reference_rgb_sha256:
                    rejected.append(dict(view, reason='duplicate_source_appearance'))
                    continue
                measured, reason = _measure_source(tracker, gray, parents, view)
                if measured is None:
                    rejected.append(dict(view, reason=reason))
                    continue
                entries.append(measured)
                views.append(view)

    if seen != targets.keys():
        raise ValueError('Intermediate source frames could not be decoded')
    if not entries:
        raise ValueError(f'No intermediate source frame passed geometry: {rejected}')
    if (file_sha(source) != parent_hash or file_sha(source_video) != parent['videoSha256']
            or file_sha(job / 'input/manifest.json') != manifest_sha
            or file_sha(job / 'geometry.json') != window.geometry_sha or file_sha(native_path) != native_sha256):
        raise ValueError('A bound source artifact changed during the build')

    output.mkdir(parents=True, exist_ok=False)
    path = output / SIDECAR
    with path.open('xb') as target:
        np.savez_compressed(target, grays=np.asarray([entry[0] for entry in entries], dtype=np.uint8),
            offsets=np.r_[0, np.cumsum([len(entry[1]) for entry in entries])].astype('<i8'),
            nativeCacheRows=np.concatenate([entry[1] for entry in entries]),
            pixels=np.concatenate([entry[2] for entry in entries]),
            nativeIds=np.concatenate([entry[3] for entry in entries]))
    receipt = dict(schema=SCHEMA, nativeRouteSha256=native_sha256, sourceCaptureSha256=parent_hash,
                   sourceWindowManifestSha256=manifest_sha, sourceGeometrySha256=window.geometry_sha,
                   sidecarSha256=file_sha(path), views=views, rejectedViews=rejected)
    write_json(output / 'receipt.json', receipt)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--job', type=Path, required=True)
    parser.add_argument('--source', type=Path, required=True, help='original capture.json')
    parser.add_argument('--native-route', type=Path, required=True)
    parser.add_argument('--native-sha256', required=True)
    parser.add_argument('--output', type=Path, required=True, help='new sidecar directory')
    parser.add_argument('--between', type=int, action='append', required=True,
                        help='left index of two consecutive measured reference views')
    args = parser.parse_args()
    cv.setNumThreads(1)
    build_midpoints(args.job.resolve(), args.source.resolve(), args.native_route.resolve(),
                    args.native_sha256, args.output.resolve(), args.between)


if __name__ == '__main__':
    main()

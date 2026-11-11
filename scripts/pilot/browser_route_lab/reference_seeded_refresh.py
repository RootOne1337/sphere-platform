"""Experimental reference refresh with new, measured native landmarks."""

from dataclasses import dataclass
from types import SimpleNamespace

import numpy as np

from motor_worker.route_localization import RouteLocalizer, trace_step_scale
from scripts.pilot.browser_route_lab.focal_recovery import fit_partition
from scripts.pilot.check_route_coarse_retrieval import evaluate_reference


@dataclass(frozen=True)
class SeededReferenceRefresh:
    solution: tuple
    world: np.ndarray
    pixels: np.ndarray
    reference_indices: tuple[int, int]
    novel_inliers: tuple[int, int]
    seed_held: tuple[int, int, int]
    reference_held: tuple[tuple[int, int, int], tuple[int, int, int]]


def _project(localizer, world, center, rotation):
    cv = localizer.cv
    pixels = cv.projectPoints(world, cv.Rodrigues(rotation)[0], -rotation @ center,
                              localizer.K, None)[0].reshape(-1, 2)
    depth = ((world - center) @ rotation.T)[:, 2]
    return pixels, depth


def _measure_partition(localizer, verifier, world, pixels):
    """Require held observations to agree with the disjoint tile fit."""
    fit = fit_partition(pixels)
    if int(fit.sum()) < 24 or int((~fit).sum()) < 8:
        return None
    pose = RouteLocalizer._verify_correspondences(verifier, world[fit], pixels[fit])
    if pose is None or not localizer._allows_verified_center(pose[0]):
        return None
    held_world, held_pixels = world[~fit], pixels[~fit]
    projected, depth = _project(localizer, held_world, *pose[:2])
    matches = (np.linalg.norm(projected - held_pixels, axis=1) <= 3.) & (depth > 1e-5)
    count, total = int(matches.sum()), len(matches)
    tiles = len(np.unique(np.floor(held_pixels[matches] / 32), axis=0))
    if count < 8 or count * 2 < total or tiles < 5:
        return None
    return pose, (count, total, tiles)


def _measure_reference(localizer, verifier, gray, at, seed, excluded):
    arrays = localizer._cache.arrays
    first, last = map(int, arrays['offsets'][at:at + 2])
    world = arrays['xyz'][first:last]
    if len(world) < 24:
        return None
    center, rotation = seed[:2]
    projected, depth = _project(localizer, world, center, rotation)
    width, height = gray.shape[1], gray.shape[0]
    in_frame = (np.isfinite(projected).all(axis=1) & (depth > 1e-5)
                & (projected[:, 0] >= 7) & (projected[:, 0] < width - 7)
                & (projected[:, 1] >= 7) & (projected[:, 1] < height - 7))
    seen, indices = excluded.copy(), []
    for index in np.flatnonzero(in_frame):
        point = tuple(world[index])
        if point not in seen:
            seen.add(point)
            indices.append(index)
    if len(indices) < 24:
        return None

    def verify(points, pixels):
        projection, _ = _project(localizer, points, center, rotation)
        close = np.linalg.norm(projection - pixels, axis=1) <= 4.
        points, pixels = points[close], pixels[close]
        held = _measure_partition(localizer, verifier, points, pixels)
        if held is None:
            return None
        pose = RouteLocalizer._verify_correspondences(verifier, points, pixels)
        if pose is None or pose[2] < 24 or not localizer._allows_verified_center(pose[0]):
            return None
        return pose, points[pose[4]], pixels[pose[4]], held[1]

    _, evidence = evaluate_reference(localizer, gray, at, initial_pixels=projected[indices],
                                     point_indices=indices, verify=verify)
    return evidence


def _nearby_references(times, seconds):
    insertion = int(np.searchsorted(times, seconds))
    nearby = range(max(0, insertion - 2), min(len(times), insertion + 2))
    return tuple(sorted(nearby, key=lambda index: abs(times[index] - seconds))[:2])


def measure_seeded_reference_refresh(localizer, gray, flow_world, flow_pixels, *,
                                     excluded_world=None, fresh=lambda: True):
    """Refresh from at most two nearby images after a measured current-flow pose.

    Flow and reference poses each need disjoint image evidence. The caller owns
    the current-frame clock, temporal confirmation and control admission.
    """
    if not fresh():
        return None
    flow_world, flow_pixels = np.asarray(flow_world), np.asarray(flow_pixels)
    if (flow_world.ndim != 2 or flow_world.shape[1:] != (3,)
            or flow_pixels.shape != (len(flow_world), 2)
            or not np.isfinite(flow_world).all() or not np.isfinite(flow_pixels).all()):
        return None

    # Isolate diagnostic counters from the main reference lookup. Use its
    # exact PnP verifier, then check the live control envelope explicitly.
    verifier = SimpleNamespace(cv=localizer.cv, np=localizer.np, K=localizer.K,
                               last_diagnostic={}, _record_geometry_rejection=lambda _: None)
    flow = _measure_partition(localizer, verifier, flow_world, flow_pixels)
    if flow is None or not fresh():
        return None
    seed, seed_held = flow
    near = localizer._nearest(seed[0])
    if near is None:
        return None
    source_time = float(np.interp(near[1], localizer.cumulative, localizer.reference_times))
    indices = _nearby_references(localizer.reference_times, source_time)
    if len(indices) != 2:
        return None
    excluded = {tuple(point) for point in flow_world}
    if excluded_world is not None:
        excluded.update(tuple(point) for point in excluded_world)

    proofs = []
    for index in indices:
        if not fresh():
            return None
        evidence = _measure_reference(localizer, verifier, gray, index, seed, excluded)
        if evidence is None:
            return None
        proofs.append(evidence)

    first, second = proofs
    step = trace_step_scale(localizer.lengths)
    if (not fresh() or np.linalg.norm(first[0][0] - second[0][0]) > .75 * step
            or localizer._competing_pose(first[0], second[0])
            or any(np.linalg.norm(item[0][0] - seed[0]) > .75 * step for item in proofs)):
        return None

    _, new_world, new_pixels, _ = max(proofs, key=lambda item: item[0][2])
    # Stage only one reference's points. The other reference confirms the
    # candidate without contributing a duplicate observation of the same XYZ.
    world = np.vstack((flow_world, new_world))
    pixels = np.vstack((flow_pixels, new_pixels))
    solution = RouteLocalizer._verify_correspondences(verifier, world, pixels)
    if (solution is None or solution[2] < 24 or not localizer._allows_verified_center(solution[0])
            or np.linalg.norm(solution[0] - seed[0]) > .75 * step
            or not fresh()):
        return None
    return SeededReferenceRefresh(solution, world, pixels, indices,
                                  (first[0][2], second[0][2]), seed_held, (first[3], second[3]))

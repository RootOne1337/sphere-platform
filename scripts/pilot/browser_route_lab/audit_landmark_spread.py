"""Report the spatial coverage of a prepared map at its recorded camera poses."""

import argparse
from pathlib import Path

import numpy as np

from motor_worker.route_localization import SIZE, feature_mask, inlier_spatial_support
from scripts.pilot.atomic_json import write_json
from scripts.pilot.browser_route_lab.audit_window_overlap import open_window, read
from scripts.pilot.browser_route_lab.follow_world import file_sha


def project_landmarks(points, center, rotation, intrinsics, mask):
    camera = (points - center) @ rotation.T
    camera = camera[camera[:, 2] > 1e-5]
    fx, fy, cx, cy = intrinsics
    pixels = camera[:, :2] / camera[:, 2, None] * [fx, fy] + [cx, cy]
    inside = ((pixels >= 0) & (pixels < SIZE)).all(axis=1)
    pixels = pixels[inside]
    x, y = np.minimum(np.rint(pixels).astype(np.int64), np.asarray(SIZE) - 1).T
    return pixels[mask[y, x] != 0]


def image_spread(pixels):
    columns, edges = np.histogram(pixels[:, 0], np.linspace(0, SIZE[0], 7))
    dominant = int(np.argmax(columns))
    other_columns = pixels[(pixels[:, 0] < edges[dominant]) | (pixels[:, 0] >= edges[dominant + 1])]
    span = None
    if len(pixels):
        span = np.ptp(np.percentile(pixels, [5, 95], axis=0), axis=0).tolist()
    return dict(projectedLandmarks=len(pixels), columns=columns.tolist(), trimmedSpanPx=span,
                passesProjectedSpread=len(pixels) >= 24 and inlier_spatial_support(pixels),
                spreadWithoutDensestColumn=len(other_columns) >= 24 and inlier_spatial_support(other_columns))


def audit_window(window, source_frames):
    route = window.route
    points = np.asarray(route.points)
    centers = np.asarray(route.camera_trace)
    visibility = np.zeros((len(centers), len(points)), dtype=bool)
    for landmark, views in enumerate(route.landmark_views):
        visibility[list(views), landmark] = True
    mask = feature_mask(route.profile)
    rows = []
    for source_index, view in sorted(window.frames.items()):
        nearby = visibility[max(0, view - 1):view + 2].any(axis=0)
        rotation = window.rotations[view]
        measured, neighborhood = (
            image_spread(project_landmarks(points[eligible], centers[view], rotation, route.intrinsics, mask))
            for eligible in (visibility[view], nearby)
        )
        rows.append(dict(view=view, sourceFrame=source_index,
                         sourceSeconds=source_frames[source_index]['timestampUs'] / 1e6,
                         observedInView=measured, candidateNeighborhood=neighborhood))
    sparse = sum(not row['candidateNeighborhood']['passesProjectedSpread'] for row in rows)
    return dict(job=str(window.job), mapSha256=window.map_sha, geometrySha256=window.geometry_sha,
                views=len(rows), sparseNeighborhoods=sparse, cameras=rows)


def audit(parent_folder, jobs):
    parent_path = parent_folder / 'capture.json'
    parent_hash = file_sha(parent_path)
    parent = read(parent_path)
    if file_sha(parent_path) != parent_hash or file_sha(parent_folder / 'video.h264') != parent['videoSha256']:
        raise ValueError('Original recording differs from its receipt')
    reports = [audit_window(open_window(job, parent, parent_hash), parent['frames']) for job in jobs]
    return dict(schema='sphere-route-landmark-spread-v1', reportOnly=True,
                sourceCaptureSha256=parent_hash, sourceVideoSha256=parent['videoSha256'],
                method='masked projected landmarks at recorded poses; no live image matches or occlusion checks',
                windows=reports)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--parent', required=True, type=Path)
    parser.add_argument('--job', required=True, action='append', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if not 1 <= len(args.job) <= 8 or args.output.exists():
        parser.error('Supply one to eight prepared windows and a new output path')
    write_json(args.output, audit(args.parent, args.job))


if __name__ == '__main__':
    main()

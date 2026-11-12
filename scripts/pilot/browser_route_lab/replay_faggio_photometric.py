"""Compare descriptor preprocessing on exact archived Faggio receiver frames."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from scripts.pilot.atomic_json import write_json
from scripts.pilot.route_cpu_runtime import initialize_route_cpu_runtime

VARIANTS = ('raw', 'clahe')


def replay(groups, limit, alignment_window, *, candidates=8):
    initialize_route_cpu_runtime()

    import cv2 as cv
    import numpy as np

    from motor_worker.route_localization import RouteLocalizer, SparseRoute, extract_gray_features
    from scripts.pilot.browser_route_lab.audit_drive_poses import fit_viewer_alignment, map_source
    from scripts.pilot.browser_route_lab.capture_world import read_share
    from scripts.pilot.browser_route_lab.follow_world import file_sha
    from scripts.pilot.browser_route_lab.replay_loss_matrix import score_position
    from scripts.pilot.browser_route_lab.replay_query_focal import read_frame

    cv.setNumThreads(1)
    clahe = cv.createCLAHE(clipLimit=2., tileGridSize=(8, 8))
    report, common = {}, None
    for name, path_specs in groups.items():
        selected, seen, receipts = [], set(), []
        for path, low, high in path_specs:
            receipt = path / 'progress.json'
            drive = json.loads(receipt.read_bytes())
            capture_path = Path(drive['reference']) / 'capture.json'
            capture_sha = file_sha(capture_path)
            capture = json.loads(capture_path.read_bytes())
            if (drive.get('completeEvidence') is not True or drive.get('sourceUnchanged') is not True
                    or drive.get('referenceCaptureSha256', capture_sha) != capture_sha
                    or file_sha(capture_path.with_name('video.h264')) != capture['videoSha256']):
                raise ValueError(f'Invalid drive or changed capture: {path}')
            item = drive['windowMaps'][0]
            binding, route_sha, source_frames = map_source(item, capture, capture_sha, None)
            identity = (capture_sha, route_sha, drive['descriptorMatchRatio'])
            if common is None:
                common = identity
                route_name, = [key for key in item['sourceHashes']
                               if re.fullmatch(r'navigation/[0-9a-f]{32}/route.json', key)]
                route = SparseRoute.load(Path(item['job']) / route_name, sha256=route_sha)
                low_source, high_source = alignment_window
                keep = (low_source <= np.asarray(binding['source_seconds'])) & (
                    np.asarray(binding['source_seconds']) <= high_source)
                alignment = fit_viewer_alignment(np.asarray(binding['camera_trace'])[keep],
                                                 [read_share(row['shareUrl'])['at']
                                                  for row, use in zip(source_frames, keep, strict=True) if use])
                if alignment[2]['p95MapUnits'] > 5:
                    raise ValueError('Held-out alignment does not support five-map-unit independent scoring')
                epoch = str(uuid4())
                solver = RouteLocalizer(route, capture_epoch=epoch, episode_id=epoch, goal_revision=epoch,
                                        candidate_limit=candidates)
                solver.DESCRIPTOR_MATCH_RATIO = drive['descriptorMatchRatio']
            if common != identity:
                raise ValueError('Compare only the same frozen capture, map and descriptor ratio')
            receipts.append(dict(path=str(receipt), sha256=file_sha(receipt), interval=[low, high],
                                 scene=drive['conditions']['actualStart']))
            for row in drive['observations']:
                if row['window'] or not row['frame'] or not low <= row['seconds'] <= high:
                    continue
                rgb_sha = row['pose']['source_rgb_sha256']
                if rgb_sha not in seen:
                    selected.append((path, row))
                    seen.add(rgb_sha)
        if not selected:
            raise ValueError(f'No distinct exact queries for {name}')
        observations = []
        for index in np.linspace(0, len(selected) - 1, min(limit, len(selected)), dtype=int):
            path, row = selected[index]
            gray = read_frame(path, row, epoch)
            results = {}
            for variant in VARIANTS:
                cv.setRNGSeed(17)
                solver.last_diagnostic = {}
                began = perf_counter()
                pixels, descriptors = extract_gray_features(clahe.apply(gray) if variant == 'clahe' else gray,
                                                            solver.mask)
                proposal = solver._solve(pixels, descriptors)
                elapsed = 1000 * (perf_counter() - began)
                score = score_position(row, *proposal[:2], alignment, np, solver) if proposal is not None else None
                results[variant] = dict(serviceMs=elapsed, inliers=0 if proposal is None else proposal[2],
                                        score=score, **solver.last_diagnostic)
            observations.append(dict(run=str(path), sequence=row['sequence'], seconds=row['seconds'],
                                     originalState=row['pose']['state'], originalAgeMs=row['sourceAgeMs'],
                                     rgbSha256=row['pose']['source_rgb_sha256'], variants=results))
        variants = {}
        for name_variant in VARIANTS:
            rows = [item['variants'][name_variant] for item in observations]
            def label(item):
                score = item['score']
                if not item['inliers']:
                    return 'unsupported'
                if score is None:
                    return 'unscored'
                return 'accurate' if score['xyError'] <= 5 and score['yawErrorDeg'] <= 10 else 'outside_budget'

            counts = Counter(map(label, rows))
            variants[name_variant] = dict(counts=dict(counts),
                                          serviceP95Ms=float(np.percentile([item['serviceMs'] for item in rows], 95)))
        report[name] = dict(receipts=receipts, distinctAvailable=len(selected), observations=observations,
                            variants=variants)
    return dict(schema='sphere-browser-faggio-photometric-replay-v1', reportOnly=True, captureSha256=common[0],
                mapSha256=common[1], descriptorRatio=common[2], alignment=alignment[2], xyBudgetMapUnits=5,
                alignmentSourceSeconds=alignment_window,
                yawBudgetDegrees=10, cvThreads=cv.getNumThreads(), opencv=cv.__version__, candidateLimit=candidates,
                scope='Single-frame descriptor proposals on the original map, without temporal confirmation or control',
                groups=report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--group', action='append', nargs=4, metavar=('NAME', 'RUN', 'START', 'END'), required=True,
                        help='group interval in elapsed seconds, repeat a name to pool distinct RGB from intervals')
    parser.add_argument('--limit', type=int, default=24)
    parser.add_argument('--candidates', type=int, choices=range(3, 9), default=8,
                        help='maximum reference neighborhoods per single-frame search')
    parser.add_argument('--alignment-window', type=float, nargs=2, metavar=('START', 'END'), required=True,
                        help='source recording seconds used for the diagnostic coordinate alignment')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if not 1 <= args.limit <= 64 or args.output.exists():
        parser.error('Use a new output and at most 64 samples per group')
    groups = {}
    for name, path, start, end in args.group:
        groups.setdefault(name, []).append((Path(path).resolve(), float(start), float(end)))
    low, high = args.alignment_window
    if not 0 <= low < high < float('inf'):
        parser.error('Alignment requires a finite, increasing interval of source time')
    write_json(args.output, replay(groups, args.limit, args.alignment_window, candidates=args.candidates))


if __name__ == '__main__':
    main()

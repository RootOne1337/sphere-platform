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
FAST_VARIANTS = (*VARIANTS, 'raw_shortlist', 'raw_75_shortlist', 'clahe_75', 'clahe_75_shortlist',
                 'clahe_shortlist', 'clahe_blend_shortlist')
SEQUENCE_VARIANTS = ('raw', 'raw_75_shortlist')


def _prepare_features(gray, mask, variant, cv, extract):
    if '_75' not in variant:
        return extract(gray, mask)
    size = (round(gray.shape[1] * .75), round(gray.shape[0] * .75))
    pixels, descriptors = extract(cv.resize(gray, size, interpolation=cv.INTER_AREA),
                                  cv.resize(mask, size, interpolation=cv.INTER_NEAREST))
    return (pixels + .5) * [gray.shape[1] / size[0], gray.shape[0] / size[1]] - .5, descriptors


def _sequence_admission(samples, solver, np, corridor, *, alternate, negative):
    """Replay descriptor proposals using live age, corridor and motion gates."""
    counts = Counter()
    cadence, confirmed_cadence, events = [], [], []
    run = profile = last_source = last_confirmed = busy_until = None
    consecutive, previous = 0, None
    for path, row, results, proposals in samples:
        at = row['sourceBrowserMs'] / 1000
        if path != run:
            run, profile = path, 'raw'
            last_source = last_confirmed = busy_until = previous = None
            consecutive = 0
        if busy_until is not None and at < busy_until:
            counts['busyFrameSkipped'] += 1
            continue
        gap = None if last_source is None else at - last_source
        if gap is not None:
            if gap <= 0:
                raise ValueError('Sequence needs increasing exact renderer timestamps')
            cadence.append(gap * 1000)
        last_source = at
        result, pose = results[profile], proposals[profile]
        age = result['estimatedDecisionAgeMs']
        if age is not None:
            busy_until = at + age / 1000
        failure = None
        if gap is not None and gap > .5:
            failure = 'observation_gap'
        elif age is None or age > 250:
            failure = 'decision_age'
        elif pose is None:
            failure = 'pose_not_verified'
        else:
            center, rotation = pose[:2]
            nearest = solver._nearest(center)
            if nearest is None or nearest[2] > corridor:
                failure = 'outside_corridor'
            elif previous is not None:
                old_center, old_rotation, old_progress, old_at = previous
                delta = float(np.arccos(np.clip((np.trace(rotation @ old_rotation.T) - 1) / 2, -1, 1)))
                limit = solver._motion_limit(old_progress, at - old_at)
                if np.linalg.norm(center - old_center) > limit or abs(nearest[1] - old_progress) > limit or delta > 1.05:
                    failure = 'pose_discontinuity'
        if failure is not None:
            previous, last_confirmed, consecutive = None, None, 0
            counts[failure] += 1
            if alternate:
                profile = SEQUENCE_VARIANTS[1] if profile == 'raw' else 'raw'
            continue
        previous = center, rotation, nearest[1], at
        consecutive += 1
        counts['confirming' if consecutive < 3 else 'confirmed'] += 1
        if consecutive < 3:
            continue
        if last_confirmed is not None:
            confirmed_cadence.append((at - last_confirmed) * 1000)
        last_confirmed = at
        score = result['score']
        if negative or (score is not None and (score['xyError'] > 5 or score['yawErrorDeg'] > 10)):
            counts['confirmedWrong'] += 1
        elif score is not None and score['sameRenderFrame']:
            counts['confirmedAccurate'] += 1
        else:
            counts['confirmedUnscored'] += 1
        events.append(dict(run=str(path), sequence=row['sequence'], sourceBrowserMs=row['sourceBrowserMs'],
                           rgbSha256=row['pose']['source_rgb_sha256'], profile=profile,
                           estimatedDecisionAgeMs=age, score=score))
    return dict(counts=dict(counts), processed=len(samples) - counts['busyFrameSkipped'],
                observationIntervalP50Ms=float(np.median(cadence)) if cadence else None,
                observationIntervalP95Ms=float(np.percentile(cadence, 95)) if cadence else None,
                confirmedIntervalP50Ms=float(np.median(confirmed_cadence)) if confirmed_cadence else None,
                confirmedIntervalP95Ms=float(np.percentile(confirmed_cadence, 95)) if confirmed_cadence else None,
                confirmedEvents=events)


def replay(groups, limit, alignment_window, *, candidates=8, fast_profiles=False, sequence_policy=False):
    initialize_route_cpu_runtime()

    import cv2 as cv
    import numpy as np

    from motor_worker.route_localization import (
        RouteLocalizer,
        SparseRoute,
        extract_gray_features,
        trace_step_scale,
    )
    from scripts.pilot.browser_route_lab.audit_drive_poses import fit_viewer_alignment, map_source
    from scripts.pilot.browser_route_lab.capture_world import read_share
    from scripts.pilot.browser_route_lab.follow_world import file_sha
    from scripts.pilot.browser_route_lab.replay_loss_matrix import score_position
    from scripts.pilot.browser_route_lab.replay_query_focal import read_frame

    class ShortlistLocalizer(RouteLocalizer):
        """Filter queries by approximate neighbors before exact covisible matching."""

        query_shortlist = None
        restrict_queries = False

        def _coarse_matches(self, descriptors):
            self.query_shortlist = None
            if not self.restrict_queries or self._proposal_index is None:
                return super()._coarse_matches(descriptors)
            # Use top eight approximate neighbors only to decide which query
            # features to test. Both nearest descriptors still come from the
            # full candidate neighborhood and compete in the original ratio test.
            extended = self._proposal_index.knnMatch(descriptors, k=8)
            if len(extended) == len(descriptors) and all(len(neighbors) == 8 for neighbors in extended):
                self.query_shortlist = np.asarray([[match.trainIdx for match in neighbors] for neighbors in extended])
            return [neighbors[:4] for neighbors in extended]

        def _solve_subset(self, pixels, descriptors, indices):
            if self.query_shortlist is not None:
                visible = np.zeros(len(self.descriptors), dtype=bool)
                visible[indices] = True
                keep = visible[self.query_shortlist].any(axis=1)
                pixels, descriptors = pixels[keep], descriptors[keep]
            return super()._solve_subset(pixels, descriptors, indices)

    modes = SEQUENCE_VARIANTS if sequence_policy else (FAST_VARIANTS if fast_profiles else VARIANTS)
    cv.setNumThreads(2 if fast_profiles or sequence_policy else 1)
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
                solver = ShortlistLocalizer(route, capture_epoch=epoch, episode_id=epoch, goal_revision=epoch,
                                            candidate_limit=candidates)
                solver.DESCRIPTOR_MATCH_RATIO = drive['descriptorMatchRatio']
            if common != identity:
                raise ValueError('Compare only the same frozen capture, map and descriptor ratio')
            receipts.append(dict(path=str(receipt), sha256=file_sha(receipt), interval=[low, high],
                                 scene=drive['conditions']['actualStart']))
            for row in drive['observations']:
                if ((row['window'] != 0) != name.startswith('negative-')
                        or not row['frame'] or not low <= row['seconds'] <= high):
                    continue
                rgb_sha = row['pose']['source_rgb_sha256']
                if rgb_sha not in seen:
                    selected.append((path, row))
                    seen.add(rgb_sha)
        if not selected:
            raise ValueError(f'No distinct exact queries for {name}')
        observations, sequence_samples = [], []
        if sequence_policy and len(selected) > limit:
            raise ValueError(f'Sequence replay would omit archived frames for {name}; narrow its interval')
        for index in np.linspace(0, len(selected) - 1, min(limit, len(selected)), dtype=int):
            path, row = selected[index]
            gray = read_frame(path, row, epoch)
            timing = row.get('timing') or {}
            active = timing.get('activeObservation') or {}
            host_age, localization_ms = timing.get('frameToHostDecisionMs'), active.get('localizationMs')
            observed_overhead_ms = (host_age - localization_ms
                                    if host_age is not None and localization_ms is not None
                                    and host_age >= localization_ms >= 0 else None)
            results, proposals = {}, {}
            for variant in modes:
                cv.setRNGSeed(17)
                solver.last_diagnostic = {}
                solver.restrict_queries = variant.endswith('_shortlist')
                began = perf_counter()
                image = clahe.apply(gray) if variant.startswith('clahe') else gray
                if variant.startswith('clahe_blend'):
                    image = cv.addWeighted(gray, .5, image, .5, 0)
                pixels, descriptors = _prepare_features(image, solver.mask, variant, cv, extract_gray_features)
                proposal = solver._solve(pixels, descriptors)
                proposals[variant] = proposal
                elapsed = 1000 * (perf_counter() - began)
                score = score_position(row, *proposal[:2], alignment, np, solver) if proposal is not None else None
                results[variant] = dict(serviceMs=elapsed, inliers=0 if proposal is None else proposal[2],
                                        estimatedDecisionAgeMs=(elapsed + observed_overhead_ms
                                                                if observed_overhead_ms is not None else None),
                                        score=score, **solver.last_diagnostic)
            observations.append(dict(run=str(path), sequence=row['sequence'], seconds=row['seconds'],
                                     originalState=row['pose']['state'], originalAgeMs=row['sourceAgeMs'],
                                     rgbSha256=row['pose']['source_rgb_sha256'], variants=results))
            if sequence_policy:
                sequence_samples.append((path, row, results, proposals))
        variants = {}
        def label(item):
            score = item['score']
            if not item['inliers']:
                return 'unsupported'
            if name.startswith('negative-'):
                return 'outside_budget'
            if score is None:
                return 'unscored'
            return 'accurate' if score['xyError'] <= 5 and score['yawErrorDeg'] <= 10 else 'outside_budget'

        for name_variant in modes:
            rows = [item['variants'][name_variant] for item in observations]
            counts = Counter(map(label, rows))
            ages = [r['estimatedDecisionAgeMs'] for r in rows if r['estimatedDecisionAgeMs'] is not None]
            variants[name_variant] = dict(counts=dict(counts), serviceWithin250Ms=sum(r['serviceMs'] <= 250 for r in rows),
                                          serviceP95Ms=float(np.percentile([r['serviceMs'] for r in rows], 95)),
                                          decisionAgeSamples=len(ages),
                                          estimatedDecisionAgeP95Ms=float(np.percentile(ages, 95)) if ages else None,
                                          accurateWithinEstimated250Ms=sum(
                                              label(r) == 'accurate' and r['estimatedDecisionAgeMs'] is not None
                                              and r['estimatedDecisionAgeMs'] <= 250 for r in rows))
        report[name] = dict(receipts=receipts, distinctAvailable=len(selected), observations=observations,
                            variants=variants)
        if sequence_policy:
            corridor = trace_step_scale(solver.lengths) * 5
            report[name]['sequenceAdmission'] = {
                policy: _sequence_admission(sequence_samples, solver, np, corridor, alternate=alternate,
                                            negative=name.startswith('negative-'))
                for policy, alternate in [('raw', False), ('raw75AfterLoss', True)]
            }
    return dict(schema='sphere-browser-faggio-photometric-replay-v1', reportOnly=True, captureSha256=common[0],
                mapSha256=common[1], descriptorRatio=common[2], alignment=alignment[2], xyBudgetMapUnits=5,
                alignmentSourceSeconds=alignment_window,
                yawBudgetDegrees=10, cvThreads=cv.getNumThreads(), opencv=cv.__version__, candidateLimit=candidates,
                scope='Single-frame descriptor proposals on the original map, without temporal confirmation or control',
                decisionAgeEstimate='Replay service time plus archived frame-to-decision time minus archived localization',
                sequenceScope=('Three fresh distinct frames with corridor and motion admission; cold descriptor proposals, '
                               'archived frame cadence, one compute slot and no LK or control' if sequence_policy else None),
                groups=report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--group', action='append', nargs=4, metavar=('NAME', 'RUN', 'START', 'END'), required=True,
                        help='group interval in elapsed seconds, repeat a name to pool distinct RGB from intervals')
    parser.add_argument('--limit', type=int, default=24)
    parser.add_argument('--candidates', type=int, choices=range(3, 9), default=8,
                        help='maximum reference neighborhoods per single-frame search')
    profiles = parser.add_mutually_exclusive_group()
    profiles.add_argument('--fast-profiles', action='store_true',
                          help='compare smaller images and restricted query matching at two OpenCV threads')
    profiles.add_argument('--sequence-policy', action='store_true',
                          help='apply three-frame admission and estimated age on contiguous archived intervals')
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
    write_json(args.output, replay(groups, args.limit, args.alignment_window, candidates=args.candidates,
                                  fast_profiles=args.fast_profiles, sequence_policy=args.sequence_policy))


if __name__ == '__main__':
    main()

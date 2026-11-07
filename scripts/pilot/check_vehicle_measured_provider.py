"""Process-local vehicle HTTP experiment with measured candidates, never pose injection."""
from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from dataclasses import dataclass
from numbers import Integral
from pathlib import Path
from types import MappingProxyType
from unittest.mock import patch

from motor_worker import route_confirmation
from motor_worker.route_reference_lk import MAX_PER_VIEW, SIZE, ReferenceLKLocalizer
from scripts.pilot import check_vehicle_http_replay
from scripts.pilot.check_route_full_replay import file_sha


@dataclass(frozen=True)
class Measurements:
    # Row offsets address verified reference-lk.npz arrays, not point IDs.
    rows: object
    pixels: object
    stage: str = 'cold'


@dataclass(frozen=True)
class Frame:
    gray: object
    rgb_sha256: str
    receiver_sequence: int
    received_at: float


@dataclass(frozen=True)
class Anchor:
    frame: Frame
    inliers: Measurements


def rows_for_native_matches(bank, matches, *, stage='cold'):
    """Adapt nativeId -> (world, measured pixel) without trusting supplied world."""
    import numpy as np

    native_ids, first = np.unique(bank['native_ids'], return_index=True)
    keys = list(matches)
    maximum = np.iinfo(native_ids.dtype).max
    if any(not isinstance(key, Integral) or isinstance(key, bool) or not 0 < key <= maximum for key in keys):
        raise ValueError('vehicle_measured_provider_native_id')
    ids = np.asarray(keys, dtype=native_ids.dtype)
    at = np.searchsorted(native_ids, ids)
    if (at >= len(native_ids)).any() or (native_ids[at] != ids).any():
        raise ValueError('vehicle_measured_provider_native_id_not_cached')
    pixels = np.asarray([measurement[1] for measurement in matches.values()], dtype=np.float64).reshape(-1, 2)
    return Measurements(first[at], pixels, stage)


def measured_lk_provider(bank, *, propagate=False):
    """Measure forward/backward LK on native references and optional past inliers."""
    import cv2 as cv
    import numpy as np

    mask = bank['mask']
    tiny_mask = cv.resize(mask, (64, 36), interpolation=cv.INTER_AREA).reshape(-1) > 250

    def thumbnail(gray):
        values = cv.resize(gray, (64, 36), interpolation=cv.INTER_AREA).reshape(-1)[tiny_mask].astype(np.float32)
        return (values - values.mean()) / max(float(values.std()), 1e-3)

    thumbs = np.asarray([thumbnail(gray) for gray in bank['grays']])
    options = dict(winSize=(21, 21), maxLevel=3,
                   criteria=(cv.TERM_CRITERIA_EPS | cv.TERM_CRITERIA_COUNT, 30, .01))

    def match(old_gray, new_gray, rows, pixels, stage):
        if len(rows) < 24:
            return None
        old = pixels.astype(np.float32).reshape(-1, 1, 2)
        forward, status, error = cv.calcOpticalFlowPyrLK(old_gray, new_gray, old, None, **options)
        if forward is None or status is None or error is None:
            return None
        backward, back_status, _ = cv.calcOpticalFlowPyrLK(new_gray, old_gray, forward, None, **options)
        if backward is None or back_status is None:
            return None
        delta = np.linalg.norm(backward.reshape(-1, 2) - old.reshape(-1, 2), axis=1)
        keep = ((status.ravel() == 1) & (back_status.ravel() == 1) & (delta <= 1)
                & (error.ravel() <= 12) & np.isfinite(error.ravel()))
        return Measurements(rows[keep], forward.reshape(-1, 2)[keep], stage)

    def candidates(frame, anchor):
        if propagate and anchor is not None:
            propagated = match(anchor.frame.gray, frame.gray, anchor.inliers.rows, anchor.inliers.pixels, 'propagated')
            if propagated is not None:
                yield propagated
        distances = np.mean((thumbs - thumbnail(frame.gray)) ** 2, axis=1)
        for index in np.argsort(distances, kind='stable')[:3]:
            start, end = map(int, bank['offsets'][index:index + 2])
            candidate = match(bank['grays'][index], frame.gray, np.arange(start, end), bank['pixels'][start:end], 'cold')
            if candidate is not None:
                yield candidate

    return candidates


def experiment_tracker(provider_factory, *, cache_sha, geometry_sha, invocations, on_winner=None):
    class MeasuredSolve(ReferenceLKLocalizer):
        def __init__(self, route, **kwargs):
            if route.cache_sha256 != cache_sha or route.source_geometry_sha256 != geometry_sha:
                raise ValueError('vehicle_measured_provider_route_binding')
            super().__init__(route, **kwargs)
            bank = {}
            for name in ('mask', 'grays', 'offsets', 'pixels', 'native_ids'):
                bank[name] = self._cache.arrays[name].view()
                bank[name].setflags(write=False)
            self.provider = provider_factory(MappingProxyType(bank))
            self.anchor = self.current = None

        def _solve(self, *_unused):
            np = self.np
            began = time.perf_counter()
            gray = self._gray.copy()
            gray.setflags(write=False)
            frame = Frame(gray, self.last_source_sha, self.last_sequence, self.last_received)
            anchor = self.anchor
            self.current = None
            if anchor is not None and not 0 < frame.received_at - anchor.frame.received_at <= .5:
                anchor = None
            invocation = dict(sequence=frame.receiver_sequence, rgbSha256=frame.rgb_sha256, candidates=[], winner=None)
            invocations.append(invocation)
            proposals, inliers, retained = [], {}, []
            arrays = self._cache.arrays
            for index, candidate in enumerate(self.provider(frame, anchor)):
                if (index >= 8 or type(candidate) is not Measurements
                        or candidate.stage not in {'cold', 'propagated'}
                        or candidate.stage == 'propagated' and anchor is None):
                    raise ValueError('vehicle_measured_provider_candidate_contract')
                rows, pixels = np.asarray(candidate.rows), np.asarray(candidate.pixels)
                if (rows.ndim != 1 or rows.dtype.kind not in 'iu' or len(rows) > MAX_PER_VIEW
                        or pixels.shape != (len(rows), 2) or pixels.dtype.kind not in 'fiu'
                        or (rows >= len(arrays['xyz'])).any() or (rows < 0).any()):
                    raise ValueError('vehicle_measured_provider_rows')
                if len(np.unique(arrays['native_ids'][rows])) != len(rows):
                    raise ValueError('vehicle_measured_provider_duplicate_landmark')
                inside = np.isfinite(pixels).all(axis=1) & (pixels >= 0).all(axis=1) & (pixels < SIZE).all(axis=1)
                rows, pixels = rows[inside], pixels[inside].astype(np.float64)
                xy = np.minimum(np.rint(pixels).astype(int), np.array(SIZE) - 1)
                visible = self.mask[xy[:, 1], xy[:, 0]] == 255
                rows, pixels = rows[visible], pixels[visible]
                retained.append(len(rows))
                diagnostic = dict(stage=candidate.stage, pairs=len(rows), verifiedInliers=0)
                invocation['candidates'].append(diagnostic)
                if len(rows) < 24:
                    continue
                verified = self._verify_correspondences(arrays['xyz'][rows], pixels)
                if verified is None:
                    continue
                proposal = verified[:4]
                keep = verified[4]
                measured_rows, measured_pixels = rows[keep], pixels[keep]
                measured_rows.setflags(write=False)
                measured_pixels.setflags(write=False)
                diagnostic['verifiedInliers'] = verified[2]
                proposals.append(proposal)
                inliers[id(proposal)] = (index, Measurements(measured_rows, measured_pixels, candidate.stage))
            self.last_diagnostic.update(method='measured_reference_lk', flowRetainedByCandidate=retained,
                                        verifiedCandidateCount=len(proposals),
                                        candidateMatchPnPMs=(time.perf_counter() - began) * 1000)
            winner = self._rank_proposals(proposals) if proposals else None
            if winner is not None:
                candidate_index, measured = inliers[id(winner)]
                invocation['winner'] = measured.stage
                self.current = Anchor(frame, measured)
                if on_winner is not None:
                    on_winner(self.current, candidate_index)
            return winner

    class ExperimentalTracker(route_confirmation._BoundedConfirmationMixin, MeasuredSolve):
        verification_policy = route_confirmation.ReferenceLKConfirmationLocalizer.verification_policy + ':offline_measured_provider_v1'

        def observe(self, frame, **kwargs):
            self.current = None
            pose = super().observe(frame, **kwargs)
            # Only the production-confirmed pose can advance the optical-flow anchor.
            if pose.state == 'localized' and self.current is not None:
                self.anchor = self.current
            elif pose.reason not in route_confirmation.SOFT_VISUAL_MISSES:
                self.anchor = None
            self.current = None
            return pose

    return ExperimentalTracker


def run(job, output, *, expected_route_sha, expected_geometry_sha, provider_factory,
        provider_source=None, provider_variant=None, **replay_options):
    job = Path(job).resolve(strict=True)
    output = Path(output).resolve()
    pilot = Path.cwd().resolve() / '.local-pilot'
    if (job.parent != pilot / 'reconstruction-jobs' or replay_options.get('observer') is not None
            or provider_variant not in (None, 'lk', 'epipolar', 'epipolar-exact-local')):
        raise ValueError('vehicle_measured_provider_scope')
    active = job / 'navigation/active.json'
    folder = active.parent / json.loads(active.read_bytes())['id']
    receipt = json.loads((folder / 'receipt.json').read_bytes())
    expected = {'sha256': expected_route_sha, 'geometry_sha256': expected_geometry_sha}
    if any(receipt[key] != value for key, value in expected.items()) or file_sha(folder / 'route.json') != expected_route_sha:
        raise ValueError('vehicle_measured_provider_receipt_binding')
    invocations = []
    tracker = experiment_tracker(provider_factory, cache_sha=receipt['cache_sha256'],
                                 geometry_sha=expected_geometry_sha, invocations=invocations)
    # This process owns only the copied replay fixture and an ephemeral loopback
    # server. The product imports the ordinary tracker when launched separately.
    if output.exists():
        raise FileExistsError(output)
    provider_sha = file_sha(provider_source) if provider_source is not None else None
    with patch.object(route_confirmation, 'ReferenceLKConfirmationLocalizer', tracker):
        replay = check_vehicle_http_replay.run(job, output / 'replay', **replay_options)
    if not invocations or any('offline_measured_provider_v1' not in row['verificationPolicy'] for row in replay['samples']):
        raise RuntimeError('vehicle_measured_provider_not_exercised')
    by_sequence = {row['sequence']: row for row in replay['samples']}
    if any(by_sequence[call['sequence']]['pose']['source_rgb_sha256'] != call['rgbSha256'] for call in invocations):
        raise RuntimeError('vehicle_measured_provider_observation_binding')
    if replay['source']['geometry_sha256'] != expected_geometry_sha or file_sha(folder / 'route.json') != expected_route_sha:
        raise RuntimeError('vehicle_measured_provider_source_changed')
    if provider_sha is not None and file_sha(provider_source) != provider_sha:
        raise RuntimeError('vehicle_measured_provider_code_changed')
    report = dict(schema='sphere-vehicle-measured-provider-v1', physicalActions=0, liveServiceUsed=False,
                  precomputedPosesUsed=False, experimental=True, fixtureReplay='replay/result.json',
                  adapterSha256=file_sha(Path(__file__)),
                  routeSha256=expected_route_sha, cacheSha256=receipt['cache_sha256'], geometrySha256=expected_geometry_sha,
                  invocations=len(invocations), observations=replay['observations'], poseCounts=replay['poseCounts'],
                  winnerStages=dict(Counter(call['winner'] or 'none' for call in invocations)),
                  localizedWinnerStages=dict(Counter(call['winner'] for call in invocations
                      if by_sequence[call['sequence']]['pose']['state'] == 'localized')),
                  sourceTimelyLocalized=replay['sourceTimelyLocalized'], planReasons=replay['planReasons'])
    if provider_sha is not None:
        report['providerSha256'] = provider_sha
    if provider_variant is not None:
        report['providerVariant'] = provider_variant
    (output / 'result.json').write_text(json.dumps(dict(report, measuredFrames=invocations), indent=2) + '\n',
                                       encoding='utf-8')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--job', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--expected-route-sha', required=True)
    parser.add_argument('--expected-geometry-sha', required=True)
    parser.add_argument('--holdout', type=Path)
    parser.add_argument('--browser-tape', nargs=2, type=Path)
    parser.add_argument('--browser-tape-segment', action='append', type=Path, dest='browser_segments', default=[])
    parser.add_argument('--from-seconds', type=float, default=0)
    parser.add_argument('--max-seconds', type=float, default=5)
    parser.add_argument('--cadence-hz', type=int, choices=(5, 10, 15), default=10)
    parser.add_argument('--speed-mode', choices=('visual_tempo_live_hud', 'recorded_hud'), default='visual_tempo_live_hud')
    parser.add_argument('--max-speed-kmh', type=int, default=5)
    parser.add_argument('--provider', choices=('lk', 'epipolar', 'epipolar-exact-local'), default='lk')
    parser.add_argument('--propagate', action='store_true')
    options = vars(parser.parse_args())
    propagate = options.pop('propagate')
    provider = options.pop('provider')
    if provider in ('epipolar', 'epipolar-exact-local'):
        if propagate:
            parser.error('--propagate requires --provider lk')
        from scripts.pilot.route_cpu_runtime import initialize_route_cpu_runtime
        initialize_route_cpu_runtime()
        from scripts.pilot import route_epipolar_proposals

        def factory(bank):
            proposals = route_epipolar_proposals.EpipolarProposals(bank, exact_local=provider == 'epipolar-exact-local')

            def provide(frame, _anchor):
                for rows, pixels in proposals.measure(frame.gray):
                    yield Measurements(rows, pixels)

            return provide

        options['provider_source'] = Path(route_epipolar_proposals.__file__)
    else:
        def factory(bank):
            return measured_lk_provider(bank, propagate=propagate)

    print(json.dumps(run(**options, provider_factory=factory, provider_variant=provider, start_mode='recognized_route')))

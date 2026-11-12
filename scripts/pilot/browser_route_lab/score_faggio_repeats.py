"""Compare completed browser Faggio repeats against one recorded teacher path."""

import argparse
import hashlib
import json
import math
from collections import Counter
from pathlib import Path

import numpy as np

from scripts.pilot.atomic_json import write_json
from scripts.pilot.browser_route_lab.audit_control_timeline import gate
from scripts.pilot.browser_route_lab.capture_world import read_share

SUCCESS = 'vehicle_camera_trace_end_confirmed'
PROGRESS_TARGET = .95
STEERING_DEAD_BAND = .05
MAX_CONTIGUOUS_SECONDS = .25
STRAIGHT_HALF_SPAN = 12.
STRAIGHT_MAX_YAW_DEGREES = 12.
FIXED_RUN_FIELDS = (
    'labCheckpoint', 'referenceEndSeconds', 'referenceDurationSeconds', 'secondsLimit',
    'visualPaceLimit', 'speedCapKmh', 'observationHz', 'refreshHeadroom', 'referenceSpeedSha256',
    'referenceSpeedFilter', 'controlInputs', 'localizationPolicy', 'descriptorMatchRatio',
    'minimumFlowInliers', 'descriptorRefreshSeconds', 'refreshWeakFlow', 'rescueSpatialSupport',
    'referenceNeighborhood', 'referenceTemporal', 'referenceRefreshSeconds', 'boundedReferenceRefresh',
    'twoFrameReferenceRefresh', 'replenishReferenceAnchors', 'stationaryAcquisition',
    'startupReferenceAmbiguityCheck', 'referenceDistinctSupport', 'referenceLossContext',
    'referenceRecoveryJobs', 'retryPrimaryAfterNativeLoss', 'warmPrimaryAtHandoff',
    'constrainPoseCandidates', 'terminalBrakeInput', 'pursuitLookaheadSeconds',
    'nativeSteeringGain', 'maxForwardCoastSeconds', 'preferEarlyOverlap', 'cameraProbeAfterReference',
)


def file_sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def number(value):
    return type(value) in {int, float} and math.isfinite(value)


def point(value):
    return isinstance(value, (list, tuple)) and len(value) >= 2 and all(map(number, value[:2]))


def distribution(values):
    values = [value for value in values if number(value)]
    quantiles = np.percentile(values, [50, 95]).tolist() if values else [None, None]
    return dict(samples=len(values), median=quantiles[0], p95=quantiles[1], max=max(values, default=None))


class TeacherPath:
    def __init__(self, directory):
        self.directory = directory.resolve()
        raw = (self.directory / 'capture.json').read_bytes()
        receipt = json.loads(raw)
        self.sha256 = hashlib.sha256(raw).hexdigest()
        self.video_sha256 = file_sha(self.directory / 'video.h264')
        if self.video_sha256 != receipt.get('videoSha256'):
            raise ValueError('Teacher video SHA-256 differs from capture.json')
        self.conditions = receipt.get('conditions') or {}
        frames = receipt['frames']
        self.duration = frames[-1]['timestampUs'] / 1_000_000
        shares = [read_share(frame['shareUrl']) for frame in frames]
        if any(not share or not point(share['at']) for share in shares):
            raise ValueError('Teacher capture requires a valid map position for every recorded frame')
        xy = np.array([share['at'][:2] for share in shares], dtype=float)
        keep = np.r_[True, np.any(np.diff(xy, axis=0) != 0., axis=1)]
        self.xy = xy[keep]
        if len(self.xy) < 2:
            raise ValueError('Teacher capture does not describe a moving route')
        self.edges = np.diff(self.xy, axis=0)
        self.lengths = np.linalg.norm(self.edges, axis=1)
        self.arc = np.r_[0., np.cumsum(self.lengths)]

    def project(self, rows):
        """Return independent nearest-polyline distances and arc positions, in map units."""
        result = {}
        valid = [(index, row['at'][:2]) for index, row in enumerate(rows) if point(row.get('at'))]
        lengths2 = self.lengths ** 2
        for start in range(0, len(valid), 128):
            batch = valid[start:start + 128]
            delta = np.array([position for _, position in batch])[:, None, :] - self.xy[:-1]
            fraction = np.clip((delta * self.edges).sum(axis=2) / lengths2, 0., 1.)
            error = np.linalg.norm(delta - fraction[:, :, None] * self.edges, axis=2)
            for index, (row, _) in enumerate(batch):
                nearest = int(error[index].argmin())
                result[row] = (float(error[index, nearest]),
                               float(self.arc[nearest] + fraction[index, nearest] * self.lengths[nearest]))
        return result

    def straight(self, position):
        span = STRAIGHT_HALF_SPAN
        if not span <= position <= self.arc[-1] - span:
            return False
        samples = [position - span, position, position + span]
        before, middle, after = np.column_stack([np.interp(samples, self.arc, axis) for axis in self.xy.T])
        left, right = middle - before, after - middle
        # Reject hairpins and strongly irregular or quantized short chords.
        if min(np.linalg.norm(left), np.linalg.norm(right)) < .8 * span:
            return False
        cross = left[0] * right[1] - left[1] * right[0]
        return abs(math.degrees(math.atan2(cross, left @ right))) <= STRAIGHT_MAX_YAW_DEGREES


def qualified(row):
    analog = (row.get('browserAcknowledgement') or {}).get('analog') or {}
    return (number(row.get('sourceAgeMs')) and gate(row) is None and not row.get('rejectedLate')
            and not row.get('vehicleLost') and analog.get('blockedBy') is None
            and analog.get('pointerLocked', True))


def pose_losses(rows, first_motion):
    episodes = []
    first_unknown = None
    confirmed = False
    for index, row in enumerate(rows):
        state = row['pose']['state']
        confirmed |= state == 'localized'
        if first_motion is None or index < first_motion or not confirmed:
            continue
        if state == 'unknown':
            if first_unknown is None:
                first_unknown = index
        elif first_unknown is not None:
            episodes.append((first_unknown, index, False))
            first_unknown = None
    if first_unknown is not None:
        episodes.append((first_unknown, len(rows) - 1, True))
    measured = [dict(startSeconds=rows[start]['seconds'], endSeconds=rows[end]['seconds'],
                     durationSeconds=rows[end]['seconds'] - rows[start]['seconds'], rightCensored=censored,
                     unknownObservations=end - start + int(censored))
                for start, end, censored in episodes]
    durations = [episode['durationSeconds'] for episode in measured]
    return dict(count=len(measured), totalObservedSeconds=sum(durations), durationSeconds=distribution(durations),
                episodes=measured)


def pedal_metrics(rows, events):
    samples = []
    for row in rows:
        value = row.get('appliedAnalogPedal')
        if not number(value):
            value = (row.get('preDecisionInput') or {}).get('pedalFeedback')
        state = None
        if number(value):
            state = 'gas' if value >= .09 else 'brake' if value <= -.09 else 'neutral'
        samples.append(state)
    transitions = Counter(f'{old}_to_{new}' for old, new in zip(samples, samples[1:])
                          if old is not None and new is not None and old != new)
    keys = Counter(f"{event['key']}:{event['action']}" for event in events
                   if event.get('key') in {'KeyW', 'KeyS', 'Space'} and event.get('action') in {'up', 'down'})
    return dict(analogSampleCount=sum(value is not None for value in samples),
                analogStateSamplesByType=dict(Counter(value for value in samples if value is not None)),
                analogTransitions=sum(transitions.values()), analogTransitionsByType=dict(transitions),
                keyboardEventCount=sum(keys.values()), keyboardEventsByType=dict(keys))


def steering_value(row):
    analog = (row.get('browserAcknowledgement') or {}).get('analog') or {}
    axis = analog.get('latchedSteeringAxis')
    if number(axis):
        return math.copysign(max(0., abs(axis) - .16) / .84, axis), 'browser_analog_ack'
    if number(row.get('requestedAnalogSteering')):
        return row['requestedAnalogSteering'], 'requested_analog_legacy'
    keys = row.get('keys')
    if isinstance(keys, list):
        return int('KeyD' in keys) - int('KeyA' in keys), 'browser_keyboard_snapshot'
    return None, None


def steering_metrics(rows, selected):
    sources = Counter()
    previous = last_signed = None
    deltas = []
    reversals = 0
    duration = 0.
    for index, row in enumerate(rows):
        value, source = steering_value(row) if index in selected else (None, None)
        if value is None:
            previous = last_signed = None
            continue
        sources[source] += 1
        now = row['seconds']
        interval = None if previous is None else now - previous[0]
        if interval is not None and 0. < interval <= MAX_CONTIGUOUS_SECONDS and source == previous[2]:
            deltas.append(abs(value - previous[1]))
            duration += interval
        else:
            last_signed = None
        if abs(value) >= STEERING_DEAD_BAND:
            if last_signed and now - last_signed[0] <= .5 and value * last_signed[1] < 0.:
                reversals += 1
            last_signed = (now, value)
        previous = (now, value, source)
    return dict(samples=sum(sources.values()), samplesBySource=dict(sources), contiguousSeconds=duration,
                reversals=reversals, reversalsPerMinute=60. * reversals / duration if duration else None,
                absoluteSampleDelta=distribution(deltas), totalVariationPerSecond=sum(deltas) / duration if duration else None)


def scene_signature(scene):
    return {key: scene.get(key) for key in ('policy', 'requested', 'client', 'originalSha256',
                                           'patchedSha256', 'cameraGeometryModified', 'physicsModified',
                                           'renderCameraBinding', 'actualStart')} | {
        'actualEnd': scene.get('actualFinish', scene.get('actualEnd')),
    }


def capture_binding(run, teacher):
    recorded = run.get('referenceCaptureSha256')
    if recorded:
        return recorded, 'recorded_hash'
    reference = run.get('reference')
    if reference:
        path = Path(reference) / 'capture.json'
        if path.is_file():
            digest = teacher.sha256 if path.resolve() == teacher.directory / 'capture.json' else file_sha(path)
            return digest, 'legacy_path_rehashed_at_analysis'
    return None, 'unavailable'


def run_summary(run, teacher):
    if (run.get('schema') != 'sphere-browser-faggio-closed-loop-v1'
            or run.get('completeEvidence') is not True or run.get('phase') in {'setup', 'running'}):
        raise ValueError('Expected a completed browser Faggio run receipt')
    rows = run['observations']
    if any(right['seconds'] <= left['seconds'] or right['sequence'] <= left['sequence']
           for left, right in zip(rows, rows[1:])):
        raise ValueError('Run observations must be in time and sequence order')

    first_position = next((row['at'][:2] for row in rows if point(row.get('at'))), None)
    first_motion = next((index for index, row in enumerate(rows) if point(row.get('at'))
                         and math.dist(first_position, row['at'][:2]) >= 2.), None)
    admitted = {index for index, row in enumerate(rows) if qualified(row)}
    motion_indices = set() if first_motion is None else set(range(first_motion, len(rows)))
    qualified_motion = admitted & motion_indices
    capture_sha, binding = capture_binding(run, teacher)
    reference_unchanged = run.get('referenceUnchanged')
    independent = (capture_sha == teacher.sha256 and reference_unchanged is not False
                   and run.get('coordinatesUsedForControl') is False)
    projected = teacher.project(rows) if independent else {}
    geometric_target = next((index for index, (_, arc) in projected.items()
                             if index in motion_indices and arc >= PROGRESS_TARGET * teacher.arc[-1]), None)
    straight = {index for index in qualified_motion & projected.keys() if teacher.straight(projected[index][1])}
    ref_seconds = [row['referenceSeconds'] for row in rows if number(row.get('referenceSeconds'))]
    ref_fractions = [row['referenceProgressFraction'] for row in rows if number(row.get('referenceProgressFraction'))]
    health = [row['health'] for row in rows if number(row.get('health'))]
    last_position = next((row['at'][:2] for row in reversed(rows) if point(row.get('at'))), None)
    source_maps = run.get('windowMaps') or [{'sourceHashes': run.get('sourceHashes'),
                                            'sourceUnchanged': run.get('sourceUnchanged')}]
    conditions = scene_signature(run.get('conditions') or {})
    teacher_scene = scene_signature(teacher.conditions)
    scene_checks = ('requested', 'originalSha256', 'actualStart', 'actualEnd')
    settings = {key: run.get(key) for key in FIXED_RUN_FIELDS}
    policies = {key: run.get(key) for key in ('steeringPolicy', 'pedalPolicy', 'smoothVisualDrive',
                                             'corridorCorrection', 'recordedHeadingPreview')}
    policies['straightVisualPace'] = run.get('straightVisualPace', False)
    report = dict(
        phase=run['phase'], failure=run.get('failure'), terminalSuccess=bool(rows) and run['phase'] == SUCCESS,
        observations=len(rows), qualifiedObservations=len(admitted),
        durationSeconds=rows[-1]['seconds'] if rows else None,
        firstObservedMotionSeconds=rows[first_motion]['seconds'] if first_motion is not None else None,
        health=dict(samples=len(health), first=health[0] if health else None, minimum=min(health, default=None),
                    last=health[-1] if health else None, dropped=any(value < health[0] for value in health)),
        reference=dict(maxSeconds=max(ref_seconds, default=None), maxFraction=max(ref_fractions, default=None),
                       timeTo95Seconds=next((row['seconds'] for row in rows
                                            if (row.get('referenceProgressFraction') or 0.) >= PROGRESS_TARGET), None),
                       handoffs=len(run.get('handoffs', [])), windows=len(source_maps)),
        frameAgeMs=distribution(row.get('sourceAgeMs') for row in rows),
        poseStates=dict(Counter(row['pose']['state'] for row in rows)), poseLoss=pose_losses(rows, first_motion),
        path=dict(independent=independent,
                  endpointErrorMapUnits=math.dist(last_position, teacher.xy[-1]) if independent and last_position else None,
                  afterMotionDeviationMapUnits=distribution(projected[index][0] for index in motion_indices & projected.keys()),
                  qualifiedDeviationMapUnits=distribution(projected[index][0] for index in qualified_motion & projected.keys()),
                  through95DeviationMapUnits=distribution(projected[index][0] for index in motion_indices & projected.keys()
                                                         if geometric_target is None or index <= geometric_target),
                  timeTo95Seconds=rows[geometric_target]['seconds'] if geometric_target is not None else None),
        pedals=pedal_metrics(rows, run.get('inputs', [])),
        steering=dict(qualified=steering_metrics(rows, qualified_motion),
                      teacherStraight=steering_metrics(rows, straight)),
        provenance=dict(teacherCaptureSha256=capture_sha, teacherCaptureBinding=binding,
                        teacherCaptureMatches=capture_sha == teacher.sha256,
                        referenceUnchanged=reference_unchanged,
                        teacherSceneMatches=all(conditions[key] is not None and conditions[key] == teacher_scene[key]
                                                for key in scene_checks),
                        conditions=conditions, fixedSettings=settings, controlPolicies=policies,
                        coordinatesUsedForControl=run.get('coordinatesUsedForControl'),
                        videoOnly=(run.get('controlInputs') or {}).get('videoOnly'),
                        sourceUnchanged=run.get('sourceUnchanged'), runtimeUnchanged=run.get('runtimeUnchanged'),
                        windowSourceHashes=[source['sourceHashes'] for source in source_maps],
                        windowsUnchanged=all(source.get('sourceUnchanged') is True for source in source_maps),
                        runtimeHashes=run.get('runtimeHashes') or {}),
    )
    return report


def verified_inputs(proof):
    return (proof['referenceUnchanged'] is not False
            and all(proof[key] is True for key in ('teacherCaptureMatches', 'teacherSceneMatches',
                                                   'sourceUnchanged', 'runtimeUnchanged', 'windowsUnchanged')))


def compare(runs):
    anchor = runs[0]['provenance']
    for run in runs:
        proof = run['provenance']
        fixed_differences = [key for key in ('conditions', 'windowSourceHashes') if proof[key] != anchor[key]]
        fixed_differences.extend(f'fixedSettings.{key}' for key in FIXED_RUN_FIELDS
                                 if proof['fixedSettings'][key] != anchor['fixedSettings'][key])
        runtime_keys = anchor['runtimeHashes'].keys() | proof['runtimeHashes'].keys()
        same_capture = proof['teacherCaptureMatches'] and anchor['teacherCaptureMatches']
        inputs_verified = verified_inputs(anchor) and verified_inputs(proof)
        run['comparison'] = dict(
            sameFixedConditions=not fixed_differences, fixedDifferences=fixed_differences,
            sameTeacherCapture=same_capture, unchangedInputsVerified=inputs_verified,
            fixedConditionComparisonQualified=not fixed_differences and inputs_verified,
            runtimeHashDifferences=sorted(key for key in runtime_keys
                                          if proof['runtimeHashes'].get(key) != anchor['runtimeHashes'].get(key)),
            controlPolicyDifferences=[key for key, value in proof['controlPolicies'].items()
                                      if value != anchor['controlPolicies'].get(key)],
        )


def aggregate(runs):
    """Summarize the repeat cohort using one value per run for distributions."""
    proofs = [run['provenance'] for run in runs]
    anchor = proofs[0]
    same_maps = (all(anchor['windowSourceHashes'])
                 and all(proof['windowSourceHashes'] == anchor['windowSourceHashes'] for proof in proofs))
    same_controller = all(proof['fixedSettings'] == anchor['fixedSettings']
                          and proof['controlPolicies'] == anchor['controlPolicies'] for proof in proofs)
    same_runtime = (bool(anchor['runtimeHashes'])
                    and all(proof['runtimeHashes'] == anchor['runtimeHashes'] for proof in proofs))
    same_scene = all(proof['conditions'] == anchor['conditions'] for proof in proofs)
    distinct = len({run['receiptSha256'] for run in runs}) == len(runs)
    inputs_verified = all(map(verified_inputs, proofs))

    pedal_states, pedal_transitions, keyboard_events = Counter(), Counter(), Counter()
    for run in runs:
        pedal_states.update(run['pedals']['analogStateSamplesByType'])
        pedal_transitions.update(run['pedals']['analogTransitionsByType'])
        keyboard_events.update(run['pedals']['keyboardEventsByType'])

    successes = sum(run['terminalSuccess'] for run in runs)
    return dict(
        runCount=len(runs), terminalSuccessCount=successes, terminalSuccessRate=successes / len(runs),
        geometricTimeTo95Seconds=distribution(run['path']['timeTo95Seconds'] for run in runs),
        poseLoss=dict(
            episodes=sum(run['poseLoss']['count'] for run in runs),
            rightCensoredEpisodes=sum(episode['rightCensored'] for run in runs for episode in run['poseLoss']['episodes']),
            totalObservedSeconds=sum(run['poseLoss']['totalObservedSeconds'] for run in runs),
            maxOutageSecondsPerRun=distribution(
                run['poseLoss']['durationSeconds']['max'] or 0. for run in runs
                if run['firstObservedMotionSeconds'] is not None and run['poseStates'].get('localized')),
        ),
        qualifiedPathDeviationP95MapUnitsPerRun=distribution(
            run['path']['qualifiedDeviationMapUnits']['p95'] for run in runs),
        endpointErrorMapUnitsPerRun=distribution(run['path']['endpointErrorMapUnits'] for run in runs),
        pedals=dict(analogStateSamplesByType=dict(pedal_states), analogTransitionsByType=dict(pedal_transitions),
                    analogTransitions=sum(pedal_transitions.values()), keyboardEventsByType=dict(keyboard_events)),
        steering=dict(
            qualifiedVariationPerSecondPerRun=distribution(run['steering']['qualified']['totalVariationPerSecond']
                                                           for run in runs),
            teacherStraightVariationPerSecondPerRun=distribution(
                run['steering']['teacherStraight']['totalVariationPerSecond'] for run in runs),
        ),
        provenance=dict(clean=all((distinct, same_maps, same_controller, same_runtime, same_scene, inputs_verified)),
                        distinctRunReceipts=distinct, sameOrderedMaps=same_maps, sameController=same_controller,
                        sameRuntime=same_runtime, sameScene=same_scene, unchangedInputsVerified=inputs_verified),
    )


def score(teacher_directory, run_paths, *, baseline=None):
    teacher = TeacherPath(teacher_directory)
    paths = list(run_paths)
    if not paths:
        raise ValueError('Supply at least one repeat run')
    summaries = []
    for path in ([baseline] if baseline is not None else []) + paths:
        path = (path / 'progress.json' if path.is_dir() else path).resolve()
        raw = path.read_bytes()
        report = run_summary(json.loads(raw), teacher)
        report.update(receipt=str(path), receiptSha256=hashlib.sha256(raw).hexdigest())
        del raw
        summaries.append(report)
    compare(summaries)
    return dict(
        schema='sphere-browser-faggio-repeat-metrics-v1', baseline=summaries[0]['receipt'],
        cohort=aggregate(summaries[1:] if baseline is not None else summaries),
        teacher=dict(capture=str(teacher.directory / 'capture.json'), captureSha256=teacher.sha256,
                     videoSha256=teacher.video_sha256, videoVerified=True, durationSeconds=teacher.duration,
                     pathLengthMapUnits=float(teacher.arc[-1])),
        methods=dict(
            progressTargetFraction=PROGRESS_TARGET,
            frameAge='Host upper-bound age at decision, including stale observations',
            motion='First rounded post-decision position at least 2 map units from the first valid position',
            poseLoss='Consecutive unknown samples after first motion and first localized pose; '
                     'an episode ending with the receipt has only a lower bound on duration',
            path='Nearest point on the rounded teacher share-URL polyline; self-crossings can alias arc position',
            pedals='Consecutive sampled gamepad feedback states (threshold .09), and emitted keyboard events; '
                   'short analog pulses between samples are unobserved',
            steering='Consecutive qualified moving observations at most .25 seconds apart; sign reversals '
                     'above .05 within .5 seconds; analog browser acknowledgements undo native dead-zone compensation',
            straight=f'Teacher chord yaw at most {STRAIGHT_MAX_YAW_DEGREES:g} degrees over '
                     f'{STRAIGHT_HALF_SPAN:g} map units on each side of nearest arc position',
        ),
        runs=summaries,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--teacher', type=Path, required=True, help='Original capture directory')
    parser.add_argument('--baseline', type=Path, help='Optional baseline run directory or progress.json')
    parser.add_argument('--run', type=Path, required=True, action='append', help='Run directory or progress.json')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('Supply a new output file')
    write_json(args.output, score(args.teacher, args.run, baseline=args.baseline))


if __name__ == '__main__':
    main()

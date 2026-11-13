"""Summarize a finished Faggio receipt without conflating pose, demand and input."""

import argparse
import hashlib
import json
import math
from collections import Counter
from pathlib import Path

from scripts.pilot.atomic_json import write_json


def latency(values):
    ordered = sorted(value for value in values
                     if type(value) in {int, float} and math.isfinite(value) and value >= 0)
    if not ordered:
        return dict(samples=0, p50Ms=None, p95Ms=None, p99Ms=None)

    def nearest_rank(fraction):
        return ordered[math.ceil(fraction * len(ordered)) - 1]

    return dict(samples=len(ordered), p50Ms=nearest_rank(.50),
                p95Ms=nearest_rank(.95), p99Ms=nearest_rank(.99))


def gate(row):
    decision = row.get('controlDecision')
    if decision is not None:
        return 'host_source_age' if decision['blockedBy'] == 'source_age' else decision['blockedBy']
    if not 0 <= row['sourceAgeMs'] < 250:
        return 'host_source_age'
    if row['pose']['state'] != 'localized':
        return 'pose'
    if row['plan']['phase'] != 'following':
        return 'plan'
    if not row['plan']['speedAccepted']:
        return 'speed'
    return None


def handoff_summary(receipt):
    """Explain overlap outcomes using only the facts recorded for each tick."""
    overlaps = receipt.get('mapOverlaps', [])
    successful = {(row['sequence'], row['window']) for row in receipt.get('handoffs', [])}
    transitions = {}
    for row in receipt['observations']:
        incoming = row.get('incomingWindow')
        if not incoming:
            continue
        target = incoming['window']
        overlap = overlaps[target - 1]
        low, high = overlap['firstSharedSeconds'], overlap['lastSharedSeconds']
        outgoing_time, incoming_time = row['referenceSeconds'], incoming['referenceSeconds']
        result = transitions.setdefault(target, Counter())
        result['observations'] += 1
        result['incomingLocalized'] += incoming['state'] == 'localized'
        if (row['sequence'], target) in successful:
            state = 'handoff'
        elif outgoing_time is None or incoming_time is None:
            state = ('neither_localized' if outgoing_time is None and incoming_time is None else
                     'outgoing_not_localized' if outgoing_time is None else 'incoming_not_localized')
        elif not (low <= outgoing_time <= high and low <= incoming_time <= high):
            state = 'outside_shared_interval'
        elif (geometry := incoming.get('geometry')) is not None:
            state = 'geometry_agreed' if geometry['agreed'] else 'geometry_disagreed'
        else:
            state = 'no_recorded_geometric_comparison'
        result[state] += 1
    return {target: dict(counts) for target, counts in transitions.items()}


def signed_recovery_summary(rows):
    """Count affected frames separately from rejected pose proposals."""
    frames_by_reason = Counter()
    proposals_by_reason = Counter()
    confirmations = Counter()
    first = None
    last = None
    affected = 0
    max_ransac = None
    for row in rows:
        diagnostic = row.get('diagnostic') or {}
        confirmation = diagnostic.get('signedRewindConfirmation')
        if confirmation:
            confirmations[confirmation] += 1
        reasons = Counter(item['reason'] for item in diagnostic.get('signedRecoveryRejections', ()))
        if not reasons:
            continue
        affected += 1
        frames_by_reason.update(reasons.keys())
        proposals_by_reason.update(reasons)
        ransac = diagnostic.get('descriptorBestRansacInliers')
        if type(ransac) is int:
            max_ransac = ransac if max_ransac is None else max(max_ransac, ransac)
        last = dict(sequence=row['sequence'], seconds=row['seconds'], window=row['window'],
                    poseState=row['pose']['state'], controlBlockedBy=gate(row),
                    descriptorRansacInliers=ransac, proposalsByReason=dict(reasons))
        if first is None:
            first = last
    return dict(affectedFrames=affected, framesByReason=dict(frames_by_reason),
                proposalsByReason=dict(proposals_by_reason), confirmations=dict(confirmations),
                maxDescriptorRansacInliersOnAffectedFrames=max_ransac, firstFrame=first, lastFrame=last)


def summary(receipt):
    if (receipt.get('schema') != 'sphere-browser-faggio-closed-loop-v1'
            or receipt.get('completeEvidence') is not True):
        raise ValueError('Expected a finished browser run receipt')
    rows = receipt['observations']
    if any(right['sequence'] <= left['sequence'] or right['seconds'] <= left['seconds']
           for left, right in zip(rows, rows[1:])):
        raise ValueError('Drive observations must be in capture and time order')

    by_window = {}
    failures = Counter()
    failure_reasons = Counter()
    admitted = []
    final_loss = None
    for row in rows:
        window = by_window.setdefault(row['window'], dict(observations=0, localized=0, eligible=0))
        window['observations'] += 1
        window['localized'] += row['pose']['state'] == 'localized'
        blocked = gate(row)
        acknowledgement = row.get('browserAcknowledgement', {}).get('analog')
        rejected = (acknowledgement or {}).get('blockedBy')
        if blocked is None and rejected is None and not row.get('rejectedLate', False):
            admitted.append(row)
            window['eligible'] += 1
            final_loss = None
            continue
        stage = blocked or ('vehicle_missing' if rejected == 'vehicle_missing' else 'browser_source_age')
        reason = (row['pose']['reason'] if stage == 'pose' else
                  row['plan']['reason'] if stage in {'plan', 'speed'} else stage)
        failures[stage] += 1
        failure_reasons[reason] += 1
        if admitted and final_loss is None:
            final_loss = dict(sequence=row['sequence'], seconds=row['seconds'], stage=stage, reason=reason)

    timing_rows = [row.get('timing', {}) for row in rows]
    acknowledgements = [row.get('browserAcknowledgement', {}).get('analog') for row in rows]
    source_seconds = [row['referenceSeconds'] for row in admitted if row['referenceSeconds'] is not None]
    final = rows[-1] if rows else None
    video_only = receipt.get('controlInputs', {}).get('videoOnly') is True
    source_unchanged = receipt.get('sourceUnchanged') is True
    runtime_unchanged = receipt.get('runtimeUnchanged') is True
    controller_finish = bool(admitted and final and receipt['phase'] == 'vehicle_camera_trace_end_confirmed')
    return dict(
        schema='sphere-browser-faggio-control-timeline-v1',
        phase=receipt['phase'], observations=len(rows), videoOnly=video_only,
        controllerConfirmedFinish=controller_finish,
        videoOnlyFinishWithUnchangedInputs=controller_finish and video_only and source_unchanged and runtime_unchanged,
        sourceUnchanged=source_unchanged, runtimeUnchanged=runtime_unchanged,
        finalObservedGameKmh=None if final is None else final.get('kmh'),
        lowestObservedVehicleHealth=min((row['health'] for row in rows if row.get('health') is not None), default=None),
        reachedReferenceSeconds=max(source_seconds, default=None),
        routeDurationSeconds=receipt.get('referenceDurationSeconds'),
        finalLossOfAuthority=None if controller_finish else final_loss,
        stageBlocks=dict(failures.most_common()), blockReasons=dict(failure_reasons.most_common()),
        windowObservations=by_window, handoffObservations=handoff_summary(receipt),
        signedRecoveryObservations=signed_recovery_summary(rows),
        telemetryCoverage=dict(
            detailedDecisions=sum(row.get('controlDecision') is not None for row in rows),
            browserAnalogAcknowledgements=sum(value is not None for value in acknowledgements),
        ),
        timing=dict(hostSourceAge=latency(row.get('sourceAgeMs') for row in rows),
                    browserSourceAge=latency((value or {}).get('sourceAgeMs') for value in acknowledgements),
                    frameFetchRpc=latency(value.get('frameFetchRpcMs') for value in timing_rows),
                    jpegDecode=latency(value.get('jpegDecodeMs') for value in timing_rows),
                    browserApplyRpc=latency(value.get('browserApplyRpcMs') for value in timing_rows)),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--receipt', type=Path, required=True)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.output and args.output.exists():
        parser.error('Supply a new output file')
    raw = args.receipt.read_bytes()
    report = summary(json.loads(raw))
    report['receiptSha256'] = hashlib.sha256(raw).hexdigest()
    if args.output:
        write_json(args.output, report)
    else:
        print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()

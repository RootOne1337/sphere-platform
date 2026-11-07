"""Read-only timing analysis of bounded browser route and HTTP replay reports.

Browser intervals use one browser clock. Replay intervals use the scheduled
source timeline and measured source age. Android uptime and browser time are
never subtracted. A native acknowledgement is input application, not world motion.
The source-frame sequence and native-input sequence are different namespaces;
these logs cannot prove frame-to-Android latency by joining their numbers.
"""
from __future__ import annotations

import math
from collections import Counter


def _number(value):
    return type(value) in {int, float} and math.isfinite(value) and value >= 0


def _distribution(values):
    ordered = sorted(values)
    if not ordered:
        return dict(count=0, p50=None, p95=None, maximum=None)

    def percentile(fraction):
        position = (len(ordered) - 1) * fraction
        lower = math.floor(position)
        upper = math.ceil(position)
        return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)

    return dict(count=len(ordered), p50=percentile(.5), p95=percentile(.95), maximum=ordered[-1])


def summarize_reactivity(report):
    """Report observed tails and missing evidence without a readiness verdict."""
    if not isinstance(report, dict):
        raise ValueError('route_reactivity_report')
    observations, native = report.get('observations', []), report.get('nativeInputs', [])
    if (not isinstance(observations, list) or not isinstance(native, list)
            or len(observations) > 18000 or len(native) > 4096
            or any(not isinstance(row, dict) for row in [*observations, *native])):
        raise ValueError('route_reactivity_quota')
    total = report.get('observationCount')
    if total is not None and (type(total) is not int or total < len(observations)):
        raise ValueError('route_reactivity_count')
    # The browser can decimate observations or retain a rolling tail. Never
    # interpret a sparse retained stream as the original acquisition cadence.
    coverage = ('incomplete' if total is not None and total > len(observations)
                else 'complete_by_counter' if total is not None else 'unknown')
    times = [row.get('elapsedMs') for row in observations]
    if any(not _number(value) for value in times) or any(a > b for a, b in zip(times, times[1:])):
        raise ValueError('route_reactivity_observation_clock')
    for row in observations:
        for name in ('ageMs', 'computeMs'):
            if name in row and not _number(row[name]):
                raise ValueError('route_reactivity_observation_clock')
    usable = [row for row in observations if row.get('poseState') == 'localized'
              and row.get('state') == 'following' and _number(row.get('ageMs')) and row['ageMs'] < 250]
    correction_gaps = [b['elapsedMs'] - a['elapsedMs'] for a, b in zip(usable, usable[1:])]

    def input_key(row):
        fields = ('sequence', 'gesture', 'action', 'pointer_id')
        if any(type(row.get(field)) is not int for field in fields):
            return None
        return tuple(row[field] for field in fields)

    submitted, receipts = {}, {}
    for row in native:
        key = input_key(row)
        if key is None or not _number(row.get('at_ms')):
            continue
        target = submitted if row.get('stage') == 'submitted' else receipts if row.get('stage') == 'receipt' else None
        if target is not None:
            target.setdefault(key, []).append(row)
    ack_ms, ambiguous, unmatched, rejected = [], 0, 0, Counter()
    for key, rows in receipts.items():
        starts = submitted.get(key, [])
        if len(rows) != 1 or len(starts) > 1:
            ambiguous += len(rows)
            continue
        row = rows[0]
        if not starts or row['at_ms'] < starts[0]['at_ms']:
            unmatched += 1
            continue
        if row.get('outcome') == 'applied':
            ack_ms.append(row['at_ms'] - starts[0]['at_ms'])
        else:
            rejected[str(row.get('outcome', 'unknown'))] += 1

    return dict(schema='sphere-route-reactivity-v1', executionQualified=False,
        analysisPhysicalActions=0, fullAndroidLatencyKnown=False,
        timing='single_browser_clock', observationsRetained=len(observations),
        observationCount=total, observationCoverage=coverage,
        sourceFrameToReplyMs=_distribution([row['ageMs'] for row in observations if 'ageMs' in row]),
        backendComputeMs=_distribution([row['computeMs'] for row in observations if 'computeMs' in row]),
        freshFollowingCorrections=len(usable), retainedCorrectionGapMs=_distribution(correction_gaps),
        correctionCadenceQualified=False,
        nativeSubmitToAppliedAckMs=_distribution(ack_ms), nativeReceiptsUnmatched=unmatched,
        nativeReceiptsAmbiguous=ambiguous, nativeRejectedOutcomes=dict(rejected),
        limitations=['retained_samples_may_be_decimated_or_tail_only',
                     'no_query_to_native_command_correlation',
                     'no_android_capture_or_world_motion_latency',
                     'ack_is_not_distance_or_route_completion'])


def summarize_vehicle_replay_continuity(rows, from_seconds, max_seconds):
    """Measure fresh reply gaps and potential plan permits on the scheduled media clock."""
    if not _number(from_seconds) or not _number(max_seconds) or max_seconds <= from_seconds:
        raise ValueError('vehicle_replay_continuity_window')
    duration = (max_seconds - from_seconds) * 1000
    previous_source, reply_times = None, []
    for row in rows:
        source, age = row['seconds'], row['sourceAgeMs']
        if (not _number(source) or not from_seconds <= source <= max_seconds
                or not _number(age) or row['sourceExpired'] is not (age >= 250)
                or previous_source is not None and source <= previous_source):
            raise ValueError('vehicle_replay_continuity_clock')
        answer = (source - from_seconds) * 1000 + age
        if reply_times and answer < reply_times[-1]:
            raise ValueError('vehicle_replay_continuity_clock')
        previous_source = source
        reply_times.append(answer)

    localized_times, spans = [], []
    last_localized = first_control = last_control = terminal = None
    for index, (row, answer) in enumerate(zip(rows, reply_times, strict=True)):
        plan, pose = row['vehicle'], row['pose']
        timely = not row['sourceExpired']
        following = plan['phase'] == 'following'
        point = dict(sourceSeconds=row['seconds'], replyOffsetMs=answer, poseSegment=pose['segment'])
        if terminal is None and plan['phase'] in ('stopped', 'arrived'):
            terminal = dict(point, phase=plan['phase'], reason=plan['reason'], sourceTimely=timely,
                            planProgressFraction=plan['progressFraction'], remainderMs=max(0., duration - answer))
        if answer >= duration or not timely or pose['state'] != 'localized':
            continue
        localized_times.append(answer)
        last_localized = dict(point, progressUnits=pose['progress_units'])
        if (terminal is not None or not following or plan['speedAccepted'] is not True
                or plan['pedal'] == 'coast' and plan['steering'] == 0):
            continue

        # Browser decision deadline for an already admitted reply. Any later
        # reply replaces it or asks for neutral, including an expired reply.
        due = (row['seconds'] - from_seconds) * 1000
        next_answer = reply_times[index + 1] if index + 1 < len(reply_times) else duration
        until = min(due + plan['maxDecisionAgeMs'], answer + plan['maxAnswerHoldMs'], next_answer, duration)
        if until <= answer:
            continue
        if first_control is None:
            first_control = answer
        last_control = dict(point, planProgressFraction=plan['progressFraction'])
        if spans and answer == spans[-1][1]:
            spans[-1] = (spans[-1][0], until)
        else:
            spans.append((answer, until))

    localization_points = [0., *localized_times, duration]
    localization_gap = max(b - a for a, b in zip(localization_points, localization_points[1:]))
    eligible_runs = [end - start for start, end in spans]
    no_plan_runs, last_end = [], 0.
    for start, end in spans:
        no_plan_runs.append(start - last_end)
        last_end = end
    no_plan_runs.append(duration - last_end)
    return dict(schema='sphere-vehicle-replay-continuity-v1', windowDurationMs=duration,
                timeBasis='scheduled_source_media_time_plus_source_age',
                localization=dict(maximumTimelyReplyGapMs=localization_gap,
                    firstTimelyReplyOffsetMs=localized_times[0] if localized_times else None,
                    lastTimelyReply=last_localized),
                optimisticPlanEligibility=dict(eligibleDurationMs=sum(eligible_runs), spanCount=len(spans),
                    longestEligibleSpanMs=max(eligible_runs, default=0.), longestNoEligibleSpanMs=max(no_plan_runs),
                    startupWithoutEligiblePlanMs=first_control if first_control is not None else duration,
                    finalWithoutEligiblePlanMs=no_plan_runs[-1], lastEligibleReply=last_control,
                    lastEligiblePermitEndsOffsetMs=last_end if spans else None),
                firstTerminalReply=terminal,
                limitations=['requested_media_window_includes_missing_source_or_replies',
                             'assumes_source_freshness_between_replies_and_immediate_plan_delivery',
                             'no_browser_execution_or_native_contact_feedback',
                             'no_motion_or_arrival_evidence'])

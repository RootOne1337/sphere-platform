"""Send a validated exact-JPEG tape to an isolated vehicle/assist HTTP fixture."""
from __future__ import annotations

import hashlib
import json
import math
import re
import threading
import time
from bisect import bisect_right
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, field
from http.client import HTTPConnection

from scripts.pilot.check_route_full_replay import observation_timing


@dataclass(frozen=True)
class TapeFrame:
    index: int
    ticks: int
    raw: bytes = field(repr=False)
    sha256: str

    @property
    def sequence(self):
        return self.index + 1

    @property
    def seconds(self):
        return self.ticks / 90_000


class FixtureHTTPError(RuntimeError):
    def __init__(self, status, reason):
        super().__init__(f'async_fixture_http_{status}:{reason}')
        self.status, self.reason = status, reason


class VehicleReplayClient:
    """Loopback only; side replies can never enter the primary reply parser."""

    def __init__(self, port, job, key, session_id, capture_epoch, geometry_sha256,
                 origin='http://127.0.0.1:3015'):
        if (type(port) is not int or not 0 < port <= 65535 or port == 3342
                or any(not re.fullmatch(r'[a-f0-9]{32}', value) for value in (job, session_id))
                or any(not re.fullmatch(r'[a-f0-9]{64}', value) for value in (key, geometry_sha256))
                or not re.fullmatch(r'[a-f0-9-]{32,36}', capture_epoch)):
            raise ValueError('async_fixture_client_binding')
        self.port, self.prefix = port, f'/jobs/{job}/navigation/'
        self.session_id, self.capture_epoch, self.geometry_sha256 = session_id, capture_epoch, geometry_sha256
        self.headers = {'Origin': origin, 'X-Sphere-Reconstruction': '1', 'X-Job-Key': key, 'Connection': 'close'}

    def _request(self, action, raw, headers, timeout):
        with closing(HTTPConnection('127.0.0.1', self.port, timeout=timeout)) as conn:
            conn.request('POST', self.prefix + action, body=raw, headers={**self.headers, **headers})
            response = conn.getresponse()
            body = response.read(256 * 1024 + 1)
            if len(body) > 256 * 1024:
                raise RuntimeError('async_fixture_reply_quota')
            value = json.loads(body)
            if type(value) is not dict:
                raise RuntimeError('async_fixture_reply_shape')
            if response.status != 200:
                reason = value.get('error')
                if not isinstance(reason, str) or not re.fullmatch(r'[a-z0-9_]{1,100}', reason):
                    reason = 'unknown'
                raise FixtureHTTPError(response.status, reason)
            return value

    def request_json(self, action, body):
        if action not in {'vehicle-start', 'stop'}:
            raise ValueError('async_fixture_action')
        return self._request(action, json.dumps(body).encode(), {'Content-Type': 'application/json'}, 15)

    def _frame(self, action, item, *, helper):
        headers = {'Content-Type': 'image/jpeg', 'X-Route-Session': self.session_id,
                   'X-Capture-Epoch': self.capture_epoch, 'X-Frame-Sequence': str(item.sequence)}
        expected = dict(id=self.session_id, captureEpoch=self.capture_epoch, sequence=item.sequence,
                        jpegSha256=item.sha256, geometrySha256=self.geometry_sha256)
        if helper:
            headers.update({'X-Geometry-Sha256': self.geometry_sha256, 'X-Frame-Sha256': item.sha256})
        else:
            headers['X-Walk-Motion'] = '0'
        value = self._request(action, item.raw, headers, .5 if helper else 4)
        if helper:
            if value != expected:
                raise RuntimeError('async_fixture_assist_ack_binding')
        elif (any(value.get(key) != expected[key] for key in expected)
              or value.get('physicalActions') != 0 or value.get('executionQualified') is not False
              or value.get('groundRoute') is not False):
            raise RuntimeError('async_fixture_primary_reply_binding')
        return value

    def primary(self, item, deadline):
        return self._frame('observe-jpeg', item, helper=False)

    def assist(self, item, deadline):
        return self._frame('assist-jpeg', item, helper=True)


def prepare_tape(frames, *, excluded=(), from_seconds=0., max_seconds=4.3):
    items = []
    excluded = set(excluded)
    last_index = last_ticks = -1
    for scanned, (row, raw) in enumerate(frames, 1):
        if scanned >= 300:
            raise ValueError('async_fixture_tape_quota')
        index, ticks = row['index'], row['relative_ticks_90k']
        if (type(index) is not int or not last_index < index < 1_000_000
                or type(ticks) is not int or not last_ticks < ticks
                or type(raw) is not bytes or not 100 <= len(raw) <= 384 * 1024
                or raw[:2] != bytes((255, 216))):
            raise ValueError('async_fixture_tape_frame')
        last_index, last_ticks = index, ticks
        if index in excluded or not from_seconds <= ticks / 90_000 <= max_seconds:
            continue
        items.append(TapeFrame(index, ticks, raw, hashlib.sha256(raw).hexdigest()))
    if not items:
        raise ValueError('async_fixture_empty_tape')
    return items


def run_schedule(frames, *, primary, assist=None, from_seconds=0., max_seconds=4.3,
                 phase_seconds=0., cadence_hz=15, excluded=(), fixed_primary_sequences=None):
    """One in-flight request per lane. Fixed primaries keep their source timing."""
    if (type(cadence_hz) is not int or cadence_hz not in (5, 10, 15)
            or not all(map(math.isfinite, (from_seconds, max_seconds, phase_seconds)))
            or not 0 <= from_seconds < max_seconds <= 55 or not 0 <= phase_seconds < 1 / cadence_hz):
        raise ValueError('async_fixture_schedule')
    items = prepare_tape(frames, excluded=excluded, from_seconds=from_seconds, max_seconds=max_seconds)
    fixed_mode = fixed_primary_sequences is not None
    fixed_plan = []
    fixed_sequences = set()
    if fixed_mode:
        indices = {item.sequence: index for index, item in enumerate(items)}
        if (phase_seconds or type(fixed_primary_sequences) not in (tuple, list)
                or not 1 <= len(fixed_primary_sequences) <= len(items)
                or any(type(seq) is not int or seq not in indices for seq in fixed_primary_sequences)
                or any(left >= right for left, right in zip(fixed_primary_sequences, fixed_primary_sequences[1:]))):
            raise ValueError('async_fixture_fixed_primary_plan')
        fixed_sequences = set(fixed_primary_sequences)
        fixed_plan = [indices[sequence] for sequence in fixed_primary_sequences]
    pending_fixed = deque(fixed_plan)
    fixed_drops = []
    clock = time.perf_counter
    wake = threading.Event()
    observations, side_observations = [], []
    stats = Counter()
    seen = -1
    last_primary = last_assist = 0
    primary_future = assist_future = None
    primary_source = -1.
    period = 1 / cadence_hz
    max_admission_age = .034
    max_source_age = .250

    def frame_identity(item):
        return dict(index=item.index, sourceTicks90k=item.ticks, seconds=item.seconds,
                    sequence=item.sequence, jpegSha256=item.sha256)

    def transmit(callback, item, selected, due, *, helper):
        sent = clock()
        deadline = due + max_source_age
        row = frame_identity(item)

        def finish(status):
            answered = clock()
            row.update(status=status, dispatchedAtMs=(sent - started) * 1000,
                       completedAtMs=(answered - started) * 1000,
                       **observation_timing(selected, sent, answered, scheduled_at=due))

        if sent - due > max_admission_age:
            row.update(status='missed_dispatch_window', presentationLagMs=(sent - due) * 1000)
            return row
        try:
            value = callback(item, deadline)
        except FixtureHTTPError as error:
            if not helper or (error.status, error.reason) not in {
                (429, 'assist_lane_busy'), (409, 'assist_repeated_jpeg'),
            }:
                raise
            finish(error.reason)
            return row
        except TimeoutError:
            if not helper:
                raise
            finish('assist_timed_out')
            return row
        finish('acknowledged' if helper else 'observed')
        if not helper:
            row.update({key: value[key] for key in ('pose', 'method', 'verificationPolicy', 'computeMs',
                                                   'localizationDiagnostic', 'vehicle', 'speedObservation')})
        return row

    def submit(executor, callback, item, selected, due, *, helper):
        future = executor.submit(transmit, callback, item, selected, due, helper=helper)
        future.add_done_callback(lambda _: wake.set())
        return future

    with ThreadPoolExecutor(max_workers=1) as primary_lane, ThreadPoolExecutor(max_workers=1) as assist_lane:
        started = clock() + .015
        presentation = [started + item.seconds - from_seconds for item in items]
        end = started + max_seconds - from_seconds
        next_primary = started + phase_seconds
        while True:
            wake.clear()
            if primary_future is not None and primary_future.done():
                row = primary_future.result()
                if row['status'] == 'observed':
                    observations.append(row)
                else:
                    stats['primaryDispatchLate'] += 1
                    if fixed_mode:
                        fixed_drops.append(dict(row, status='dropped', reason=row['status']))
                primary_future = None
            if assist_future is not None and assist_future.done():
                side_observations.append(assist_future.result())
                assist_future = None
            now = clock()
            if now > end and seen == len(items) - 1 and not pending_fixed:
                if primary_future is None and assist_future is None:
                    break
                wake.wait(.25)
                continue
            while pending_fixed:
                index = pending_fixed[0]
                due = presentation[index]
                if now < due:
                    break
                item = items[index]
                if now >= due + max_admission_age:
                    reason = 'primary_lane_busy' if primary_future is not None else 'missed_dispatch_window'
                    fixed_drops.append(dict(frame_identity(item), status='dropped', reason=reason,
                                            presentationLagMs=(now - due) * 1000))
                elif primary_future is None:
                    primary_future = submit(primary_lane, primary, item, now, due, helper=False)
                else:
                    break
                pending_fixed.popleft()
            latest = bisect_right(presentation, now) - 1
            new = latest > seen
            if new:
                stats['supersededPresentations'] += latest - seen - 1
                seen = latest
            if latest >= 0:
                item = items[latest]
                due = presentation[latest]
                fresh = now - due <= max_admission_age
                eligible = (item.sequence > last_primary and item.seconds - primary_source >= period - .005)
                if not fixed_mode and fresh and eligible and primary_future is None and now >= next_primary:
                    if item.sequence == last_assist:
                        stats['primaryPreviouslyAssisted'] += 1
                    primary_future = submit(primary_lane, primary, item, now, due, helper=False)
                    last_primary, primary_source = item.sequence, item.seconds
                    next_primary = now + period
                elif new and not fresh:
                    stats['latePresentations'] += 1
                elif new and assist is not None and item.sequence not in fixed_sequences:
                    if assist_future is None:
                        if primary_future is not None:
                            stats['assistSubmittedWhilePrimaryPending'] += 1
                        assist_future = submit(assist_lane, assist, item, now, due, helper=True)
                        last_assist = item.sequence
                    else:
                        stats['assistDroppedBusy'] += 1

            deadlines = [end] if now < end else []
            if seen + 1 < len(items):
                deadlines.append(presentation[seen + 1])
            if (not fixed_mode and latest >= 0 and eligible and fresh and primary_future is None
                    and now < next_primary <= due + max_admission_age):
                deadlines.append(next_primary)
            if pending_fixed:
                fixed_due = presentation[pending_fixed[0]]
                deadlines.append(fixed_due if now < fixed_due else fixed_due + max_admission_age)
            if fixed_mode and not deadlines and primary_future is None and assist_future is None:
                break
            wake.wait(max(0., min(deadlines) - now) if deadlines else .25)

    if not observations and not fixed_mode:
        raise RuntimeError('async_fixture_no_primary_observations')
    ack_during_primary = sum(row['status'] == 'acknowledged' and any(
        query['dispatchedAtMs'] <= row['dispatchedAtMs'] <= row['completedAtMs'] < query['completedAtMs']
        for query in observations
    ) for row in side_observations)
    result = dict(samples=observations, assistSamples=side_observations, observations=len(observations),
                skippedLate=(len(fixed_drops) if fixed_mode
                             else stats['latePresentations'] + stats['primaryDispatchLate']),
                cadenceHz=cadence_hz, phaseSeconds=phase_seconds, tapeFrames=len(items),
                assistEnabled=assist is not None, scheduling=dict(stats),
                assistAcknowledgedDuringPrimary=ack_during_primary,
                assistCounts=dict(Counter(row['status'] for row in side_observations)),
                poseCounts=dict(Counter(row['pose']['state'] for row in observations)),
                planReasons=dict(Counter(row['vehicle']['reason'] for row in observations)),
                methodCounts=dict(Counter(row['method'] for row in observations)),
                sourceExpiredObservations=sum(row['sourceExpired'] for row in observations),
                sourceTimelyLocalized=sum(row['pose']['state'] == 'localized' and not row['sourceExpired']
                                          for row in observations))
    if fixed_mode:
        result.update(fixedPrimaryPlanned=[frame_identity(items[index]) for index in fixed_plan],
                      fixedPrimaryDrops=sorted(fixed_drops, key=lambda row: row['sequence']))
    return result

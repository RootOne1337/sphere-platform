"""Isolated exact-JPEG replay fixtures with an auxiliary frame lane."""
from __future__ import annotations

import hashlib
import io
import json
import re
import secrets
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from scripts.pilot import check_vehicle_http_replay as replay
from scripts.pilot.check_route_full_replay import observation_timing


@dataclass(frozen=True)
class AssistFrame:
    received_at: float
    sequence: int
    jpeg_sha256: str
    jpeg: bytes


class AssistMailbox:
    """Bounded JPEGs for a single authenticated fixture session."""

    max_frames = 4
    max_jpeg = 384 * 1024
    max_age = .25
    recent_hashes = 16

    def __init__(self, clock=time.perf_counter):
        self.clock = clock
        self.lock = threading.Lock()
        self.binding = None
        self.generation = 0
        self.deadline = 0
        self.high_sequence = 0
        self.rows = deque(maxlen=self.max_frames)
        self.digests = deque(maxlen=self.recent_hashes)
        self.evicted = 0

    def start(self, binding, deadline):
        with self.lock:
            if binding is not None and binding == self.binding and deadline == self.deadline:
                return
            self.binding, self.deadline = binding, deadline
            self.generation += 1
            self.high_sequence = self.evicted = 0
            self.rows.clear()
            self.digests.clear()

    def stop(self):
        self.start(None, 0)

    def _prune(self, now):
        while self.rows and now - self.rows[0].received_at >= self.max_age:
            self.rows.popleft()

    def put(self, binding, sequence, digest, raw):
        from PIL import Image

        if not 100 <= len(raw) <= self.max_jpeg or hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError('assist_jpeg_hash_or_quota')
        with Image.open(io.BytesIO(raw)) as header:
            if header.format != 'JPEG' or header.size != (960, 540):
                raise ValueError('assist_jpeg_geometry')
        with self.lock:
            now = self.clock()
            if self.binding != binding or now >= self.deadline:
                raise ValueError('assist_session_not_bound')
            self._prune(now)
            if not self.high_sequence < sequence <= 1_000_000:
                raise ValueError('assist_sequence_not_increasing')
            if digest in self.digests:
                raise ValueError('assist_repeated_jpeg')
            self.evicted += int(len(self.rows) == self.max_frames)
            self.rows.append(AssistFrame(now, sequence, digest, raw))
            self.digests.append(digest)
            self.high_sequence = sequence

    def snapshot(self, binding, *, after, before):
        return tuple((row.sequence, row.jpeg_sha256) for row in self.prior_frames(binding, after=after, before=before))

    def prior_frames(self, binding, *, after, before):
        return self.freeze(binding, after=after, before=before)[1]

    def freeze(self, binding, *, after, before):
        with self.lock:
            now = self.clock()
            self._prune(now)
            if binding != self.binding or now >= self.deadline:
                return self.generation, ()
            return self.generation, tuple(row for row in self.rows if after < row.sequence < before)

    def consume(self, snapshot):
        generation, frames = snapshot
        with self.lock:
            now = self.clock()
            if generation != self.generation or now >= self.deadline:
                return ()
            return tuple(frame for frame in frames if now - frame.received_at < self.max_age)

    def counts(self):
        with self.lock:
            return len(self.rows), sum(len(row.jpeg) for row in self.rows), self.evicted


@contextmanager
def assist_server(target, *, binding, allowed_jpegs=None):
    """Serve one copied replay job with a separate prior-JPEG fixture lane."""
    from scripts.pilot.reconstruction_service import AccessDenied, BoundedServer, Jobs, handler

    if not target.parent.name.startswith('fixture-'):
        raise ValueError('assist_fixture_scope')
    jobs = Jobs(target.parent, target.parent / 'worker-disabled.exe')
    mailbox = AssistMailbox(clock=jobs.navigation.clock)
    assist_slot = threading.BoundedSemaphore(1)
    dispatch = threading.local()
    origin = 'http://127.0.0.1:3015'
    with BoundedServer(('127.0.0.1', 0), BaseHTTPRequestHandler) as server:
        port = server.server_address[1]
        base = handler(jobs, origin, port)
        prefix = f'/jobs/{target.name}/navigation/'

        class Handler(base):
            def end_headers(self):
                if (self.command == 'OPTIONS' and self.path == prefix + 'assist-jpeg'
                        and self.headers.get('Origin') == origin
                        and self.headers.get('Host') == f'127.0.0.1:{port}'):
                    self.send_header('Access-Control-Allow-Headers', 'X-Frame-Sha256, X-Geometry-Sha256')
                super().end_headers()

            def reply(self, code, body, content_type='application/json'):
                # This runs under the ordinary owner's lock on these two paths.
                if code == 200 and self.path == prefix + 'vehicle-start':
                    live = jobs.navigation.live
                    actual = (live['id'], live['binding']['captureEpoch'], live['geometry_sha256'])
                    if actual == binding:
                        mailbox.start(actual, live['deadline'])
                if code == 200 and self.path == prefix + 'stop' and jobs.navigation.live is None:
                    mailbox.stop()
                super().reply(code, body, content_type)

            def do_POST(self):
                if self.path != prefix + 'assist-jpeg':
                    sequence = self.headers.get('X-Frame-Sequence', '')
                    if (self.path != prefix + 'observe-jpeg'
                            or not re.fullmatch(r'[1-9][0-9]{0,6}', sequence)):
                        return super().do_POST()
                    current_binding = (self.headers.get('X-Route-Session', ''),
                                       self.headers.get('X-Capture-Epoch', ''),
                                       binding[2])
                    dispatch.snapshot = mailbox.freeze(current_binding, after=0, before=int(sequence))
                    try:
                        return super().do_POST()
                    finally:
                        dispatch.snapshot = None
                if not assist_slot.acquire(blocking=False):
                    self.close_connection = True
                    self.reply(429, {'error': 'assist_lane_busy'})
                    return
                self.connection.settimeout(.5)
                try:
                    self.allowed()
                    jobs.authorize(target, self.headers.get('X-Job-Key', ''))
                    if self.headers.get('Content-Type') != 'image/jpeg':
                        raise ValueError('assist_content_type')
                    sid = self.headers.get('X-Route-Session', '')
                    epoch = self.headers.get('X-Capture-Epoch', '')
                    geometry = self.headers.get('X-Geometry-Sha256', '')
                    sequence = self.headers.get('X-Frame-Sequence', '')
                    if not re.fullmatch(r'[1-9][0-9]{0,6}', sequence):
                        raise ValueError('assist_sequence_syntax')
                    digest = self.headers.get('X-Frame-Sha256', '')
                    raw = self.body(mailbox.max_jpeg)
                    if allowed_jpegs is not None and allowed_jpegs.get(int(sequence)) != digest:
                        raise ValueError('assist_tape_frame_mismatch')
                    mailbox.put((sid, epoch, geometry), int(sequence), digest, raw)
                    self.reply(200, dict(id=sid, captureEpoch=epoch, sequence=int(sequence),
                                         jpegSha256=digest, geometrySha256=geometry))
                except AccessDenied:
                    self.close_connection = True
                    self.reply(403, {'error': 'capability_or_origin_denied'})
                except (ValueError, OSError) as error:
                    self.close_connection = True
                    reason = str(error) if isinstance(error, ValueError) else 'assist_jpeg_unavailable'
                    self.reply(409, {'error': reason})
                finally:
                    assist_slot.release()

        server.RequestHandlerClass = Handler
        serving = threading.Thread(target=server.serve_forever, daemon=True)
        serving.start()

        def prior_at_dispatch():
            frozen = getattr(dispatch, 'snapshot', None)
            return () if frozen is None else mailbox.consume(frozen)

        try:
            yield jobs, mailbox, port, prior_at_dispatch
        finally:
            server.shutdown()
            serving.join(5)
            if jobs.navigation.live_status()['phase'] == 'observing':
                jobs.navigation.stop_live(target, {'id': binding[0]})
            mailbox.stop()


def bind_replay_copy(target, key, active):
    """Bind authorization and cancellation to the disposable replay copy."""
    control_path = target / 'control.json'
    control = json.loads(control_path.read_bytes())
    control['key_sha256'] = hashlib.sha256(key.encode()).hexdigest()
    control_path.write_text(json.dumps(control), encoding='utf-8')
    nav = target / 'navigation' / active
    intent_path = nav / 'intent.json'
    intent = json.loads(intent_path.read_bytes())
    intent['cancellationPolicy']['parentCancelAtIntent'] = None
    intent_path.write_text(json.dumps(intent), encoding='utf-8')
    return json.loads((nav / 'receipt.json').read_bytes())['cache_sha256']


def fixture_http(target, key, active, expected, geometry, frames, excluded, provider_factory, primary_index, proof):
    from motor_worker import route_confirmation
    from scripts.pilot.check_vehicle_measured_provider import experiment_tracker

    rows = [(row, raw) for row, raw in frames if row['index'] not in excluded]
    at = next(i for i, (row, _) in enumerate(rows) if row['index'] == primary_index)
    if not 0 < at < len(rows) - 7 or any(not isinstance(raw, bytes) for _, raw in rows):
        raise ValueError('assist_fixture_frames')
    older, primary, future = rows[at - 1:at + 2]
    sequence_of = lambda item: item[0]['index'] + 1
    primary_sequence = sequence_of(primary)
    sid, epoch = secrets.token_hex(16), secrets.token_hex(16)
    geometry_sha = expected['geometry_sha256']
    binding = (sid, epoch, geometry_sha)
    cache_sha = bind_replay_copy(target, key, active)
    entered, release = threading.Event(), threading.Event()
    invocations = []
    Tracker = experiment_tracker(provider_factory, cache_sha=cache_sha, geometry_sha=geometry_sha,
                                 invocations=invocations)

    class HeldPnP(Tracker):
        def _verify_correspondences(self, world, image):
            if self.last_sequence == primary_sequence and not entered.is_set():
                proof['heldCandidatePairs'] = len(image)
                entered.set()
                if not release.wait(1):
                    raise RuntimeError('assist_fixture_release_timeout')
                proof['snapshot'] = tuple((row.sequence, row.jpeg_sha256) for row in prior_at_dispatch())
            return super()._verify_correspondences(world, image)

    origin = 'http://127.0.0.1:3015'
    prefix = f'/jobs/{target.name}/navigation/'
    with assist_server(target, binding=binding) as (jobs, mailbox, port, prior_at_dispatch):
        def request(action, *, body=None, item=None, headers=None, timeout=4):
            fields = {'Origin': origin, 'X-Sphere-Reconstruction': '1', 'X-Job-Key': key, 'Connection': 'close'}
            if item is None:
                fields['Content-Type'] = 'application/json'
                raw = json.dumps(body).encode()
            else:
                raw = item[1]
                fields.update({'Content-Type': 'image/jpeg', 'X-Route-Session': sid, 'X-Capture-Epoch': epoch,
                               'X-Frame-Sequence': str(sequence_of(item))})
                if action == 'assist-jpeg':
                    fields.update({'X-Frame-Sha256': hashlib.sha256(raw).hexdigest(),
                                   'X-Geometry-Sha256': geometry_sha})
                else:
                    fields['X-Walk-Motion'] = '0'
            fields.update(headers or {})
            req = Request(f'http://127.0.0.1:{port}{prefix}{action}', data=raw, headers=fields)
            try:
                with urlopen(req, timeout=timeout) as response:
                    return response.status, json.load(response)
            except HTTPError as error:
                with error:
                    return error.code, json.load(error)

        def check_preflight():
            req = Request(f'http://127.0.0.1:{port}{prefix}assist-jpeg', method='OPTIONS',
                          headers={'Origin': origin, 'Connection': 'close', 'Access-Control-Request-Method': 'POST'})
            with urlopen(req, timeout=4) as response:
                allowed = {name.strip().lower() for value in response.headers.get_all('Access-Control-Allow-Headers')
                           for name in value.split(',')}
                assert response.status == 204 and response.headers['Access-Control-Allow-Origin'] == origin
                assert {'content-type', 'x-route-session', 'x-capture-epoch', 'x-frame-sequence', 'x-job-key',
                        'x-frame-sha256', 'x-geometry-sha256'} <= allowed

        def assist(item, *, expect=200, reason=None, headers=None):
            code, reply = request('assist-jpeg', item=item, headers=headers, timeout=.75)
            assert code == expect and (reason is None or reply.get('error') == reason), (code, reply)
            if code == 200:
                assert reply == dict(id=sid, captureEpoch=epoch, sequence=sequence_of(item),
                                     jpegSha256=hashlib.sha256(item[1]).hexdigest(), geometrySha256=geometry_sha)
            return code

        start = dict(id=sid, captureEpoch=epoch, width=geometry[0], height=geometry[1], expectedSource=expected,
                     sceneConfirmed=True, vehicleCameraAssumptionConfirmed=True, cameraFollowsBodyConfirmed=True,
                     hudProfile='black_russia_scooter_v1', maxSpeedKmh=5, cameraTracking=True,
                     cameraControl='continuous_drag_v1', clientVersion='vehicle_live_v1', startMode='recognized_route',
                     speedMode='visual_tempo_live_hud')
        try:
            with patch.object(route_confirmation, 'ReferenceLKConfirmationLocalizer', HeldPnP):
                check_preflight()
                assert assist(older, expect=409, reason='assist_session_not_bound')
                status, opened = request('vehicle-start', body=start, timeout=15)
                assert status == 200 and opened['id'] == sid and opened['physicalActions'] == 0, opened
                assert assist(older, expect=403, reason='capability_or_origin_denied', headers={'X-Job-Key': 'x'})
                assert assist(older, expect=409, reason='assist_session_not_bound', headers={'X-Capture-Epoch': 'wrong'})
                assert assist(older, expect=409, reason='assist_session_not_bound', headers={'X-Geometry-Sha256': '0' * 64})
                assist(older, expect=409, reason='assist_jpeg_hash_or_quota', headers={'X-Frame-Sha256': '0' * 64})
                assist(older, expect=409, reason='assist_sequence_syntax', headers={'X-Frame-Sequence': '0'})
                assist(older)
                assist(older, expect=409, reason='assist_sequence_not_increasing')
                assist(older, expect=409, reason='assist_repeated_jpeg',
                       headers={'X-Frame-Sequence': str(sequence_of(older) + 1)})
                older_hash = hashlib.sha256(older[1]).hexdigest()
                assert mailbox.snapshot(binding, after=0, before=primary_sequence) == ((sequence_of(older), older_hash),)
                captured = time.perf_counter()
                with ThreadPoolExecutor(max_workers=1) as executor:
                    pending = executor.submit(request, 'observe-jpeg', item=primary)
                    try:
                        assert entered.wait(2), 'real PnP candidate not reached'
                        ack_start = time.perf_counter()
                        assist(future)
                        assert not pending.done() and not release.is_set()
                        proof['concurrentAckMs'] = (time.perf_counter() - ack_start) * 1000
                        assert jobs.navigation.live['sequence'] == primary_sequence
                        assert mailbox.snapshot(binding, after=primary_sequence, before=1_000_001)[0][0] == sequence_of(future)
                    finally:
                        release.set()
                    status, value = pending.result(timeout=4)
                answered = time.perf_counter()
                assert status == 200 and value['id'] == sid and value['captureEpoch'] == epoch, value
                assert value['sequence'] == primary_sequence and value['geometrySha256'] == geometry_sha
                assert value['jpegSha256'] == hashlib.sha256(primary[1]).hexdigest() and value['physicalActions'] == 0
                assert value['vehicle']['pedal'] == 'coast' and value['vehicle']['steering'] == 0.
                assert proof['snapshot'] == ((sequence_of(older), older_hash),)
                for item in rows[at + 2:at + 7]:
                    assist(item)
                count, bytes_held, evicted = mailbox.counts()
                assert count == mailbox.max_frames and bytes_held <= mailbox.max_frames * mailbox.max_jpeg and evicted > 0
                time.sleep(mailbox.max_age + .02)
                assert not mailbox.snapshot(binding, after=0, before=1_000_001)
                assert request('vehicle-start', body=start)[0] == 200
                assist(rows[at + 6], expect=409, reason='assist_sequence_not_increasing')
                status, stopped = request('stop', body={'id': sid})
                assert status == 200 and stopped['phase'] == 'closed' and mailbox.counts() == (0, 0, 0)
                assist(rows[at + 7], expect=409, reason='assist_session_not_bound')
                proof.update(primarySequence=primary_sequence, futureSequence=sequence_of(future),
                             retainedFrames=count, retainedBytes=bytes_held, evictions=evicted,
                             assistRequestSlots=1, corsPreflightPassed=True,
                             sourceIndex=primary[0]['index'], staleExpired=True, oldSessionRejected=True,
                             invalidHashRejected=True, wrongCapabilityRejected=True, wrongEpochRejected=True,
                             wrongGeometryRejected=True, duplicateSequenceRejected=True, repeatedJpegRejected=True)
                timing = observation_timing(captured, captured, answered, scheduled_at=captured)
                row = dict(index=primary[0]['index'], seconds=primary[0]['relative_ticks_90k'] / 90000,
                           sequence=primary_sequence, jpegSha256=value['jpegSha256'], pose=value['pose'],
                           method=value['method'], verificationPolicy=value['verificationPolicy'],
                           vehicle=value['vehicle'], speedObservation=value['speedObservation'], **timing)
                return [row], 0, opened['descriptorRecoveryPolicy']
        finally:
            release.set()


def run(job, output, *, holdout, browser_tape, provider_factory, primary_index):
    """Run on a separately supplied trusted measured provider and bound exact tape."""
    if not __debug__:
        raise RuntimeError('assist_fixture_requires_assertions')
    proof = {}
    output = Path(output)
    if output.exists():
        raise FileExistsError(output)

    def prove(target, key, active, expected, geometry, frames, excluded, *_):
        return fixture_http(target, key, active, expected, geometry, frames, excluded,
                            provider_factory, primary_index, proof)

    with patch.object(replay, 'replay_http', prove):
        report = replay.run(job, output / 'replay', holdout=holdout, browser_tape=browser_tape)
    proof.update(schema='sphere-vehicle-async-assist-fixture-v1', source=report['source'], query=report['query'],
                 sourceUnchanged=report['sourceUnchanged'], physicalActions=0, liveServiceUsed=False,
                 usedAssistInPoseSolve=False, browserTransportTested=False, primaryBarrierInjected=True)
    (output / 'result.json').write_text(json.dumps(proof, indent=2) + '\n', encoding='utf-8')
    return proof

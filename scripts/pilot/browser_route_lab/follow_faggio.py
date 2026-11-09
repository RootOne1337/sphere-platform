"""Drive the solo browser Faggio using Sphere poses and native speed readings."""

from __future__ import annotations

import argparse
import base64
import json
import secrets
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from urllib.parse import urlencode

from scripts.pilot.atomic_json import write_json
from scripts.pilot.browser_route_lab import capture_world as lab
from scripts.pilot.browser_route_lab import conditions
from scripts.pilot.browser_route_lab.faggio_handoff import (
    FaggioHandoff,
    FrameDescriptors,
    source_time,
)
from scripts.pilot.browser_route_lab.faggio_pedals import AnalogPedals
from scripts.pilot.browser_route_lab.follow_world import (
    OBSERVER,
    REPO,
    RUNTIME_FILES,
    BrowserInputLease,
    file_sha,
    hashes_unchanged,
    source_age_upper_bound,
)
from scripts.pilot.route_replay_snapshot import snapshot


def browser_clock_origin(page, clock=time.perf_counter):
    """Return a lower bound on the host time of the browser clock origin."""
    before = clock()
    return before - page.evaluate('performance.now()') / 1000


class RecordedSpeed:
    def __init__(self, steps, *, offset=0., finish=None, smooth=False):
        import numpy as np

        self.np = np
        self.offset = offset
        self.finish = finish
        self.smooth = smooth
        self.seconds = np.array([row['seconds'] for row in steps], float)
        self.kmh = np.array([row['speed'] * 3.6 for row in steps], float)
        if (len(steps) < 2 or not np.isfinite(self.seconds).all() or (np.diff(self.seconds) <= 0).any()
                or not np.isfinite(self.kmh).all() or ((self.kmh < 0) | (self.kmh > 350)).any()):
            raise ValueError('Invalid recorded Faggio speed samples')

    def sample(self, ticks):
        at = self.offset + ticks / 90000
        if self.smooth and self.seconds[0] < at < self.seconds[-1]:
            # Sample in time so jitter in the teaching tick does not weight
            # individual pedal taps. A sustained slowdown still sets the pace.
            times = at + self.np.linspace(-.45, .45, 7)
            speed = float(self.np.median(self.np.interp(times, self.seconds, self.kmh)))
        else:
            speed = float(self.np.interp(at, self.seconds, self.kmh))
        if self.finish is not None and self.finish - at < 3.:
            # The parent capture may end at road speed. Approach the last
            # visual position at a crawl and let the arrival gate stop it.
            speed = min(speed, max(4., 10. * (self.finish - at)))
        return speed

    def preview(self, ticks, horizon_ticks):
        return min(self.sample(ticks + offset * horizon_ticks / 4) for offset in range(1, 5))


def motion_keys(plan, *, end_handbrake=False):
    keys = {'throttle': {'KeyW'}, 'brake': {'KeyS'}, 'coast': set()}[plan['pedal']]
    if end_handbrake and plan['targetSpeedKmh'] == 0 and plan['pedal'] == 'brake':
        keys = {'Space'}
    steering = plan['steering']
    if abs(steering) >= .07:
        keys.add('KeyD' if steering > 0 else 'KeyA')
    return keys


def reference_source(record, parent_record):
    """A first-window replay uses its verified parent only for setup and speed."""
    receipt = json.loads((record / 'capture.json').read_bytes())
    partition = receipt.get('captureSlice')
    if partition is None:
        if parent_record is not None:
            raise ValueError('An unpartitioned recording already supplies its own speed')
        return receipt, record, None
    if parent_record is None or partition.get('firstFrameIndex') != 0:
        raise ValueError('Only the first slice can reuse the original spawn and recorded speed')
    parent_path = parent_record / 'capture.json'
    parent = json.loads(parent_path.read_bytes())
    last_index = partition.get('lastFrameIndex')
    if (partition.get('sourceCaptureReceiptSha256') != file_sha(parent_path)
            or partition.get('sourceVideoSha256') != parent.get('videoSha256')
            or type(last_index) is not int or not 1 <= last_index < len(parent['frames'])
            or partition.get('firstTimestampUs') != parent['frames'][0]['timestampUs']
            or partition.get('lastTimestampUs') != parent['frames'][last_index]['timestampUs']
            or len(receipt['frames']) != last_index + 1
            or receipt['frames'][-1]['timestampUs'] != partition['lastTimestampUs'] - partition['firstTimestampUs']):
        raise ValueError('First slice does not match its original recording')
    return parent, parent_record, receipt['frames'][-1]['timestampUs'] / 1e6


class StationaryPitchProbe:
    """Ask for a small native camera change while the scooter is stopped."""

    OFFSETS = (3, 6, 9, 12, 9, 6, 3, 0, -3, -6, -9, -12, -9, -6, -3, 0)

    def __init__(self):
        self.steps = 0
        self.offset = 0

    def next(self, *, moving, waiting, fresh):
        if moving or not waiting or not fresh or self.steps >= len(self.OFFSETS):
            return 0
        wanted = self.OFFSETS[self.steps]
        self.steps += 1
        delta = wanted - self.offset
        self.offset = wanted
        return delta


ANALOG_STEERING = r"""() => {
    let axis = 0, deadline = 0;
    let demand = 0, pedal = 0, lastPoll = performance.now();
    const neutral = {pressed:false, touched:false, value:0};
    const pad = {id:'Sphere Lab', index:0, connected:true, mapping:'standard',
                 axes:[0,0,0,0], buttons:Array(17).fill(neutral)};
    const fresh = now => {
        const age = sphereLiveObserver.status().ageMs;
        return document.pointerLockElement && now < deadline &&
               Number.isFinite(age) && age >= 0 && age < 250;
    };
    const trigger = value => value >= .09 ? {pressed:true,touched:true,value:.07 + .88 * value} : neutral;
    Object.defineProperty(navigator, 'getGamepads', {value:() => {
        const now = performance.now(), dt = Math.min(.05, (now - lastPoll) / 1000);
        const active = fresh(now);
        lastPoll = now;
        pad.axes[0] = active ? axis : 0;
        pedal = active ? pedal + Math.max(-2.8 * dt, Math.min(2 * dt, demand - pedal)) : 0;
        pad.buttons[7] = trigger(pedal);
        pad.buttons[6] = trigger(-pedal);
        return [pad];
    }});
    window.sphereFaggioSteering = value => {
        if (!Number.isFinite(value) || Math.abs(value) > 1) throw new Error('Invalid lab steering');
        // The native viewer applies a radial .16 dead zone before steering.
        axis = value === 0 ? 0 : .84 * value + .16 * Math.sign(value);
        deadline = performance.now() + 250;
    };
    window.sphereFaggioPedals = (value, reset) => {
        if (!Number.isFinite(value) || Math.abs(value) > 1) throw new Error('Invalid lab pedal demand');
        demand = reset ? 0 : value;
        if (reset) pedal = 0;
    };
    window.sphereFaggioPedalState = () => fresh(performance.now()) && Math.abs(pedal) >= .09 ? pedal : 0;
    window.dispatchEvent(new Event('gamepadconnected'));
}"""


def pitch(page, dy):
    return page.evaluate('''dy => {
        const age = sphereLiveObserver.status().ageMs;
        if (!document.pointerLockElement || !Number.isFinite(age) || age < 0 || age >= 250)
            return false;
        document.dispatchEvent(new MouseEvent('mousemove', {movementY:dy,bubbles:true}));
        return true;
    }''', dy)


class DriveCapture:
    """Archive the live game canvas independently of the localization samples."""

    def __init__(self, page, output, seconds):
        self.page, self.output = page, output
        self.partial = output / 'live-drive.h264.part'
        page.evaluate(lab.CAPTURE_JS, dict(selector='canvas', seconds=seconds + 8,
                                          fps=24, width=960, height=540, maxBytes=max(192, seconds) * 1024**2))
        page.wait_for_function('sphereWorldCapture.ready', timeout=8000)
        page.evaluate('sphereWorldCapture.start()')
        page.wait_for_function('sphereWorldCapture.startedAt !== undefined', timeout=6000)
        self.started_ms = page.evaluate('sphereWorldCapture.startedAt')
        self.last_drain = time.perf_counter()

    def drain(self):
        batch = base64.b64decode(self.page.evaluate('sphereWorldCapture.takeVideo()'), validate=True)
        with self.partial.open('ab') as video:
            video.write(batch)
        self.last_drain = time.perf_counter()

    def finish(self):
        try:
            receipt = self.page.evaluate('async () => {sphereWorldCapture.stop(); return await sphereWorldCapture.promise;}')
        finally:
            self.drain()
        if sum(row['bytes'] for row in receipt['frames']) != self.partial.stat().st_size:
            raise RuntimeError('Live drive video does not match its frame index')
        video = self.output / 'live-drive.h264'
        self.partial.rename(video)
        write_json(self.output / 'live-drive-capture.json', dict(
            **receipt, browserStartMs=self.started_ms, video=video.name, videoSha256=file_sha(video)))


def follow(job, record, renderer, output, *, seconds, speed_cap, analog=False, lookahead=None, steering_gain=1.,
           parent_record=None, observation_hz=5, record_drive=False, end_handbrake=False, analog_pedals=False,
           following_jobs=(), coast_first=False, smooth_recorded_speed=False):
    from scripts.pilot.route_cpu_runtime import initialize_route_cpu_runtime

    initialize_route_cpu_runtime()
    import cv2 as cv
    import numpy as np
    from playwright.sync_api import sync_playwright

    from motor_worker.policy import PolicyFrame
    from motor_worker.route_confirmation import _BoundedConfirmationMixin
    from motor_worker.route_reference_view import reference_rotations
    from motor_worker.route_tracking import AnchoredRouteLocalizer
    from motor_worker.vehicle_route import VehicleRouteFollower
    from scripts.pilot.route_workspace import RouteWorkspaces

    class FaggioLocalizer(_BoundedConfirmationMixin, AnchoredRouteLocalizer):
        """Exercise the existing measured confirmation policy on a legacy sparse map."""

        current_pixels = None
        shared_descriptors = None

        def _extract(self):
            if self.shared_descriptors is None:
                return super()._extract()
            features, reused = self.shared_descriptors.get(super()._extract)
            self.last_diagnostic['descriptorsReusedForOverlap'] = reused
            return features

        def _solve(self, *args):
            solved = super()._solve(*args)
            self.current_pixels = None if solved is None else solved[5]
            return solved

    receipt, speed_record, reference_end = reference_source(record, parent_record)
    manifest = json.loads((job / 'input/manifest.json').read_bytes())
    scenario = receipt['scenario']
    desired = scenario['conditions']
    if (receipt['view'] != lab.FAGGIO_VIEW or desired != dict(hour=12, weatherId=0, headlights=False)
            or manifest['diagnosticSource']['captureReceiptSha256'] != file_sha(record / 'capture.json')):
        raise ValueError('Expected a bound daylight Faggio recording')
    speed_path = speed_record / 'teacher-progress.json'
    steps = json.loads(speed_path.read_bytes())['steps']
    jobs = (job, *following_jobs)
    overlaps = []
    if following_jobs:
        from scripts.pilot.browser_route_lab.audit_window_overlap import audit

        checked = audit(parent_record, jobs)
        if not checked['allOverlapsPassed'] or not checked['completeRecording']:
            raise ValueError('Full drive requires every shared window to pass its geometry audit')
        overlaps = checked['comparisons']
    reference = RecordedSpeed(steps if reference_end is None or following_jobs else [
        row for row in steps if row['seconds'] <= reference_end], smooth=smooth_recorded_speed)
    output.mkdir(parents=True, exist_ok=False)
    (output / 'frames').mkdir()
    targets = [output / 'jobs' / secrets.token_hex(16) for _ in jobs]
    proofs = [snapshot(source, target, secrets.token_hex(32)) for source, target in zip(jobs, targets, strict=True)]
    for index, overlap in enumerate(overlaps):
        for proof_index, side in ((index, 'before'), (index + 1, 'after')):
            hashes = proofs[proof_index]['sourceHashes']
            map_hash = next(value for name, value in hashes.items() if name.endswith('/route.json'))
            if (map_hash != overlap[side + 'MapSha256']
                    or hashes['geometry.json'] != overlap[side + 'GeometrySha256']):
                raise ValueError('Prepared route changed after its overlap audit')
    proof = proofs[0]
    windows, handoffs = [], []
    reference_duration = receipt['frames'][-1]['timestampUs'] / 1e6 if following_jobs else None
    rows, inputs, camera_probes = [], [], []
    probe = StationaryPitchProbe()
    pedals = AnalogPedals(speed_cap, coast_first=coast_first)
    pedal_policy = 'keyboard_vehicle_plan'
    if analog_pedals:
        pedal_policy = 'analog_coast_first' if coast_first else 'analog_speed_feedback'
    phase, failure, scene = 'setup', None, None
    speed_sha = file_sha(speed_path)
    runtime_hashes = {name: file_sha(REPO / name) for name in (
        *RUNTIME_FILES, 'motor_worker/vehicle_route.py', 'motor_worker/route_confirmation.py',
        'scripts/pilot/browser_route_lab/faggio_pedals.py',
        'scripts/pilot/browser_route_lab/faggio_handoff.py',
        'scripts/pilot/browser_route_lab/follow_faggio.py',
    )}

    def save_live():
        # Re-encoding the entire run on the input thread can exceed the
        # 250 ms input lease on a long route. Publish a bounded status instead.
        row = rows[-1] if rows else None
        latest = None if row is None else {key: row[key] for key in (
            'seconds', 'window', 'referenceSeconds', 'referenceProgressFraction', 'sourceAgeMs', 'kmh', 'health')}
        write_json(output / 'progress.json', dict(
            schema='sphere-browser-faggio-closed-loop-v1', phase=phase, completeEvidence=False,
            observationCount=len(rows), inputEventCount=len(inputs), latest=latest, handoffs=handoffs))

    def save():
        write_json(output / 'progress.json', dict(
            schema='sphere-browser-faggio-closed-loop-v1', phase=phase, failure=failure, completeEvidence=True,
            reference=str(speed_record), cameraReference=str(record),
            referenceEndSeconds=reference_end if not following_jobs else None,
            referenceDurationSeconds=reference_duration, mapOverlaps=overlaps,
            job=str(job), secondsLimit=seconds, speedCapKmh=speed_cap,
            observationHz=observation_hz,
            referenceSpeedSha256=speed_sha,
            referenceSpeedFilter='median_900ms' if smooth_recorded_speed else 'none',
            sourceHashes=proof['sourceHashes'], sourceUnchanged=hashes_unchanged(job, proof['sourceHashes']),
            runtimeHashes=runtime_hashes, runtimeUnchanged=hashes_unchanged(REPO, runtime_hashes),
            conditions=scene, poseInput='live canvas JPEG', speedInput='viewer native speed only',
            controlInputs=dict(
                pose='live canvas JPEG and reconstructed 3D landmarks',
                path='reconstructed camera poses',
                targetSpeed='native speed sampled during reference recording',
                observedSpeed='viewer native vehicle speed',
                coordinates='spawn and post-decision diagnostics',
                vehicleHealth='emergency stop',
                minimap=False, hud=False, videoOnly=False,
            ),
            localizationPolicy='experimental_sparse_anchored_3of5_verified_subpixel',
            steeringPolicy='analog_vehicle_plan' if analog else 'keyboard_vehicle_plan',
            pedalPolicy=pedal_policy,
            terminalBrakeInput='Space' if end_handbrake else 'KeyS',
            pursuitLookaheadSeconds=lookahead, nativeSteeringGain=steering_gain if analog else None,
            coordinatesUsedForControl=False, diagnosticCoordinates='rounded viewer URL',
            nativeHealthIsAbortOnly=True, androidActions=0,
            observations=rows, inputs=inputs, stationaryCameraProbes=camera_probes,
            handoffs=handoffs, windowMaps=[dict(job=str(source), sourceHashes=item['sourceHashes'],
                                               sourceUnchanged=hashes_unchanged(source, item['sourceHashes']))
                                           for source, item in zip(jobs, proofs, strict=True)],
            reasons=dict(Counter(row['plan']['reason'] for row in rows)),
        ))

    def add_input(state):
        inputs.extend(state['events'])

    params = {name: ','.join(map(str, scenario[name])) for name in ('at', 'to')}
    url = f'{lab.WORLD}?{urlencode(dict(params, m="f", car="462.52.39.0.", probe="1"), safe=",")}'

    def observe(window, speed_kmh, sequence, received_at, rgb, moving, descriptors=None):
        tracker = window['tracker']
        first_query = window.setdefault('firstQueryAt', received_at)
        # Competing global PnP proposals are still required. Try the usual
        # shortlist first so acquisition can complete on fresh frames under load.
        quick_acquisition = not window['driver'].started and received_at - first_query < 6.
        tracker.recovery_candidate_limit = tracker.candidate_limit if quick_acquisition else 8
        tracker.current_pixels = None
        tracker.shared_descriptors = descriptors
        try:
            pose = tracker.observe(PolicyFrame(tracker.epoch, sequence, received_at, 960, 540, rgb),
                                   episode_id=tracker.episode, goal_revision=tracker.goal, scene='active')
        finally:
            tracker.shared_descriptors = None
        speed = dict(epoch=pose.capture_epoch, sequence=sequence, received_at=received_at,
                     source_rgb_sha256=pose.source_rgb_sha256, status='accepted',
                     speed_kmh=speed_kmh, confidence=100)
        plan = window['driver'].observe(pose, speed, motion_active=moving)
        return pose, plan

    try:
        for index, target in enumerate(targets):
            workspace = RouteWorkspaces(target.parent, Path(sys.executable))
            binding = dict(id=secrets.token_hex(16), captureEpoch=secrets.token_hex(16),
                           width=960, height=540, sceneConfirmed=True)
            workspace.start_live(target, binding, observation_only=False)
            live = workspace.live
            window = dict(workspace=workspace, target=target, binding=binding)
            windows.append(window)
            tracker = FaggioLocalizer(live['tracker'].route, recovery_candidate_limit=8,
                                      capture_epoch=live['epoch'], episode_id=live['episode'],
                                      goal_revision=live['goal'], clock=time.perf_counter)
            views = reference_rotations(live['geometry_path'], tracker.route, live['geometry_sha256'])
            sliced = json.loads((target / 'input/manifest.json').read_bytes())['diagnosticSource'].get('captureSlice')
            start_seconds = sliced['firstTimestampUs'] / 1e6 if sliced else 0.
            finish = reference_duration if index == len(targets) - 1 else None
            window.update(tracker=tracker, views=views, start=start_seconds,
                          reference=RecordedSpeed(steps, offset=start_seconds, finish=finish,
                                                  smooth=smooth_recorded_speed) if index else reference,
                          gate=FaggioHandoff(overlaps[index]) if index < len(overlaps) else None)
        with sync_playwright() as playwright, ThreadPoolExecutor(max_workers=1) as pool:
            browser = playwright.chromium.launch(channel='chrome', headless=True)
            page = browser.new_page(viewport={'width': 1280, 'height': 720}, device_scale_factor=1)
            scene = conditions.install(page, renderer, desired)
            page.goto(url, wait_until='domcontentloaded', timeout=45000)
            page.wait_for_function(f'() => ({lab.DETAIL_STATE})().ready', timeout=90000)
            resume = page.get_by_role('button', name='Продолжить', exact=True)
            if resume.is_visible():
                resume.click()
            lab.enter_faggio(page, page.locator('canvas').first, resume)
            page.wait_for_timeout(3000)
            scene['actualStart'] = conditions.settle(page, scene, vehicle=True)
            page.screenshot(path=str(output / 'first-browser.png'))
            capture = DriveCapture(page, output, seconds) if record_drive else None
            page.evaluate(OBSERVER)
            page.wait_for_function('sphereLiveObserver.status().sequence >= 2', timeout=6000)
            browser_origin = browser_clock_origin(page)
            lease = BrowserInputLease(page, allow_handbrake=end_handbrake)
            add_input(lease.apply(set()))
            if analog:
                page.evaluate(ANALOG_STEERING)
            started = time.perf_counter()
            def make_driver(window, *, first=False):
                return VehicleRouteFollower(window['tracker'].route, window['reference'], clock=time.perf_counter,
                                            reference_rotations=window['views'], max_seconds=seconds,
                                            max_speed_kmh=speed_cap, pursuit_lookahead_seconds=lookahead,
                                            start_mode='beginning' if first else 'recognized_route')

            active = 0
            windows[0]['driver'] = make_driver(windows[0], first=True)
            last_source_time = None
            phase = 'running'
            save_live()
            sequence = archived = diagnostic_frames = 0
            last_bucket = 0
            last_diagnostic_at = -1.
            archived_first_qualified = False
            try:
                while (tick := time.perf_counter()) - started < seconds:
                    sample = page.evaluate('''async sequence => {
                        const state = sphereFlightLease.poll();
                        const car = window.__world.state(0).car;
                        return {state, kmh:car?.kmh, health:car?.health,
                                pedal:window.sphereFaggioPedalState?.() ?? 0,
                                frame:await sphereLiveObserver.jpeg(sequence)};
                    }''', sequence)
                    add_input(sample['state'])
                    if sample.get('health') != 1000:
                        phase = 'damage_or_vehicle_lost'
                        break
                    if observed := sample.get('frame'):
                        sequence = observed['sequence']
                        # RPC jitter belongs in the separate freshness check.
                        # Derive pose order from the actual capture clock.
                        received_at = browser_origin + observed['observedAtMs'] / 1000
                        raw = base64.b64decode(observed['jpeg'], validate=True)
                        if not 100 <= len(raw) <= 384 * 1024:
                            raise ValueError('Browser JPEG outside live observation bounds')
                        image = cv.imdecode(np.frombuffer(raw, np.uint8), cv.IMREAD_COLOR)
                        if image is None or image.shape != (540, 960, 3):
                            raise ValueError('Unexpected live JPEG geometry')
                        rgb = cv.cvtColor(image, cv.COLOR_BGR2RGB).tobytes()
                        window = windows[active]
                        gate = window['gate']
                        args = (sample.get('kmh'), sequence, received_at, rgb,
                                bool(sample['state']['held'] or sample['pedal']))
                        next_pose = None
                        descriptors = None
                        if gate and last_source_time is not None and last_source_time >= gate.first:
                            upcoming = windows[active + 1]
                            if 'driver' not in upcoming or upcoming['driver'].terminal:
                                upcoming['driver'] = make_driver(upcoming)
                            if np.array_equal(window['tracker'].mask, upcoming['tracker'].mask):
                                descriptors = FrameDescriptors()
                            next_pose = pool.submit(observe, upcoming, *args, descriptors)
                        pose, plan = observe(window, *args, descriptors)
                        recorded_at = source_time(window['driver'], pose, window['start'])
                        if next_pose:
                            incoming_pose, incoming_plan = next_pose.result()
                            incoming_at = source_time(upcoming['driver'], incoming_pose, upcoming['start'])
                            handoff = gate.observe(pose, incoming_pose, recorded_at, incoming_at,
                                source_age_upper_bound(observed, tick, time.perf_counter()), incoming_plan)
                            if handoff and plan['phase'] == 'following':
                                handoffs.append(dict(seconds=tick - started, sequence=sequence, window=active + 1,
                                                     **handoff))
                                active += 1
                                window, gate = upcoming, upcoming['gate']
                                pose, plan, recorded_at = incoming_pose, incoming_plan, incoming_at
                        last_source_time = recorded_at if recorded_at is not None else last_source_time
                        tracker, driver = window['tracker'], window['driver']
                        overlap_exhausted = gate is not None and (plan['phase'] == 'arrived'
                            or last_source_time is not None and last_source_time >= gate.last - .5)
                        age = source_age_upper_bound(observed, tick, time.perf_counter())
                        qualified = (not overlap_exhausted and 0 <= age < 250 and pose.state == 'localized'
                                     and plan['phase'] == 'following' and plan['speedAccepted'])
                        keys = motion_keys(plan, end_handbrake=end_handbrake) if qualified else set()
                        steering = plan['steering'] if qualified else 0.
                        demand = 0.
                        neutral_pedals = not qualified or plan['targetSpeedKmh'] <= .25
                        if analog_pedals:
                            demand = pedals.demand(plan['targetSpeedKmh'], sample['kmh'], tick, qualified=qualified)
                            keys.difference_update({'KeyW', 'KeyS'})
                        if analog:
                            steering *= steering_gain
                            keys.difference_update({'KeyA', 'KeyD'})
                            applied = page.evaluate('''([keys, steer, pedal, reset]) => {
                                const state = sphereFlightLease.apply(keys);
                                sphereFaggioSteering(steer);
                                sphereFaggioPedals(pedal, reset);
                                return state;
                            }''', [sorted(keys), steering, demand, neutral_pedals])
                        else:
                            applied = lease.apply(keys)
                        add_input(applied)
                        dy = probe.next(moving=sample.get('kmh') != 0 or bool(applied['held']) or abs(demand) >= .09,
                                        waiting=plan['phase'] == 'waiting', fresh=0 <= age < 250)
                        if dy:
                            camera_probes.append(dict(seconds=tick - started, dy=dy, applied=pitch(page, dy)))
                        # The rounded map position is sampled after the input decision.
                        position = lab.read_share(page.url)
                        frame_name = None
                        pixels = None
                        fraction = (last_source_time or 0.) / reference_duration if following_jobs else (
                            plan['progressFraction'] or 0.)
                        bucket = int(29 * fraction)
                        diagnostic = not qualified and diagnostic_frames < 10 and tick - started - last_diagnostic_at >= .8
                        first_qualified = qualified and not archived_first_qualified
                        if archived < 48 and (len(rows) < 8 or first_qualified or diagnostic or bucket > last_bucket):
                            frame_name = f'frames/{sequence:06}.jpg'
                            (output / frame_name).write_bytes(raw)
                            archived += 1
                            archived_first_qualified |= qualified
                            last_bucket = max(last_bucket, bucket)
                            if diagnostic:
                                diagnostic_frames += 1
                                last_diagnostic_at = tick - started
                        if ((frame_name or capture) and pose.state in {'localized', 'confirming'}
                                and tracker.current_pixels is not None):
                            pixels = tracker.current_pixels.tolist()
                        rows.append(dict(seconds=tick - started, sequence=sequence, pose=asdict(pose), plan=plan,
                                         window=active, referenceSeconds=recorded_at, referenceProgressFraction=fraction,
                                         sourceAgeMs=age, kmh=sample.get('kmh'), health=sample['health'],
                                         diagnostic=tracker.last_diagnostic, keys=applied['held'], frame=frame_name,
                                         currentInlierPixels=pixels,
                                         sourceBrowserMs=observed['observedAtMs'],
                                         decisionBrowserMs=applied['nowMs'],
                                         requestedAnalogSteering=steering if analog else None,
                                         requestedAnalogPedal=demand if analog_pedals else None,
                                         appliedAnalogPedal=sample['pedal'] if analog_pedals else None,
                                         at=position['at'][:2] if position else None))
                        if len(rows) % 25 == 0:
                            save_live()
                        if overlap_exhausted:
                            phase = 'next_window_handoff_unconfirmed'
                            break
                        if plan['phase'] in {'arrived', 'stopped'}:
                            phase = plan['reason']
                            break
                        if not driver.started and tick - started >= 18:
                            phase = 'startup_confirmation_timeout'
                            break
                    if capture and time.perf_counter() - capture.last_drain >= 7:
                        capture.drain()
                    time.sleep(max(0., 1 / observation_hz - (time.perf_counter() - tick)))
                else:
                    phase = 'time_limit'
            finally:
                add_input(lease.apply(set()))
                if analog:
                    page.evaluate('() => { sphereFaggioSteering(0); sphereFaggioPedals(0, true); }')
                page.evaluate('async () => await sphereLiveObserver.stop()')
                if capture:
                    page.wait_for_timeout(850)
                    capture.finish()
                scene['actualFinish'] = conditions.read(page)
                conditions.verify(scene['actualFinish'], desired, vehicle=phase != 'damage_or_vehicle_lost')
                page.screenshot(path=str(output / 'last-browser.png'))
                browser.close()
    except BaseException as error:
        phase, failure = 'error', f'{type(error).__name__}: {error}'
        raise
    finally:
        for window in windows:
            window['workspace'].stop_live(window['target'], {'id': window['binding']['id']})
        save()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('job', 'record', 'renderer', 'output'):
        parser.add_argument(f'--{name}', required=True, type=Path)
    parser.add_argument('--parent-record', type=Path, help='bound original reference for its first video slice')
    parser.add_argument('--next-job', type=Path, action='append', default=[],
                        help='consecutive map for the same original recording, in playback order')
    parser.add_argument('--seconds', type=int, default=120)
    parser.add_argument('--speed-cap', type=int, default=15)
    parser.add_argument('--analog', action='store_true', help='use the native gamepad steering axis')
    parser.add_argument('--lookahead', type=float, help='recorded seconds used for the pursuit target')
    parser.add_argument('--steering-gain', type=float, default=1., help='calibrate the native steering axis')
    parser.add_argument('--observation-hz', type=int, choices=(5, 8), default=5,
                        help='compare fixed request cadences under the same 250 ms freshness checks')
    parser.add_argument('--record-drive', action='store_true', help='archive continuous live canvas footage')
    parser.add_argument('--end-handbrake', action='store_true', help='use the native parking brake at a zero speed target')
    parser.add_argument('--analog-pedals', action='store_true', help='regulate speed through the native analog triggers')
    parser.add_argument('--coast-first', action='store_true', help='test a coast band before braking')
    parser.add_argument('--smooth-recorded-speed', action='store_true', help='test a median-filtered speed reference')
    parser.add_argument('--report-roads', type=Path, help='generate reports with this inspected road graph')
    parser.add_argument('--report-teacher', type=Path, help='include this native road reference in the reports')
    args = parser.parse_args()
    if bool(args.report_roads) != bool(args.report_teacher):
        parser.error('Supply both report inputs to generate reports after the drive')
    if args.analog_pedals and not (args.analog and args.end_handbrake):
        parser.error('Analog pedals require analog steering and a terminal handbrake')
    if args.coast_first and not args.analog_pedals:
        parser.error('Coast-first testing requires analog pedals')
    if args.next_job and (not args.parent_record or not args.analog_pedals or len(args.next_job) > 7):
        parser.error('Windowed replays need the parent recording, analog pedals and at most eight maps')
    output = args.output.resolve()
    if (not output.is_relative_to(REPO / '.local-pilot') or not 60 <= args.seconds <= (660 if args.next_job else 360)
            or not 1 <= args.speed_cap <= 25 or not 1. <= args.steering_gain <= 2.8
            or (args.steering_gain != 1. and not args.analog)):
        parser.error('Use a local pilot output, 60–360 seconds (660 with windows), 1–25 km/h and analog steering gain 1–2.8')
    follow(args.job.resolve(), args.record.resolve(), args.renderer.resolve(), output,
           seconds=args.seconds, speed_cap=args.speed_cap, analog=args.analog, lookahead=args.lookahead,
           steering_gain=args.steering_gain, parent_record=args.parent_record.resolve() if args.parent_record else None,
           observation_hz=args.observation_hz, record_drive=args.record_drive, end_handbrake=args.end_handbrake,
           analog_pedals=args.analog_pedals, following_jobs=tuple(path.resolve() for path in args.next_job),
           coast_first=args.coast_first, smooth_recorded_speed=args.smooth_recorded_speed)
    if args.report_roads:
        from scripts.pilot.browser_route_lab.plot_faggio import generate

        generate(args.report_roads, args.report_teacher, output)


if __name__ == '__main__':
    main()

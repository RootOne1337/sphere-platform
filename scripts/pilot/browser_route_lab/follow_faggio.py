"""Drive the solo browser Faggio using Sphere poses and native speed readings."""

from __future__ import annotations

import argparse
import base64
import json
import secrets
import sys
import time
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from urllib.parse import urlencode

from scripts.pilot.atomic_json import write_json
from scripts.pilot.browser_route_lab import capture_world as lab
from scripts.pilot.browser_route_lab import conditions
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


class RecordedSpeed:
    def __init__(self, steps):
        import numpy as np

        self.np = np
        self.seconds = np.array([row['seconds'] for row in steps], float)
        self.kmh = np.array([row['speed'] * 3.6 for row in steps], float)
        if (len(steps) < 2 or not np.isfinite(self.seconds).all() or (np.diff(self.seconds) <= 0).any()
                or not np.isfinite(self.kmh).all() or ((self.kmh < 0) | (self.kmh > 350)).any()):
            raise ValueError('Invalid recorded Faggio speed samples')

    def sample(self, ticks):
        return float(self.np.interp(ticks / 90000, self.seconds, self.kmh))

    def preview(self, ticks, horizon_ticks):
        return min(self.sample(ticks + offset * horizon_ticks / 4) for offset in range(1, 5))


def motion_keys(plan):
    keys = {'throttle': {'KeyW'}, 'brake': {'KeyS'}, 'coast': set()}[plan['pedal']]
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
    const neutral = {pressed:false, touched:false, value:0};
    const pad = {id:'Sphere Lab', index:0, connected:true, mapping:'standard',
                 axes:[0,0,0,0], buttons:Array(17).fill(neutral)};
    Object.defineProperty(navigator, 'getGamepads', {value:() => {
        const now = performance.now(), age = sphereLiveObserver.status().ageMs;
        pad.axes[0] = document.pointerLockElement && now < deadline &&
                      Number.isFinite(age) && age >= 0 && age < 250 ? axis : 0;
        return [pad];
    }});
    window.sphereFaggioSteering = value => {
        if (!Number.isFinite(value) || Math.abs(value) > 1) throw new Error('Invalid lab steering');
        // The native viewer applies a radial .16 dead zone before steering.
        axis = value === 0 ? 0 : .84 * value + .16 * Math.sign(value);
        deadline = performance.now() + 250;
    };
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


def follow(job, record, renderer, output, *, seconds, speed_cap, analog=False, lookahead=None, steering_gain=1.,
           parent_record=None, observation_hz=5):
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
    reference = RecordedSpeed(steps if reference_end is None else [r for r in steps if r['seconds'] <= reference_end])
    output.mkdir(parents=True, exist_ok=False)
    (output / 'frames').mkdir()
    target = output / 'jobs' / secrets.token_hex(16)
    proof = snapshot(job, target, secrets.token_hex(32))
    workspace = RouteWorkspaces(target.parent, Path(sys.executable))
    binding = dict(id=secrets.token_hex(16), captureEpoch=secrets.token_hex(16),
                   width=960, height=540, sceneConfirmed=True)
    rows, inputs, camera_probes = [], [], []
    probe = StationaryPitchProbe()
    phase, failure, scene = 'setup', None, None
    speed_sha = file_sha(speed_path)
    runtime_hashes = {name: file_sha(REPO / name) for name in (
        *RUNTIME_FILES, 'motor_worker/vehicle_route.py', 'motor_worker/route_confirmation.py',
        'scripts/pilot/browser_route_lab/follow_faggio.py',
    )}

    def save():
        write_json(output / 'progress.json', dict(
            schema='sphere-browser-faggio-closed-loop-v1', phase=phase, failure=failure,
            reference=str(speed_record), cameraReference=str(record), referenceEndSeconds=reference_end,
            job=str(job), secondsLimit=seconds, speedCapKmh=speed_cap,
            observationHz=observation_hz,
            referenceSpeedSha256=speed_sha,
            sourceHashes=proof['sourceHashes'], sourceUnchanged=hashes_unchanged(job, proof['sourceHashes']),
            runtimeHashes=runtime_hashes, runtimeUnchanged=hashes_unchanged(REPO, runtime_hashes),
            conditions=scene, poseInput='live canvas JPEG', speedInput='viewer native speed only',
            localizationPolicy='experimental_sparse_anchored_3of5_verified_subpixel',
            steeringPolicy='analog_vehicle_plan' if analog else 'keyboard_vehicle_plan',
            pursuitLookaheadSeconds=lookahead, nativeSteeringGain=steering_gain if analog else None,
            coordinatesUsedForControl=False, diagnosticCoordinates='rounded viewer URL',
            nativeHealthIsAbortOnly=True, androidActions=0,
            observations=rows, inputs=inputs, stationaryCameraProbes=camera_probes,
            reasons=dict(Counter(row['plan']['reason'] for row in rows)),
        ))

    def add_input(state):
        inputs.extend(state['events'])

    params = {name: ','.join(map(str, scenario[name])) for name in ('at', 'to')}
    url = f'{lab.WORLD}?{urlencode(dict(params, m="f", car="462.52.39.0.", probe="1"), safe=",")}'
    try:
        workspace.start_live(target, binding, observation_only=False)
        live = workspace.live
        tracker = FaggioLocalizer(live['tracker'].route, recovery_candidate_limit=8,
                                  capture_epoch=live['epoch'], episode_id=live['episode'],
                                  goal_revision=live['goal'], clock=time.perf_counter)
        views = reference_rotations(live['geometry_path'], tracker.route, live['geometry_sha256'])
        with sync_playwright() as playwright:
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
            page.evaluate(OBSERVER)
            page.wait_for_function('sphereLiveObserver.status().sequence >= 2', timeout=6000)
            lease = BrowserInputLease(page)
            add_input(lease.apply(set()))
            if analog:
                page.evaluate(ANALOG_STEERING)
            started = time.perf_counter()
            driver = VehicleRouteFollower(tracker.route, reference, clock=time.perf_counter,
                                          reference_rotations=views, max_seconds=seconds,
                                          max_speed_kmh=speed_cap, pursuit_lookahead_seconds=lookahead)
            phase = 'running'
            save()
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
                                frame:await sphereLiveObserver.jpeg(sequence)};
                    }''', sequence)
                    add_input(sample['state'])
                    if sample.get('health') != 1000:
                        phase = 'damage_or_vehicle_lost'
                        break
                    if observed := sample.get('frame'):
                        sequence = observed['sequence']
                        received_at = tick - observed['ageAtReadMs'] / 1000
                        raw = base64.b64decode(observed['jpeg'], validate=True)
                        if not 100 <= len(raw) <= 384 * 1024:
                            raise ValueError('Browser JPEG outside live observation bounds')
                        image = cv.imdecode(np.frombuffer(raw, np.uint8), cv.IMREAD_COLOR)
                        if image is None or image.shape != (540, 960, 3):
                            raise ValueError('Unexpected live JPEG geometry')
                        rgb = cv.cvtColor(image, cv.COLOR_BGR2RGB).tobytes()
                        tracker.current_pixels = None
                        pose = tracker.observe(PolicyFrame(live['epoch'], sequence, received_at, 960, 540, rgb),
                                               episode_id=live['episode'], goal_revision=live['goal'], scene='active')
                        speed = dict(epoch=pose.capture_epoch, sequence=sequence, received_at=received_at,
                                     source_rgb_sha256=pose.source_rgb_sha256, status='accepted',
                                     speed_kmh=sample.get('kmh'), confidence=100)
                        plan = driver.observe(pose, speed, motion_active=bool(sample['state']['held']))
                        age = source_age_upper_bound(observed, tick, time.perf_counter())
                        qualified = (0 <= age < 250 and pose.state == 'localized'
                                     and plan['phase'] == 'following' and plan['speedAccepted'])
                        keys = motion_keys(plan) if qualified else set()
                        steering = plan['steering'] if qualified else 0.
                        if analog:
                            steering *= steering_gain
                            keys.difference_update({'KeyA', 'KeyD'})
                            applied = page.evaluate('''([keys, steer]) => {
                                const state = sphereFlightLease.apply(keys);
                                sphereFaggioSteering(steer);
                                return state;
                            }''', [sorted(keys), steering])
                        else:
                            applied = lease.apply(keys)
                        add_input(applied)
                        dy = probe.next(moving=sample.get('kmh') != 0 or bool(applied['held']),
                                        waiting=plan['phase'] == 'waiting', fresh=0 <= age < 250)
                        if dy:
                            camera_probes.append(dict(seconds=tick - started, dy=dy, applied=pitch(page, dy)))
                        # The rounded map position is sampled after the input decision.
                        position = lab.read_share(page.url)
                        frame_name = None
                        pixels = None
                        bucket = int(29 * (plan['progressFraction'] or 0.))
                        diagnostic = not qualified and diagnostic_frames < 10 and tick - started - last_diagnostic_at >= .8
                        first_qualified = qualified and not archived_first_qualified
                        if archived < 48 and (len(rows) < 8 or first_qualified or diagnostic or bucket > last_bucket):
                            frame_name = f'frames/{sequence:06}.jpg'
                            (output / frame_name).write_bytes(raw)
                            if pose.state in {'localized', 'confirming'} and tracker.current_pixels is not None:
                                pixels = tracker.current_pixels.tolist()
                            archived += 1
                            archived_first_qualified |= qualified
                            last_bucket = max(last_bucket, bucket)
                            if diagnostic:
                                diagnostic_frames += 1
                                last_diagnostic_at = tick - started
                        rows.append(dict(seconds=tick - started, sequence=sequence, pose=asdict(pose), plan=plan,
                                         sourceAgeMs=age, kmh=sample.get('kmh'), health=sample['health'],
                                         diagnostic=tracker.last_diagnostic, keys=applied['held'], frame=frame_name,
                                         currentInlierPixels=pixels,
                                         decisionBrowserMs=applied['nowMs'],
                                         requestedAnalogSteering=steering if analog else None,
                                         at=position['at'][:2] if position else None))
                        if len(rows) % 25 == 0:
                            save()
                        if plan['phase'] in {'arrived', 'stopped'}:
                            phase = plan['reason']
                            break
                        if not driver.started and tick - started >= 18:
                            phase = 'startup_confirmation_timeout'
                            break
                    time.sleep(max(0., 1 / observation_hz - (time.perf_counter() - tick)))
                else:
                    phase = 'time_limit'
            finally:
                add_input(lease.apply(set()))
                if analog:
                    page.evaluate('sphereFaggioSteering(0)')
                page.evaluate('async () => await sphereLiveObserver.stop()')
                scene['actualFinish'] = conditions.read(page)
                conditions.verify(scene['actualFinish'], desired, vehicle=phase != 'damage_or_vehicle_lost')
                page.screenshot(path=str(output / 'last-browser.png'))
                browser.close()
    except BaseException as error:
        phase, failure = 'error', f'{type(error).__name__}: {error}'
        raise
    finally:
        if workspace.live:
            workspace.stop_live(target, {'id': binding['id']})
        save()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('job', 'record', 'renderer', 'output'):
        parser.add_argument(f'--{name}', required=True, type=Path)
    parser.add_argument('--parent-record', type=Path, help='bound original reference for its first video slice')
    parser.add_argument('--seconds', type=int, default=120)
    parser.add_argument('--speed-cap', type=int, default=15)
    parser.add_argument('--analog', action='store_true', help='use the native gamepad steering axis')
    parser.add_argument('--lookahead', type=float, help='recorded seconds used for the pursuit target')
    parser.add_argument('--steering-gain', type=float, default=1., help='calibrate the native steering axis')
    parser.add_argument('--observation-hz', type=int, choices=(5, 8), default=5,
                        help='compare fixed request cadences under the same 250 ms freshness checks')
    parser.add_argument('--report-roads', type=Path, help='generate reports with this inspected road graph')
    parser.add_argument('--report-teacher', type=Path, help='include this native road reference in the reports')
    args = parser.parse_args()
    if bool(args.report_roads) != bool(args.report_teacher):
        parser.error('Supply both report inputs to generate reports after the drive')
    output = args.output.resolve()
    if (not output.is_relative_to(REPO / '.local-pilot') or not 60 <= args.seconds <= 360
            or not 1 <= args.speed_cap <= 25 or not 1. <= args.steering_gain <= 2.8
            or (args.steering_gain != 1. and not args.analog)):
        parser.error('Use a local pilot output, 60–360 seconds, 1–25 km/h and analog steering gain 1–2.8')
    follow(args.job.resolve(), args.record.resolve(), args.renderer.resolve(), output,
           seconds=args.seconds, speed_cap=args.speed_cap, analog=args.analog, lookahead=args.lookahead,
           steering_gain=args.steering_gain, parent_record=args.parent_record.resolve() if args.parent_record else None,
           observation_hz=args.observation_hz)
    if args.report_roads:
        from scripts.pilot.browser_route_lab.plot_faggio import generate

        generate(args.report_roads, args.report_teacher, output)


if __name__ == '__main__':
    main()

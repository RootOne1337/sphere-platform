"""Drive the solo browser Faggio using Sphere poses and explicit pace sources."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import secrets
import sys
import time
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, suppress
from dataclasses import asdict, replace
from pathlib import Path
from urllib.parse import urlencode

from scripts.pilot.atomic_json import write_json
from scripts.pilot.browser_route_lab import capture_world as lab
from scripts.pilot.browser_route_lab import conditions
from scripts.pilot.browser_route_lab.faggio_camera_probe import capture_stationary_camera_probe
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
    render_camera_for_frame,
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
    if end_handbrake and (plan.get('terminalBrake') or
            plan.get('targetSpeedKmh', plan.get('targetVisualPace')) == 0 and plan['pedal'] == 'brake'):
        keys = {'Space'}
    steering = plan['steering']
    if abs(steering) >= .07:
        keys.add('KeyD' if steering > 0 else 'KeyA')
    return keys


def input_blocked_by(pose, plan, age_ms, *, overlap_exhausted):
    """Return the first failed host input gate in decision order."""
    if overlap_exhausted:
        return 'overlap_exhausted'
    if not 0 <= age_ms < 250:
        return 'source_age'
    if pose.state != 'localized':
        return 'pose'
    if plan['phase'] != 'following':
        return 'plan'
    if not plan['speedAccepted']:
        return 'speed'
    return None


def reserve_next_frame(pose, age_ms, *, used_reserve, burst, misses):
    """Return to primary promptly and leave room for an actual fresh solve."""
    if used_reserve:
        burst += 1
        misses = misses + 1 if pose.state == 'unknown' else 0
        return burst < 5 and misses < 2, burst, misses
    retry = (0 <= age_ms < 250 and pose.state == 'unknown'
             and pose.reason not in {'route_observation_gap', 'route_repeated_rgb_not_independent'})
    return retry, 0, 0


def full_throttle_keys(keys, target_pace, *, qualified):
    """Maximum native gas for the solo-browser stress pass."""
    return (keys - {'KeyW', 'KeyS'}) | ({'KeyW'} if qualified and target_pace > .25 else set())


def reference_source(record, parent_record, *, visual_slice=False):
    """A first-window replay uses its verified parent only for setup and speed."""
    receipt = json.loads((record / 'capture.json').read_bytes())
    partition = receipt.get('captureSlice')
    if partition is None:
        if parent_record is not None:
            raise ValueError('An unpartitioned recording already supplies its own speed')
        return receipt, record, None
    if parent_record is not None and visual_slice and partition.get('firstFrameIndex') != 0:
        return isolated_slice_source(record, parent_record)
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


def isolated_slice_source(record, parent_record):
    """Prove an interior video slice and use the recorded camera only to place the test vehicle."""
    from scripts.pilot.browser_route_lab.limits import MAX_VIDEO_BYTES
    from scripts.pilot.browser_route_lab.relight_capture import read_receipt

    receipt, _ = read_receipt(record)
    parent, parent_sha = read_receipt(parent_record)
    partition = receipt['captureSlice']
    first, last = partition.get('firstFrameIndex'), partition.get('lastFrameIndex')
    if (type(first) is not int or type(last) is not int or not 0 < first < last < len(parent['frames'])
            or partition.get('sourceCaptureReceiptSha256') != parent_sha
            or partition.get('sourceVideoSha256') != parent.get('videoSha256')
            or parent.get('captureSlice') is not None
            or any(receipt.get(field) != parent.get(field) for field in
                   ('view', 'canvasFraming', 'sourceWidth', 'sourceHeight', 'conditions'))):
        raise ValueError('Isolated slice does not match its original capture')
    frames = parent['frames'][first:last + 1]
    first_us, last_us = frames[0]['timestampUs'], frames[-1]['timestampUs']
    if (partition.get('firstTimestampUs') != first_us or partition.get('lastTimestampUs') != last_us
            or len(receipt['frames']) != len(frames)
            or any(child['timestampUs'] != original['timestampUs'] - first_us
                   or child['key'] != original['key'] or child['bytes'] != original['bytes']
                   for child, original in zip(receipt['frames'], frames, strict=True))):
        raise ValueError('Isolated slice frames do not match the source index')
    parent_video, slice_video = parent_record / 'video.h264', record / 'video.h264'
    parent_size = sum(row['bytes'] for row in parent['frames'])
    slice_size = sum(row['bytes'] for row in frames)
    if (parent_size != parent_video.stat().st_size or parent_size > MAX_VIDEO_BYTES
            or slice_size != slice_video.stat().st_size or file_sha(parent_video) != parent['videoSha256']):
        raise ValueError('Isolated slice video or parent extent is invalid')
    expected = hashlib.sha256()
    with parent_video.open('rb') as video:
        video.seek(sum(row['bytes'] for row in parent['frames'][:first]))
        remaining = slice_size
        while remaining:
            chunk = video.read(min(remaining, 1024 * 1024))
            if not chunk:
                raise ValueError('Isolated slice extends beyond its source video')
            expected.update(chunk)
            remaining -= len(chunk)
    if expected.hexdigest() != receipt['videoSha256'] or file_sha(slice_video) != receipt['videoSha256']:
        raise ValueError('Isolated slice bytes do not match the original capture')
    placement = recorded_placement(frames[0])
    return dict(parent, scenario=dict(parent['scenario'], **placement)), parent_record, (last_us - first_us) / 1e6


def recorded_placement(frame):
    placement = lab.read_share(frame.get('shareUrl', ''))
    if (placement is None or any(len(point) != 3 or not all(map(math.isfinite, point))
                                for point in placement.values())
            or math.dist(placement['at'][:2], placement['to'][:2]) < 1.):
        raise ValueError('The checkpoint frame has no usable browser placement')
    return placement


def lab_checkpoint(receipt, overlaps, frame_index):
    """Read a placement from the teacher capture for an isolated test start."""
    frames = receipt['frames']
    if not overlaps or not 0 < frame_index < len(frames) - 1:
        raise ValueError('A lab checkpoint needs an interior frame of the verified route chain')
    frame = frames[frame_index]
    placement = recorded_placement(frame)
    seconds = frame['timestampUs'] / 1e6
    window = sum(seconds >= overlap['firstSharedSeconds'] for overlap in overlaps)
    return dict(frameIndex=frame_index, referenceSeconds=seconds, window=window,
                requestedPlacement=placement)


class StationaryPitchProbe:
    """Ask for a small native camera change while the scooter is stopped."""

    OFFSETS = (3, 6, 9, 12, 9, 6, 3, 0, -3, -6, -9, -12, -9, -6, -3, 0)

    def __init__(self, *, sweeps=1):
        self.steps = 0
        self.offset = 0
        self.sweeps = sweeps

    def next(self, *, moving, waiting, fresh):
        if moving or not waiting or not fresh or self.steps >= len(self.OFFSETS) * self.sweeps:
            return 0
        wanted = self.OFFSETS[self.steps % len(self.OFFSETS)]
        self.steps += 1
        delta = wanted - self.offset
        self.offset = wanted
        return delta


class StationaryImageEvidence:
    """Bounded background-change check for the camera probe during recovery."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.at, self.image, self.stable_intervals = None, None, 0

    def observe(self, image, at, *, eligible):
        if not eligible:
            self.reset()
            return False
        if self.at is not None and 0 < at - self.at < .45:
            return False
        import cv2 as cv
        import numpy as np

        gray = cv.cvtColor(cv.resize(image, (240, 135), interpolation=cv.INTER_AREA), cv.COLOR_BGR2GRAY)
        # Drop screen margins and require low change across most tiles,
        # leaving room for local motion in the scene.
        center = gray[21:121, 20:220]
        if self.at is None or not .45 <= at - self.at <= .75:
            self.stable_intervals = 0
        else:
            tiles = cv.absdiff(center, self.image).reshape(5, 20, 5, 40)
            change = float(np.percentile(tiles.mean(axis=(1, 3)), 80))
            self.stable_intervals = self.stable_intervals + 1 if change < 2. else 0
        self.at, self.image = at, center
        return self.stable_intervals >= 2


class RecoveryObservationWindow:
    """Retain distinct unusable pose observations during a short neutral interval."""

    MAX_AGE_SECONDS = 1.5
    LOSS_REASONS = frozenset({
        'route_pose_not_verified', 'route_pose_discontinuity',
        'route_progress_ambiguous', 'route_outside_observed_corridor',
    })

    def __init__(self):
        self.observations = deque(maxlen=8)

    def observe(self, pose, *, fresh, neutral_wait):
        if not neutral_wait:
            self.observations.clear()
            return 0
        at = pose.received_at
        while self.observations and at - self.observations[0][0] > self.MAX_AGE_SECONDS:
            self.observations.popleft()
        if fresh and (pose.state == 'confirming' or pose.reason in self.LOSS_REASONS):
            digest = pose.source_rgb_sha256
            if all(digest != previous for _, previous in self.observations):
                self.observations.append((at, digest))
        return len(self.observations)


ANALOG_STEERING = r"""(releaseBrakePromptly = false) => {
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
    window.sphereFaggioSteering = (value, sourceDeadline) => {
        if (!Number.isFinite(value) || Math.abs(value) > 1) throw new Error('Invalid lab steering');
        // The native viewer applies a radial .16 dead zone before steering.
        axis = value === 0 ? 0 : .84 * value + .16 * Math.sign(value);
        deadline = Math.min(performance.now() + 250, sourceDeadline ?? Infinity);
    };
    window.sphereFaggioPedals = (value, reset) => {
        if (!Number.isFinite(value) || Math.abs(value) > 1) throw new Error('Invalid lab pedal demand');
        demand = reset ? 0 : value;
        if (reset || (releaseBrakePromptly && pedal < 0 && demand >= 0)) pedal = 0;
    };
    window.sphereFaggioPedalState = () => fresh(performance.now()) && Math.abs(pedal) >= .09 ? pedal : 0;
    window.sphereFaggioAnalogStatus = () => ({
        acknowledgedAtMs:performance.now(), leaseDeadlineMs:deadline,
        pointerLocked:!!document.pointerLockElement, latestSourceAgeMs:sphereLiveObserver.status().ageMs,
        latchedSteeringAxis:axis, latchedPedalDemand:demand, smoothedPedalState:pedal,
    });
    window.dispatchEvent(new Event('gamepadconnected'));
}"""


APPLY_ANALOG_CONTROL = r"""([keys, steer, pedal, reset, observedAt, diagnostics, requireCar, bindLeaseToFrame]) => {
    const checkedAtMs = performance.now();
    const age = checkedAtMs - observedAt;
    const fresh = age >= 0 && age < 250;
    const car = diagnostics ? window.__world.state(0).car : null;
    const vehicleLost = requireCar && !car;
    const apply = fresh && !vehicleLost;
    const state = sphereFlightLease.apply(apply ? keys : []);
    sphereFaggioSteering(apply ? steer : 0, bindLeaseToFrame ? observedAt + 250 : undefined);
    sphereFaggioPedals(apply ? pedal : 0, !apply || reset);
    const status = window.sphereFaggioAnalogStatus();
    return {...state, kmh:car?.kmh, health:car?.health, rejectedLate:!fresh, vehicleLost,
            analogAcknowledgement:{checkedAtMs, sourceAgeMs:age,
                blockedBy:!fresh ? 'source_age' : vehicleLost ? 'vehicle_missing' : null, ...status}};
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

    def __init__(self, page, output, seconds, *, fit_canvas=False):
        self.page, self.output = page, output
        self.partial = output / 'live-drive.h264.part'
        page.evaluate(lab.CAPTURE_JS, dict(selector='canvas', seconds=seconds + 8,
                                          fps=24, width=960, height=540, fitCanvas=fit_canvas,
                                          maxBytes=max(192, seconds) * 1024**2))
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


def require_same_reference(native, sparse, geometry_sha):
    """Keep both solvers in the same measured source views and coordinates."""
    if (native.source_geometry_sha256 != geometry_sha
            or native.source_capture_sha256 != sparse.source_capture_sha256
            or native.profile != sparse.profile
            or native.intrinsics != sparse.intrinsics
            or native.camera_trace != sparse.camera_trace
            or native.source_seconds != sparse.source_seconds
            or native.source_frame_indices != sparse.source_frame_indices
            or native.reference_rgb_sha256 != sparse.reference_rgb_sha256):
        raise ValueError("Reference LK must use the same measured source geometry and views")



def follow(job, record, renderer, output, *, seconds, speed_cap, analog=False, lookahead=None, steering_gain=1.,
           parent_record=None, observation_hz=5, record_drive=False, end_handbrake=False, analog_pedals=False,
           following_jobs=(), coast_first=False, smooth_recorded_speed=False, visual_pace_limit=None,
           refresh_headroom=False, full_throttle_stress=False, strict_descriptor_ratio=False, heading_preview=False,
           renderer_fallback=(), reference_lk_maps=(),
           descriptor_refresh_seconds=.8, reference_neighborhood=False, reference_temporal=False,
           reference_refresh_seconds=.8, reference_distinct_support=False, reference_loss_context=False,
           reference_recovery_jobs=(), constrain_pose_candidates=False, prefer_early_overlap=False,
           warm_primary_at_handoff=False, refresh_weak_flow=False, rescue_spatial_support=False,
           camera_diagnostic=False, full_frame_reserve=None, retry_primary_after_native_loss=False,
           lab_start_frame=None, stationary_acquisition=False, corridor_correction=False,
           bounded_reference_refresh=False, replenish_reference_anchors=False, startup_reference_ambiguity_check=False,
           reference_midpoints=(), archive_receiver_window=None, camera_probe_after_reference=None,
           two_frame_reference_refresh=False, smooth_visual_drive=False, straight_visual_pace=False,
           live_conditions=None):
    if straight_visual_pace and not smooth_visual_drive:
        raise ValueError('Straight visual pace requires the smooth visual driving policy')
    if camera_probe_after_reference is not None and (
        not (camera_diagnostic and analog and analog_pedals and following_jobs)
        or not math.isfinite(camera_probe_after_reference) or camera_probe_after_reference < 0
    ):
        raise ValueError('Stationary loss probes require camera diagnostics, the analog route chain and a finite time')
    if archive_receiver_window is not None:
        start, stop = archive_receiver_window
        if not record_drive or not 0 <= start < stop <= seconds or stop - start > 30:
            raise ValueError('Receiver archive requires drive recording and a window of up to 30 seconds')
    from scripts.pilot.route_cpu_runtime import initialize_route_cpu_runtime

    initialize_route_cpu_runtime()
    import cv2 as cv
    import numpy as np
    from playwright.sync_api import TimeoutError as PlaywrightTimeout
    from playwright.sync_api import sync_playwright

    from motor_worker.policy import PolicyFrame
    from motor_worker.route_confirmation import (
        ReferenceLKConfirmationLocalizer,
        _BoundedConfirmationMixin,
    )
    from motor_worker.route_reference_lk import ReferenceLKRoute
    from motor_worker.route_reference_view import reference_rotations
    from motor_worker.route_tracking import AnchoredRouteLocalizer
    from motor_worker.vehicle_route import VehicleRouteFollower
    from scripts.pilot.browser_route_lab.faggio_visual_pace import (
        ReachablePoseCandidates,
        RecordedHeadingPreview,
        VisualPace,
        VisualPaceFollower,
    )
    from scripts.pilot.route_workspace import RouteWorkspaces

    pace_profile = VisualPace
    if straight_visual_pace:
        from scripts.pilot.browser_route_lab.faggio_straight_pace import StraightVisualPace

        pace_profile = StraightVisualPace

    visual_only = visual_pace_limit is not None
    if smooth_visual_drive and not (visual_only and analog and analog_pedals and coast_first
                                   and end_handbrake and not full_throttle_stress):
        raise ValueError('Smooth driving requires coast-first analog visual control')
    require_vehicle = visual_only
    if stationary_acquisition and not visual_only:
        raise ValueError('Stationary acquisition requires visual pace')
    if corridor_correction and not (visual_only and analog and analog_pedals and not full_throttle_stress):
        raise ValueError('Corridor correction requires visual pace and analog pedals and steering')
    if bounded_reference_refresh and not (visual_only and reference_temporal):
        raise ValueError('Bounded refresh requires visual pace and temporal reference tracking')
    if two_frame_reference_refresh and not bounded_reference_refresh:
        raise ValueError('Two-frame refresh requires bounded reference refresh')
    if replenish_reference_anchors and not (visual_only and reference_temporal):
        raise ValueError('Reference replenishment requires visual pace and temporal reference tracking')
    if startup_reference_ambiguity_check and not (visual_only and (reference_neighborhood or reference_temporal)):
        raise ValueError('Startup ambiguity check requires visual pace and native neighborhood search')
    if corridor_correction:
        from scripts.pilot.browser_route_lab.faggio_corridor import adjust_corridor_control

    class FaggioVisualPaceFollower(VisualPaceFollower):
        ALLOW_PENDING_SPEED_STARTUP = stationary_acquisition

    class FaggioLocalizer(ReachablePoseCandidates, _BoundedConfirmationMixin, AnchoredRouteLocalizer):
        """Exercise the existing measured confirmation policy on a legacy sparse map."""

        DESCRIPTOR_MATCH_RATIO = .68 if strict_descriptor_ratio else AnchoredRouteLocalizer.DESCRIPTOR_MATCH_RATIO
        MAX_DESCRIPTOR_AGE = descriptor_refresh_seconds
        REFRESH_WEAK_FLOW = refresh_weak_flow
        SPATIAL_RESCUE_RADIUS = 5 if rescue_spatial_support else 0
        MIN_FLOW_INLIERS = (VehicleRouteFollower.MIN_POSE_INLIERS if visual_only
                            else AnchoredRouteLocalizer.MIN_FLOW_INLIERS)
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

    reference_solver = ReferenceLKConfirmationLocalizer
    if reference_refresh_seconds not in (.8, 1.6) or (reference_refresh_seconds != .8 and not reference_temporal):
        raise ValueError('The native reference refresh comparison requires temporal reference tracking')
    if reference_distinct_support and not reference_temporal:
        raise ValueError('The distinct support experiment requires temporal reference tracking')
    if reference_loss_context and not reference_temporal:
        raise ValueError('The loss reference experiment requires temporal reference tracking')
    if reference_temporal:
        from scripts.pilot.browser_route_lab.reference_temporal import ReferenceTemporalLocalizer

        reference_solver = ReferenceTemporalLocalizer
    elif reference_neighborhood:
        from scripts.pilot.browser_route_lab.reference_neighborhood import (
            ReferenceNeighborhoodLocalizer,
        )

        reference_solver = ReferenceNeighborhoodLocalizer

    class FaggioReferenceLocalizer(ReachablePoseCandidates, reference_solver):
        current_pixels = None
        DESCRIPTOR_MATCH_RATIO = FaggioLocalizer.DESCRIPTOR_MATCH_RATIO
        MAX_REFERENCE_AGE = reference_refresh_seconds
        REQUIRE_DISTINCT_SUPPORT = reference_distinct_support
        CHECK_LOSS_REFERENCE = reference_loss_context
        CHECK_START_AMBIGUITY = startup_reference_ambiguity_check
        ALLOW_REFRESH_BRIDGE = bounded_reference_refresh
        MAX_REFRESH_BRIDGE_ATTEMPTS = 2 if two_frame_reference_refresh else 1
        ALLOW_SEEDED_REFRESH = replenish_reference_anchors

        def _solve(self, *args):
            solved = super()._solve(*args)
            if solved is not None:
                self.current_pixels = next((pixels for proposal, _, pixels in self._verified_current
                    if proposal[0] is solved[0] and proposal[1] is solved[1]), None)
            return solved

    receipt, speed_record, reference_end = reference_source(
        record, parent_record, visual_slice=visual_only and camera_diagnostic and not following_jobs)
    from scripts.pilot.browser_route_lab.pipeline import capture_geometry

    width, height = capture_geometry(receipt)
    framing = receipt.get('canvasFraming')
    if framing == 'full':
        raise ValueError('Use a 960×540 fit of the uncropped source for visual localization')
    fit_source = (receipt['sourceWidth'], receipt['sourceHeight']) if framing == 'fit' else None
    if visual_only and not (analog and analog_pedals and end_handbrake):
        raise ValueError('Visual pace requires the analog input adapter')
    if full_throttle_stress and (not visual_only or coast_first):
        raise ValueError('Full throttle stress requires visual pace and a separate run from coast-first')
    if strict_descriptor_ratio and not visual_only:
        raise ValueError('Strict descriptor ratio requires the visual-pace experiment')
    if heading_preview and not visual_only:
        raise ValueError('Recorded heading preview requires the visual-pace experiment')
    if constrain_pose_candidates and not visual_only:
        raise ValueError('The pose candidate motion envelope requires visual pace')
    manifest = json.loads((job / 'input/manifest.json').read_bytes())
    scenario = receipt['scenario']
    reference_conditions = scenario['conditions']
    if (receipt['view'] != lab.FAGGIO_VIEW or reference_conditions != dict(hour=12, weatherId=0, headlights=False)
            or manifest['diagnosticSource']['captureReceiptSha256'] != file_sha(record / 'capture.json')
            or (manifest['config']['width'], manifest['config']['height']) != (width, height)):
        raise ValueError('Expected a bound daylight Faggio recording')
    desired = reference_conditions if live_conditions is None else live_conditions
    conditions.validate_conditions(desired)
    speed_path = speed_record / 'teacher-progress.json'
    steps = [] if visual_only else json.loads(speed_path.read_bytes())['steps']
    jobs = (job, *following_jobs)
    if full_frame_reserve is not None:
        from scripts.pilot.browser_route_lab.faggio_reserve import FullFrameReserve, load_alignment

        reserve_job, alternate_job, alternate_record, native_path, native_sha, alignment_path, alignment_sha = (
            full_frame_reserve)
        if (not visual_only or reserve_job not in jobs[1:] or fit_source is not None
                or parent_record is None or reserve_job in reference_recovery_jobs):
            raise ValueError('Full-frame reserve requires a distinct downstream crop window with visual pace')
        alternate_receipt, _, _ = reference_source(alternate_record, None)
        if (capture_geometry(alternate_receipt) != (width, height)
                or alternate_receipt.get('canvasFraming') != 'fit'
                or alternate_receipt['view'] != receipt['view']
                or alternate_receipt['scenario']['conditions'] != reference_conditions):
            raise ValueError('Reserve capture does not have matching fitted source conditions')
        reserve_source = (alternate_receipt['sourceWidth'], alternate_receipt['sourceHeight'])
    else:
        reserve_source = None
    native_maps = {source: (path, digest) for source, path, digest in reference_lk_maps}
    if len(native_maps) != len(reference_lk_maps) or not native_maps.keys() <= set(jobs):
        raise ValueError('Reference LK maps must name distinct jobs in the drive')
    if full_frame_reserve and reserve_job in native_maps:
        raise ValueError('Full-frame reserve requires a sparse primary in that window')
    midpoint_specs = {source: (directory, digest) for source, directory, digest in reference_midpoints}
    if (len(midpoint_specs) != len(reference_midpoints) or not midpoint_specs.keys() <= native_maps.keys()
            or (midpoint_specs and not (reference_temporal and visual_only and parent_record))):
        raise ValueError('Reference midpoint banks require distinct native temporal maps and their parent recording')
    recovery_jobs = set(reference_recovery_jobs)
    if (len(recovery_jobs) != len(reference_recovery_jobs) or not recovery_jobs <= native_maps.keys()
            or (recovery_jobs and not (visual_only and reference_temporal))):
        raise ValueError('Reference recovery requires distinct, bound temporal LK maps and visual pace')
    if warm_primary_at_handoff and not recovery_jobs.intersection(jobs[:-1]):
        raise ValueError('Primary handoff warmup requires a recovery map with an incoming window')
    if retry_primary_after_native_loss and not recovery_jobs:
        raise ValueError('Primary retries require a bound native recovery map')
    if (reference_neighborhood or reference_temporal) and not native_maps:
        raise ValueError('Reference neighborhoods require a bound Reference LK map')
    overlaps = []
    if following_jobs:
        from scripts.pilot.browser_route_lab.audit_window_overlap import audit

        if parent_record is None:
            raise ValueError('Window handoffs require the original recording')
        checked = audit(parent_record, jobs, prefer_early=prefer_early_overlap)
        if not checked['allOverlapsPassed'] or not checked['completeRecording']:
            raise ValueError('Full drive requires every shared window to pass its geometry audit')
        overlaps = checked['comparisons']
    if lab_start_frame is not None and not (visual_only and following_jobs and camera_diagnostic):
        raise ValueError('Lab checkpoints require the visual route chain and independent camera diagnostics')
    checkpoint = lab_checkpoint(receipt, overlaps, lab_start_frame) if lab_start_frame is not None else None
    initial_window = checkpoint['window'] if checkpoint else 0
    reference = None if visual_only else RecordedSpeed(steps if reference_end is None or following_jobs else [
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
    windows, handoffs, native_proofs, recoveries, primary_warmups = [], [], [], [], []
    midpoint_proofs = {}
    polls_without_frame = skipped_observer_frames = 0
    reference_duration = receipt['frames'][-1]['timestampUs'] / 1e6 if following_jobs else None
    rows, inputs, camera_probes, reserve_switches, primary_retries = [], [], [], [], []
    reserve_files = {}
    # Keep the actual receiver images for a complete 15 s loss at 8 Hz.
    # The separate continuous H.264 recording uses a different encoder.
    recent_frames, recent_qualified_frames = deque(maxlen=128), deque(maxlen=10)
    receiver_window_frames = []
    receiver_window_bytes = receiver_window_overflow = 0
    probe = StationaryPitchProbe(sweeps=3 if visual_only else 1)
    stationary = StationaryImageEvidence()
    pedals = AnalogPedals(visual_pace_limit if visual_only else speed_cap, coast_first=coast_first,
                         visual_pace=visual_only, smooth_visual=smooth_visual_drive)
    if smooth_visual_drive:
        from scripts.pilot.browser_route_lab.faggio_steering import (
            SteeringStabilizer,
            route_turn_demand,
        )
        stabilizer = SteeringStabilizer()
    pedal_policy = 'keyboard_vehicle_plan'
    if analog_pedals:
        pedal_policy = 'analog_coast_first' if coast_first else 'analog_speed_feedback'
    if visual_only:
        pedal_policy = 'analog_visual_coast_first' if coast_first else 'analog_visual_pace'
    if full_throttle_stress:
        pedal_policy = 'keyboard_visual_full_throttle_stress'
    if smooth_visual_drive:
        pedal_policy = 'analog_visual_smoothed'
    phase, failure, scene = 'setup', None, None
    speed_sha = None if visual_only else file_sha(speed_path)
    reference_capture_sha = file_sha(speed_record / 'capture.json')
    runtime_hashes = {name: file_sha(REPO / name) for name in (
        *RUNTIME_FILES, 'motor_worker/vehicle_route.py', 'motor_worker/route_confirmation.py',
        'scripts/pilot/browser_route_lab/capture_canvas.js',
        'scripts/pilot/browser_route_lab/pipeline.py',
        'scripts/pilot/browser_route_lab/faggio_pedals.py',
        'scripts/pilot/browser_route_lab/faggio_visual_pace.py',
        'scripts/pilot/browser_route_lab/faggio_handoff.py',
        'scripts/pilot/browser_route_lab/follow_faggio.py',
        'motor_worker/route_reference_lk.py',
    )}
    if reference_neighborhood or reference_temporal:
        for name in ('scripts/pilot/browser_route_lab/reference_neighborhood.py',
                     'scripts/pilot/check_route_coarse_retrieval.py',
                     'scripts/pilot/route_epipolar_proposals.py'):
            runtime_hashes[name] = file_sha(REPO / name)
    if reference_temporal:
        name = 'scripts/pilot/browser_route_lab/reference_temporal.py'
        runtime_hashes[name] = file_sha(REPO / name)
    if replenish_reference_anchors or midpoint_specs:
        for name in ('reference_seeded_refresh.py', 'focal_recovery.py'):
            path = 'scripts/pilot/browser_route_lab/' + name
            runtime_hashes[path] = file_sha(REPO / path)
    if midpoint_specs:
        name = 'scripts/pilot/browser_route_lab/reference_midpoints.py'
        runtime_hashes[name] = file_sha(REPO / name)
    if corridor_correction:
        name = 'scripts/pilot/browser_route_lab/faggio_corridor.py'
        runtime_hashes[name] = file_sha(REPO / name)
    if smooth_visual_drive:
        name = 'scripts/pilot/browser_route_lab/faggio_steering.py'
        runtime_hashes[name] = file_sha(REPO / name)
    if straight_visual_pace:
        name = 'scripts/pilot/browser_route_lab/faggio_straight_pace.py'
        runtime_hashes[name] = file_sha(REPO / name)
    if camera_probe_after_reference is not None:
        name = 'scripts/pilot/browser_route_lab/faggio_camera_probe.py'
        runtime_hashes[name] = file_sha(REPO / name)
    if following_jobs:
        name = 'scripts/pilot/browser_route_lab/audit_window_overlap.py'
        runtime_hashes[name] = file_sha(REPO / name)
    if full_frame_reserve:
        for name in ('browser_route_lab/faggio_reserve.py', 'browser_route_lab/focal_recovery.py',
                     'check_route_coarse_retrieval.py', 'route_epipolar_proposals.py'):
            runtime_hashes['scripts/pilot/' + name] = file_sha(REPO / 'scripts/pilot' / name)

    def save_live():
        # Re-encoding the entire run on the input thread can exceed the
        # 250 ms input lease on a long route. Publish a bounded status instead.
        row = rows[-1] if rows else None
        latest = None if row is None else {key: row[key] for key in (
            'seconds', 'window', 'referenceSeconds', 'referenceProgressFraction', 'sourceAgeMs', 'kmh', 'health',
            'timing', 'controlDecision', 'preDecisionInput', 'browserAcknowledgement')}
        write_json(output / 'progress.json', dict(
            schema='sphere-browser-faggio-closed-loop-v1', phase=phase, completeEvidence=False,
            observationCount=len(rows), inputEventCount=len(inputs), latest=latest, handoffs=handoffs,
            pollsWithoutNewObserverFrame=polls_without_frame, observerFramesSkipped=skipped_observer_frames))

    def save():
        write_json(output / 'progress.json', dict(
            schema='sphere-browser-faggio-closed-loop-v1', phase=phase, failure=failure, completeEvidence=True,
            reference=str(speed_record), cameraReference=str(record),
            referenceCaptureSha256=reference_capture_sha,
            referenceUnchanged=file_sha(speed_record / 'capture.json') == reference_capture_sha,
            labCheckpoint=checkpoint, cameraProbeAfterReference=camera_probe_after_reference,
            referenceEndSeconds=reference_end if not following_jobs else None,
            referenceDurationSeconds=reference_duration, mapOverlaps=overlaps, preferEarlyOverlap=prefer_early_overlap,
            job=str(job), secondsLimit=seconds, speedCapKmh=None if visual_only else speed_cap,
            visualPaceLimit=visual_pace_limit, observationHz=observation_hz, refreshHeadroom=refresh_headroom,
            referenceSpeedSha256=speed_sha,
            referenceSpeedFilter='visual_median_900ms' if visual_only else (
                'median_900ms' if smooth_recorded_speed else 'none'),
            sourceHashes=proof['sourceHashes'], sourceUnchanged=hashes_unchanged(job, proof['sourceHashes']),
            runtimeHashes=runtime_hashes, runtimeUnchanged=hashes_unchanged(REPO, runtime_hashes),
            conditions=scene, poseInput='live canvas JPEG',
            speedInput='visual camera displacement' if visual_only else 'viewer native speed only',
            controlInputs=dict(
                pose='live canvas JPEG and reconstructed 3D landmarks',
                path='reconstructed camera poses',
                targetSpeed='recorded camera trace displacement' if visual_only else 'native speed from recording',
                observedSpeed='live camera displacement' if visual_only else 'viewer native vehicle speed',
                coordinates='spawn and post-decision diagnostics',
                vehicleHealth='post-decision diagnostics' if visual_only else 'emergency stop',
                vehiclePresence='laboratory emergency stop' if require_vehicle else None,
                minimap=False, hud=False, videoOnly=visual_only,
            ),
            localizationPolicy='experimental_3of5_verified_subpixel',
            descriptorMatchRatio=FaggioLocalizer.DESCRIPTOR_MATCH_RATIO,
            minimumFlowInliers=FaggioLocalizer.MIN_FLOW_INLIERS,
            descriptorRefreshSeconds=descriptor_refresh_seconds,
            refreshWeakFlow=refresh_weak_flow,
            rescueSpatialSupport=rescue_spatial_support,
            referenceNeighborhood=reference_neighborhood or reference_temporal,
            referenceTemporal=reference_temporal,
            referenceRefreshSeconds=reference_refresh_seconds if reference_temporal else None,
            boundedReferenceRefresh=bounded_reference_refresh,
            twoFrameReferenceRefresh=two_frame_reference_refresh,
            replenishReferenceAnchors=replenish_reference_anchors,
            stationaryAcquisition=stationary_acquisition,
            startupReferenceAmbiguityCheck=startup_reference_ambiguity_check,
            corridorCorrection=corridor_correction,
            referenceDistinctSupport=reference_distinct_support,
            referenceLossContext=reference_loss_context,
            referenceRecoveryJobs=[str(source) for source in jobs if source in recovery_jobs],
            referenceRecoverySwitches=recoveries,
            fullFrameReserveSwitches=reserve_switches,
            retryPrimaryAfterNativeLoss=retry_primary_after_native_loss, primaryRetries=primary_retries,
            fullFrameReserveFiles=[dict(path=str(path), sha256=digest, unchanged=file_sha(path) == digest)
                                   for path, digest in reserve_files.items()],
            warmPrimaryAtHandoff=warm_primary_at_handoff, handoffPrimaryWarmups=primary_warmups,
            constrainPoseCandidates=constrain_pose_candidates,
            referenceLKMaps=[dict(job=str(source), route=str(path), sha256=digest)
                             for source, (path, digest) in native_maps.items()],
            referenceLKProofs=[dict(route=str(path), sourceHashes=hashes,
                                   sourceUnchanged=hashes_unchanged(path.parent, hashes))
                               for path, hashes in native_proofs],
            referenceMidpointProofs=[dict(bank=str(directory), sourceHashes=hashes,
                                         sourceUnchanged=hashes_unchanged(directory, hashes))
                                     for directory, hashes in midpoint_proofs.items()],
            receiverArchiveWindow=None if archive_receiver_window is None else dict(
                wallSeconds=archive_receiver_window, buffered=len(receiver_window_frames),
                jpegBytes=receiver_window_bytes, byteBudget=64 * 1024**2,
                omittedByBudget=receiver_window_overflow),
            steeringPolicy='analog_vehicle_plan' if analog else 'keyboard_vehicle_plan',
            pedalPolicy=pedal_policy,
            terminalBrakeInput='Space' if end_handbrake else 'KeyS',
            pursuitLookaheadSeconds=lookahead, nativeSteeringGain=steering_gain if analog else None,
            smoothVisualDrive=smooth_visual_drive,
            straightVisualPace=straight_visual_pace,
            maxForwardCoastSeconds=(VisualPaceFollower.coast_limit(bool(following_jobs), full_throttle_stress) if visual_only
                                    else VehicleRouteFollower.MAX_FORWARD_COAST_SECONDS),
            recordedHeadingPreview=heading_preview,
            visualThrottleSupportReserve=bool(visual_only and following_jobs and analog_pedals
                                              and not full_throttle_stress),
            coordinatesUsedForControl=False, diagnosticCoordinates='rounded viewer URL',
            nativeHealthIsAbortOnly=not visual_only, androidActions=0,
            observations=rows, inputs=inputs, stationaryCameraProbes=camera_probes,
            pollsWithoutNewObserverFrame=polls_without_frame, observerFramesSkipped=skipped_observer_frames,
            handoffs=handoffs, windowMaps=[dict(job=str(source), sourceHashes=item['sourceHashes'],
                                               sourceUnchanged=hashes_unchanged(source, item['sourceHashes']))
                                           for source, item in zip(jobs, proofs, strict=True)],
            reasons=dict(Counter(row['plan']['reason'] for row in rows)),
        ))

    def add_input(state):
        inputs.extend(state['events'])

    placement = checkpoint['requestedPlacement'] if checkpoint else scenario
    params = {name: ','.join(map(str, placement[name])) for name in ('at', 'to')}
    url = f'{lab.WORLD}?{urlencode(dict(params, m="f", car="462.52.39.0.", probe="1"), safe=",")}'

    def observe(window, speed_kmh, sequence, received_at, rgb, moving, descriptors=None, *, allow_recovery=False,
                reserve_rgb=None):
        tracker = window['tracker'] if reserve_rgb is None else window['reserveTracker']
        if reserve_rgb is not None:
            tracker.canonical_envelope = window['driver'].permits_pose_candidate
        if constrain_pose_candidates and allow_recovery and window['driver'].started:
            tracker.motion_envelope = window['driver'].permits_pose_candidate
        first_query = window.setdefault('firstQueryAt', received_at)
        # Competing global PnP proposals are still required. Try the usual
        # shortlist first so acquisition can complete on fresh frames under load.
        if isinstance(tracker, AnchoredRouteLocalizer):
            quick_acquisition = not window['driver'].started and received_at - first_query < 6.
            tracker.recovery_candidate_limit = tracker.candidate_limit if quick_acquisition else 8
            tracker.shared_descriptors = descriptors
        tracker.current_pixels = None
        localization_started = time.perf_counter()
        try:
            pose = tracker.observe(PolicyFrame(tracker.epoch, sequence, received_at, width, height,
                                               rgb if reserve_rgb is None else reserve_rgb),
                                   episode_id=tracker.episode, goal_revision=tracker.goal, scene='active')
        finally:
            if isinstance(tracker, AnchoredRouteLocalizer):
                tracker.shared_descriptors = None
        localization_done = time.perf_counter()
        if reserve_rgb is not None:
            pose = tracker.canonical_pose(pose)
        elif isinstance(tracker, FaggioReferenceLocalizer) and window['job'] in recovery_jobs:
            # activate() verified that both solvers use identical measured
            # coordinates and source views. Keep the established driver binding.
            control_route = window['driver'].route
            pose = replace(pose, route_id=control_route.id, world_revision=control_route.world_revision)
        speed = dict(epoch=pose.capture_epoch, sequence=sequence, received_at=received_at,
                     source_rgb_sha256=pose.source_rgb_sha256, status='accepted',
                     speed_kmh=speed_kmh, confidence=100)
        pace_started = time.perf_counter()
        if visual_only:
            speed.pop('speed_kmh')
            speed['visual_pace'] = window['reference'].observe(pose, time.perf_counter())
        follower_started = time.perf_counter()
        plan = window['driver'].observe(pose, speed, motion_active=moving)
        timing = dict(localizationMs=(localization_done - localization_started) * 1000,
                      visualPaceMs=(follower_started - pace_started) * 1000 if visual_only else None,
                      followerMs=(time.perf_counter() - follower_started) * 1000)
        return pose, plan, tracker, timing

    def activate(window):
        if window.get('nativeActivated') or window.get('nativeSpec') is None:
            return
        path, digest = window['nativeSpec']
        with closing(ReferenceLKRoute.load(path, sha256=digest)) as native:
            require_same_reference(native, window['tracker'].route, window['geometrySha'])
            tracker_args = window['trackerArgs']
            if window['job'] in midpoint_specs:
                from motor_worker.browser_teach import validate_browser
                from scripts.pilot.browser_route_lab.reference_midpoints import ReferenceMidpoints

                directory, receipt_sha = midpoint_specs[window['job']]
                source = validate_browser(window['job'] / 'input')
                if source.originals['manifest.json'] != (window['target'] / 'input/manifest.json').read_bytes():
                    raise ValueError('Reference midpoint input changed after the route snapshot')
                midpoints = ReferenceMidpoints.load(
                    directory, receipt_sha, source_capture_sha256=file_sha(parent_record / 'capture.json'),
                    native_route_sha256=digest, source=source, native=native,
                )
                midpoint_proofs[directory] = {'receipt.json': receipt_sha, 'midpoints.npz': midpoints.sidecar_sha256}
                tracker_args = dict(tracker_args, midpoints=midpoints)
            tracker = FaggioReferenceLocalizer(native, **tracker_args)
            if window['job'] in recovery_jobs:
                window['recoveryTracker'] = tracker
                window['recoveryEvidence'] = RecoveryObservationWindow()
            else:
                window['tracker'] = tracker
        window['nativeActivated'] = True

    try:
        for index, target in enumerate(targets):
            workspace = RouteWorkspaces(target.parent, Path(sys.executable))
            window_manifest = json.loads((target / 'input/manifest.json').read_bytes())
            if (window_manifest['config']['width'], window_manifest['config']['height']) != (width, height):
                raise ValueError('All drive windows must use the same recorded frame geometry')
            binding = dict(id=secrets.token_hex(16), captureEpoch=secrets.token_hex(16),
                           width=width, height=height, sceneConfirmed=True)
            workspace.start_live(target, binding, observation_only=False)
            live = workspace.live
            window = dict(workspace=workspace, target=target, binding=binding, job=jobs[index])
            windows.append(window)
            sparse = live['tracker'].route
            tracker_args = dict(capture_epoch=live['epoch'], episode_id=live['episode'],
                                goal_revision=live['goal'], clock=time.perf_counter)
            if native_spec := native_maps.get(jobs[index]):
                path, digest = native_spec
                with closing(ReferenceLKRoute.load(path, sha256=digest)) as native:
                    require_same_reference(native, sparse, live['geometry_sha256'])
                    native_proofs.append((path, {path.name: digest, 'reference-lk.npz': native.cache_sha256}))
            tracker = FaggioLocalizer(sparse, recovery_candidate_limit=8, **tracker_args)
            window['tracker'] = tracker
            window.update(nativeSpec=native_spec, trackerArgs=tracker_args, geometrySha=live['geometry_sha256'])
            views = reference_rotations(live['geometry_path'], tracker.route, live['geometry_sha256'])
            sliced = window_manifest['diagnosticSource'].get('captureSlice')
            start_seconds = sliced['firstTimestampUs'] / 1e6 if sliced else 0.
            finish = reference_duration if index == len(targets) - 1 else None
            if visual_only:
                if (tracker.route.source_frame_indices[0] != 0
                        or tracker.route.source_frame_indices[-1] != window_manifest['frames'] - 1):
                    raise ValueError('Visual pace requires the first and last frames of the prepared capture')
                window_reference = pace_profile(tracker.route)
            elif index:
                window_reference = RecordedSpeed(steps, offset=start_seconds, finish=finish,
                                                 smooth=smooth_recorded_speed)
            else:
                window_reference = reference
            window.update(tracker=tracker, views=views, start=start_seconds, reference=window_reference,
                          gate=FaggioHandoff(overlaps[index]) if index < len(overlaps) else None)
            if full_frame_reserve and jobs[index] == reserve_job:
                alignment, reserve_bounds, alternate_sparse, bound_files = load_alignment(
                    alignment_path, alignment_sha, proofs[index]['sourceHashes'],
                    file_sha(parent_record / 'capture.json'), alternate_job, alternate_record)
                with closing(ReferenceLKRoute.load(native_path, sha256=native_sha)) as native:
                    require_same_reference(native, alternate_sparse, bound_files[alternate_job / 'geometry.json'])
                    window['reserveTracker'] = FullFrameReserve(native, primary=tracker, alignment=alignment,
                                                                bounds=reserve_bounds,
                                                                **tracker_args)
                    reserve_files.update(bound_files)
                    reserve_files[native_path] = native_sha
                    reserve_files[native_path.with_name('reference-lk.npz')] = native.cache_sha256
            if heading_preview:
                if views is None:
                    raise ValueError('Recorded heading preview requires verified camera orientations')
                window['heading_preview'] = RecordedHeadingPreview(tracker.route.source_seconds, views, lookahead or 1.25)
        activate(windows[initial_window])
        with sync_playwright() as playwright, ThreadPoolExecutor(max_workers=1) as pool:
            if initial_window + 1 < len(windows):
                windows[initial_window]['nextActivation'] = pool.submit(activate, windows[initial_window + 1])
            browser = playwright.chromium.launch(channel='chrome', headless=True)
            page = browser.new_page(viewport={'width': 1280, 'height': 720}, device_scale_factor=1)
            lab.install_virtual_pointer_lock(page)
            scene = conditions.install(page, renderer, desired, fallback=renderer_fallback,
                                       camera_diagnostic=camera_diagnostic)
            asset_failures = deque(maxlen=16)
            page.on('response', lambda response: asset_failures.append([response.url, response.status])
                    if '/game/world/' in response.url and response.status >= 400 else None)
            page.on('requestfailed', lambda request: asset_failures.append([request.url, request.failure])
                    if '/game/world/' in request.url else None)
            try:
                scene['startupStage'] = 'navigation'
                page.goto(url, wait_until='domcontentloaded', timeout=45000)
                scene['startupStage'] = 'scene_detail'
                scene_ready = f'() => ({lab.DETAIL_STATE})().ready'
                try:
                    page.wait_for_function(scene_ready, timeout=90000)
                except PlaywrightTimeout:
                    detail = page.evaluate(lab.DETAIL_STATE)
                    if (not scene['delivered'] or asset_failures or not detail['loading']
                            or not detail['geometry'] or not detail['textures'] or detail['quietMs'] > 30000):
                        raise
                    scene['startupDetailAtFirstDeadline'] = detail
                    page.wait_for_function(scene_ready, timeout=90000)
                scene['startupStage'] = 'vehicle_entry'
                lab.require_virtual_pointer_lock(page)
                resume = page.get_by_role('button', name='Продолжить', exact=True)
                if resume.is_visible():
                    resume.click()
                lab.enter_faggio(page, page.locator('canvas').first, resume)
                scene['startupStage'] = 'conditions'
                page.wait_for_timeout(3000)
                scene['actualStart'] = conditions.settle(page, scene, vehicle=True)
                scene['startupStage'] = 'ready'
            except Exception:
                scene['startupAssetFailures'] = list(asset_failures)
                with suppress(Exception):
                    scene['startupDetail'] = page.evaluate(lab.DETAIL_STATE)
                raise
            if checkpoint:
                checkpoint['actualPlacement'] = lab.read_share(page.url)
                checkpoint['actualRenderCamera'] = page.evaluate('globalThis.sphereLabRenderCamera')
            page.screenshot(path=str(output / 'first-browser.png'))
            capture = DriveCapture(page, output, seconds, fit_canvas=fit_source is not None) if record_drive else None
            page.evaluate(OBSERVER, dict(cameraDiagnostic=camera_diagnostic, width=width, height=height,
                                         fitSource=fit_source, reserveSource=reserve_source))
            page.wait_for_function('sphereLiveObserver.status().sequence >= 2', timeout=6000)
            browser_origin = browser_clock_origin(page)
            lease = BrowserInputLease(page, allow_handbrake=end_handbrake)
            add_input(lease.apply(set()))
            if analog:
                page.evaluate(ANALOG_STEERING, visual_only and coast_first)
            started = time.perf_counter()
            def make_driver(window, *, first=False):
                args = (window['tracker'].route, window['reference'])
                options = dict(clock=time.perf_counter, reference_rotations=window['views'], max_seconds=seconds,
                               pursuit_lookahead_seconds=lookahead, start_mode='beginning' if first else 'recognized_route')
                if visual_only:
                    return FaggioVisualPaceFollower(*args, pace_cap=visual_pace_limit,
                                                    full_throttle_stress=full_throttle_stress,
                                                    terminal_approach=smooth_visual_drive and window['gate'] is None,
                                                    windowed=bool(following_jobs), **options)
                return VehicleRouteFollower(*args, max_speed_kmh=speed_cap, **options)

            active = initial_window
            windows[active]['driver'] = make_driver(windows[active], first=checkpoint is None)
            last_source_time = None
            phase = 'running'
            save_live()
            sequence = archived = diagnostic_frames = 0
            last_bucket = 0
            last_diagnostic_at = -1.
            archived_first_qualified = False
            reserve_burst = reserve_misses = 0
            request_reserve = False
            reserve_archive_count = 0
            period = 1 / observation_hz
            try:
                while (tick := time.perf_counter()) - started < seconds:
                    sample = page.evaluate('''async ([sequence, visualOnly, needReserve]) => {
                        const state = sphereFlightLease.poll();
                        const car = visualOnly ? null : window.__world.state(0).car;
                        const pedal = window.sphereFaggioPedalState?.() ?? 0;
                        return {state, kmh:car?.kmh, health:car?.health, pedal,
                                pedalSampledAtMs:performance.now(),
                                frame:await sphereLiveObserver.jpeg(sequence, needReserve)};
                    }''', [sequence, visual_only, request_reserve])
                    fetched_at = time.perf_counter()
                    add_input(sample['state'])
                    if not visual_only and sample.get('health') != 1000:
                        phase = 'damage_or_vehicle_lost'
                        break
                    if observed := sample.get('frame'):
                        if camera_diagnostic:
                            render_for_frame = render_camera_for_frame(
                                observed.get('renderCameraForFrame'), sequence=observed['sequence'],
                                timestamp_us=observed['frameTimestampUs'], browser_ms=observed['observedAtMs'])
                            if render_for_frame is None:
                                raise ValueError('Frame and renderer camera lost their exact binding')
                        if sequence:
                            skipped_observer_frames += observed['sequence'] - sequence - 1
                        sequence = observed['sequence']
                        # RPC jitter belongs in the separate freshness check.
                        # Derive pose order from the actual capture clock.
                        received_at = browser_origin + observed['observedAtMs'] / 1000
                        decode_started = time.perf_counter()
                        raw = base64.b64decode(observed['jpeg'], validate=True)
                        if not 100 <= len(raw) <= 384 * 1024:
                            raise ValueError('Browser JPEG outside live observation bounds')
                        image = cv.imdecode(np.frombuffer(raw, np.uint8), cv.IMREAD_COLOR)
                        if image is None or image.shape != (height, width, 3):
                            raise ValueError('Unexpected live JPEG geometry')
                        rgb = cv.cvtColor(image, cv.COLOR_BGR2RGB).tobytes()
                        reserve_raw = reserve_rgb = None
                        if encoded := observed.get('reserveJpeg'):
                            reserve_raw = base64.b64decode(encoded, validate=True)
                            if not 100 <= len(reserve_raw) <= 384 * 1024:
                                raise ValueError('Reserve JPEG outside live observation bounds')
                            reserve_image = cv.imdecode(np.frombuffer(reserve_raw, np.uint8), cv.IMREAD_COLOR)
                            if reserve_image is None or reserve_image.shape != image.shape:
                                raise ValueError('Unexpected reserve JPEG geometry')
                            reserve_rgb = cv.cvtColor(reserve_image, cv.COLOR_BGR2RGB).tobytes()
                        decode_done = time.perf_counter()
                        window = windows[active]
                        observed_window = active
                        gate = window['gate']
                        if (warm_primary_at_handoff and gate and gate.can_warm_primary(last_source_time)
                                and window['job'] in recovery_jobs
                                and isinstance(window['tracker'], FaggioReferenceLocalizer)):
                            # The driver keeps its route and reachability state. The
                            # replacement needs its own votes from new live images.
                            primary = window.pop('recoveryPrimary', None)
                            if primary is None:
                                primary = FaggioLocalizer(window['driver'].route, recovery_candidate_limit=8,
                                                          **window['trackerArgs'])
                            window['tracker'].close()
                            window['tracker'] = primary
                            gate.previous = None
                            stationary.reset()
                            primary_warmups.append(dict(window=active, sequence=sequence,
                                                        lastSourceSeconds=last_source_time,
                                                        firstSharedSeconds=gate.first))
                        args = (sample.get('kmh'), sequence, received_at, rgb,
                                bool(sample['state']['held'] or sample['pedal']))
                        next_pose = None
                        transition = None
                        next_activation_wait_ms = next_observation_wait_ms = None
                        hold_for_transition = False
                        descriptors = None
                        # Warm the next tracker before the first eligible paired vote.
                        # The handoff still takes place strictly inside the audited overlap.
                        overlap_headroom = 1. if visual_only else 0.
                        if gate and last_source_time is not None and last_source_time >= gate.first - overlap_headroom:
                            upcoming = windows[active + 1]
                            wait_started = time.perf_counter()
                            window['nextActivation'].result()
                            next_activation_wait_ms = (time.perf_counter() - wait_started) * 1000
                            if 'driver' not in upcoming or upcoming['driver'].terminal:
                                upcoming['driver'] = make_driver(upcoming)
                            if (isinstance(window['tracker'], AnchoredRouteLocalizer)
                                    and isinstance(upcoming['tracker'], AnchoredRouteLocalizer)
                                    and np.array_equal(window['tracker'].mask, upcoming['tracker'].mask)):
                                descriptors = FrameDescriptors()
                            next_pose = pool.submit(observe, upcoming, *args, descriptors)
                        pose, plan, tracker, observation_timing = observe(
                            window, *args, descriptors, allow_recovery=True, reserve_rgb=reserve_rgb)
                        observation_timing['fullFrameReserve'] = reserve_rgb is not None
                        reserve_diagnostic = dict(tracker.last_diagnostic) if reserve_rgb is not None else None
                        reserve_digest = pose.source_rgb_sha256 if reserve_rgb is not None else None
                        recorded_at = source_time(window['driver'], pose, window['start'])
                        if next_pose:
                            wait_started = time.perf_counter()
                            incoming_pose, incoming_plan, incoming_tracker, incoming_timing = next_pose.result()
                            next_observation_wait_ms = (time.perf_counter() - wait_started) * 1000
                            incoming_at = source_time(upcoming['driver'], incoming_pose, upcoming['start'])
                            transition = dict(window=active + 1, state=incoming_pose.state, inliers=incoming_pose.inliers,
                                              referenceSeconds=incoming_at, reason=incoming_plan['reason'],
                                              diagnostic=dict(incoming_tracker.last_diagnostic), timing=incoming_timing)
                            hold_for_transition = visual_only and gate.hold_for_transition(
                                plan, recorded_at, tick)
                            handoff = gate.observe(pose, incoming_pose, recorded_at, incoming_at,
                                source_age_upper_bound(observed, tick, time.perf_counter()), incoming_plan)
                            transition['geometry'] = gate.last_geometry
                            if handoff and (plan['phase'] == 'following' or hold_for_transition):
                                handoffs.append(dict(seconds=tick - started, sequence=sequence, window=active + 1,
                                                     recoveredFromDiscontinuity=hold_for_transition,
                                                     **handoff))
                                active += 1
                                if isinstance(window['tracker'], FaggioReferenceLocalizer):
                                    window['tracker'].close()
                                if recovery := window.pop('recoveryTracker', None):
                                    recovery.close()
                                stationary.reset()
                                window, gate = upcoming, upcoming['gate']
                                if gate:
                                    window['nextActivation'] = pool.submit(activate, windows[active + 1])
                                pose, plan, tracker, recorded_at = incoming_pose, incoming_plan, incoming_tracker, incoming_at
                                hold_for_transition = False
                        last_source_time = recorded_at if recorded_at is not None else last_source_time
                        driver = window['driver']
                        overlap_exhausted = gate is not None and (plan['phase'] == 'arrived'
                            or last_source_time is not None and last_source_time >= gate.last - .5)
                        decided_at = time.perf_counter()
                        age = source_age_upper_bound(observed, tick, decided_at)
                        blocked_by = input_blocked_by(pose, plan, age, overlap_exhausted=overlap_exhausted)
                        qualified = blocked_by is None
                        if (window['driver'].started and last_source_time is not None
                                and (reserve_tracker := window.get('reserveTracker')) is not None
                                and reserve_tracker.covers(last_source_time - window['start'])):
                            next_reserve, reserve_burst, reserve_misses = reserve_next_frame(
                                pose, age, used_reserve=reserve_rgb is not None,
                                burst=reserve_burst, misses=reserve_misses)
                        else:
                            next_reserve = False
                            reserve_burst = reserve_misses = 0
                        if request_reserve != next_reserve:
                            reserve_switches.append(dict(sequence=sequence, active=next_reserve,
                                                         referenceSeconds=last_source_time, reason=pose.reason))
                        request_reserve = next_reserve
                        keys = motion_keys(plan, end_handbrake=end_handbrake) if qualified else set()
                        steering = plan['steering'] if qualified else 0.
                        anticipation = 0.
                        demand = 0.
                        target_pace = plan.get('targetVisualPace') if visual_only else plan['targetSpeedKmh']
                        measured_pace = plan.get('observedVisualPace') if visual_only else sample['kmh']
                        steering_active = qualified and target_pace > .25
                        neutral_pedals = not steering_active or plan.get('terminalBrake', False)
                        corridor = None
                        if analog:
                            pursuit = steering * steering_gain
                            if heading_preview and steering_active and recorded_at is not None:
                                anticipation = window['heading_preview'].sample(
                                    recorded_at - window['start'], pursuit=pursuit)
                            steering = float(np.clip(pursuit + anticipation, -1., 1.))
                            if corridor_correction and steering_active:
                                corridor = adjust_corridor_control(driver, pose, pursuit=pursuit,
                                                                   heading_preview=anticipation, target_pace=target_pace)
                                steering = corridor.steering
                                anticipation = corridor.heading_preview
                            if smooth_visual_drive:
                                steering = stabilizer.update(steering, timestamp=received_at, permitted=steering_active,
                                    turn_demand=route_turn_demand(driver, pose) if steering_active else 0.)
                            keys.difference_update({'KeyA', 'KeyD'})
                        if full_throttle_stress:
                            keys = full_throttle_keys(keys, target_pace, qualified=qualified)
                        elif analog_pedals:
                            demand = pedals.demand(target_pace, measured_pace, tick, qualified=not neutral_pedals)
                            if demand > 0. and visual_only and following_jobs:
                                demand = min(demand, driver.throttle_limit(pose.inliers))
                            if demand > 0. and corridor is not None and corridor.target_pace < target_pace:
                                if corridor.coast_only and measured_pace >= corridor.target_pace:
                                    demand = 0.
                                else:
                                    demand *= corridor.target_pace / target_pace
                            keys.difference_update({'KeyW', 'KeyS'})
                        apply_started = time.perf_counter()
                        if analog:
                            applied = page.evaluate(APPLY_ANALOG_CONTROL, [
                                sorted(keys), steering, demand, neutral_pedals, observed['observedAtMs'],
                                visual_only, require_vehicle, reserve_rgb is not None,
                            ])
                        else:
                            applied = lease.apply(keys)
                        apply_done = time.perf_counter()
                        if smooth_visual_drive and (applied.get('rejectedLate') or applied.get('vehicleLost')
                                or not applied.get('analogAcknowledgement', {}).get('pointerLocked', False)):
                            stabilizer.reset()
                            pedals.reset()
                        add_input(applied)
                        waiting = plan['phase'] == 'waiting'
                        fresh = 0 <= age < 250 and not applied.get('rejectedLate', False)
                        pedal_active = bool(applied['held']) or abs(sample['pedal']) >= .09 or abs(demand) >= .09
                        neutral_wait = waiting and not pedal_active and driver.started
                        recover_at_rest = visual_only and stationary.observe(
                            image, received_at, eligible=neutral_wait and fresh and pose.state != 'localized')
                        moving = driver.started if measured_pace is None else measured_pace > .5
                        if visual_only and driver.started:
                            moving = not recover_at_rest
                        evidence = window.get('recoveryEvidence')
                        recovery_count = None if evidence is None else evidence.observe(
                            pose, fresh=fresh, neutral_wait=neutral_wait)
                        switched_recovery = recover_at_rest and recovery_count is not None and recovery_count >= 2
                        if switched_recovery:
                            # Use the next fresh image and an independent
                            # confirmation history with the driver's progress intact.
                            if retry_primary_after_native_loss:
                                window['recoveryPrimary'] = window['tracker']
                                window['nativeMisses'] = 0
                            window['tracker'] = window.pop('recoveryTracker')
                            del window['recoveryEvidence']
                            recoveries.append(dict(job=str(window['job']), afterSequence=sequence,
                                                   sourceReason=pose.reason, distinctObservations=recovery_count))
                            stationary.reset()
                        returned_to_primary = False
                        if (not switched_recovery and (primary := window.get('recoveryPrimary')) is not None):
                            # Consecutive unusable current solutions while the
                            # native tracker owns this window. A delivery gap is
                            # not a measured failure and never triggers a retry.
                            misses = (window['nativeMisses'] + 1 if fresh and pose.state == 'unknown'
                                      and pose.reason not in {'route_observation_gap',
                                                              'route_repeated_rgb_not_independent'} else 0)
                            window['nativeMisses'] = misses
                            if misses >= 2:
                                window['recoveryTracker'] = window['tracker']
                                window['tracker'] = window.pop('recoveryPrimary')
                                window['recoveryEvidence'] = RecoveryObservationWindow()
                                primary_retries.append(dict(window=active, sequence=sequence,
                                                            referenceSeconds=last_source_time, reason=pose.reason))
                                stationary.reset()
                                returned_to_primary = True
                        capture_probe = (camera_probe_after_reference is not None and recover_at_rest
                                         and last_source_time is not None and last_source_time >= camera_probe_after_reference
                                         and not switched_recovery and not returned_to_primary)
                        dy = 0 if switched_recovery or returned_to_primary or capture_probe else probe.next(
                            moving=moving or pedal_active, waiting=waiting, fresh=fresh)
                        if dy:
                            camera_probes.append(dict(seconds=tick - started, dy=dy, applied=pitch(page, dy),
                                                      recovery=bool(recover_at_rest)))
                            stationary.reset()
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
                        timing = dict(
                            frameTimestampUs=observed['frameTimestampUs'], browserAgeAtReadMs=observed['ageAtReadMs'],
                            browserAgeAfterJpegMs=observed['ageMs'], frameFetchRpcMs=(fetched_at - tick) * 1000,
                            jpegDecodeMs=(decode_done - decode_started) * 1000,
                            activeObservation=dict(window=observed_window, **observation_timing),
                            nextActivationWaitMs=next_activation_wait_ms, nextObservationWaitMs=next_observation_wait_ms,
                            frameToHostDecisionMs=age, prepareInputMs=(apply_started - decided_at) * 1000,
                            browserApplyRpcMs=(apply_done - apply_started) * 1000,
                        )
                        control_decision = dict(eligible=qualified, blockedBy=blocked_by,
                                                sourceFrameExpiresAtMs=observed['observedAtMs'] + 250)
                        pre_decision_input = dict(keyboardHeldKeys=sample['state']['held'],
                                                  keyboardSampledAtMs=sample['state']['nowMs'],
                                                  pedalFeedback=sample['pedal'] if analog else None,
                                                  pedalSampledAtMs=sample['pedalSampledAtMs'] if analog else None)
                        browser_ack = dict(keyboardHeldKeys=applied['held'], keyboardSnapshotAtMs=applied['nowMs'],
                                           keyboardLeaseDeadlineMs=applied.get('leaseDeadlineMs'),
                                           analog=applied.get('analogAcknowledgement'))
                        rows.append(dict(seconds=tick - started, sequence=sequence, pose=asdict(pose), plan=plan,
                                         window=active, referenceSeconds=recorded_at, referenceProgressFraction=fraction,
                                         sourceAgeMs=age, kmh=(applied if visual_only else sample).get('kmh'),
                                         health=(applied if visual_only else sample).get('health'),
                                         rejectedLate=applied.get('rejectedLate', False),
                                         vehicleLost=applied.get('vehicleLost', False),
                                         recoveryAtRest=recover_at_rest, recoveryEvidenceCount=recovery_count,
                                         incomingWindow=transition,
                                         diagnostic=tracker.last_diagnostic, keys=applied['held'], frame=frame_name,
                                         currentInlierPixels=pixels,
                                         sourceBrowserMs=observed['observedAtMs'],
                                         decisionBrowserMs=applied['nowMs'],
                                         timing=timing, controlDecision=control_decision, preDecisionInput=pre_decision_input,
                                         browserAcknowledgement=browser_ack,
                                         requestedAnalogSteering=steering if analog else None,
                                         recordedHeadingSteering=anticipation if heading_preview else None,
                                         requestedAnalogPedal=demand if analog_pedals and not full_throttle_stress else None,
                                         appliedAnalogPedal=sample['pedal'] if analog_pedals and not full_throttle_stress
                                         else None,
                                         at=position['at'][:2] if position else None))
                        if camera_diagnostic:
                            rows[-1]['renderCameraForFrame'] = render_for_frame
                        if corridor is not None:
                            rows[-1]['corridorControl'] = asdict(corridor)
                        if reserve_diagnostic is not None:
                            rows[-1]['reserveDiagnostic'] = reserve_diagnostic
                            rows[-1]['reserveRgbSha256'] = reserve_digest
                            if reserve_archive_count < 40:
                                name = f'frames/{sequence:06}-fit.jpg'
                                (output / name).write_bytes(reserve_raw)
                                rows[-1]['reserveFrame'] = name
                                reserve_archive_count += 1
                        if capture:
                            recent_frames.append((rows[-1], raw))
                            if qualified:
                                recent_qualified_frames.append((rows[-1], raw))
                            if archive_receiver_window and archive_receiver_window[0] <= rows[-1]['seconds'] <= archive_receiver_window[1]:
                                if receiver_window_bytes + len(raw) <= 64 * 1024**2:
                                    receiver_window_frames.append((rows[-1], raw))
                                    receiver_window_bytes += len(raw)
                                else:
                                    receiver_window_overflow += 1
                        if len(rows) % 25 == 0:
                            save_live()
                        if capture_probe:
                            add_input(lease.apply(set()))
                            page.evaluate('() => { sphereFaggioSteering(0); sphereFaggioPedals(0, true); }')
                            result = capture_stationary_camera_probe(page, output, sequence=sequence,
                                                                     observed_at=observed['observedAtMs'])
                            phase = f'stationary_camera_probe_{result}'
                            break
                        if applied.get('vehicleLost', False):
                            phase = 'damage_or_vehicle_lost'
                            break
                        if overlap_exhausted:
                            phase = 'next_window_handoff_unconfirmed'
                            break
                        if plan['phase'] in {'arrived', 'stopped'} and not hold_for_transition:
                            phase = plan['reason']
                            break
                        if not driver.started and tick - started >= 18:
                            phase = 'startup_confirmation_timeout'
                            break
                    else:
                        polls_without_frame += 1
                    if capture and time.perf_counter() - capture.last_drain >= 7:
                        capture.drain()
                    interval = period
                    if refresh_headroom:
                        descriptor_at = getattr(windows[active]['tracker'], '_descriptor_at', None)
                        if descriptor_at is not None and time.perf_counter() - descriptor_at >= .50:
                            interval = min(period, .070)
                    time.sleep(max(0., interval - (time.perf_counter() - tick)))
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
                    # Save the actual JPEGs after inputs have been released.
                    # The early diagnostic budget may be exhausted before a late loss.
                    for row, raw in (*recent_qualified_frames, *recent_frames, *receiver_window_frames):
                        if row['frame'] is None:
                            frame_name = f'frames/{row["sequence"]:06}.jpg'
                            (output / frame_name).write_bytes(raw)
                            row['frame'] = frame_name
                scene['actualFinish'] = conditions.read(page)
                conditions.verify(scene['actualFinish'], desired, vehicle=phase != 'damage_or_vehicle_lost')
                page.screenshot(path=str(output / 'last-browser.png'))
                browser.close()
    except BaseException as error:
        phase, failure = 'error', f'{type(error).__name__}: {error}'
        raise
    finally:
        for window in windows:
            tracker = window.get('tracker')
            if isinstance(tracker, FaggioReferenceLocalizer):
                tracker.close()
            if recovery := window.pop('recoveryTracker', None):
                recovery.close()
            if reserve_tracker := window.pop('reserveTracker', None):
                reserve_tracker.close()
            window['workspace'].stop_live(window['target'], {'id': window['binding']['id']})
        save()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('job', 'record', 'renderer', 'output'):
        parser.add_argument(f'--{name}', required=True, type=Path)
    parser.add_argument('--renderer-fallback', type=Path, action='append', default=[],
                        help='also register this inspected renderer if the external viewer serves a different chunk')
    parser.add_argument('--parent-record', type=Path, help='bound original reference for its first video slice')
    parser.add_argument('--live-hour', type=float, help='override the live browser time, keeping the recording fixed')
    parser.add_argument('--live-weather', type=int, help='override the live browser weather, keeping the recording fixed')
    parser.add_argument('--next-job', type=Path, action='append', default=[],
                        help='consecutive map for the same original recording, in playback order')
    parser.add_argument('--seconds', type=int, default=120)
    parser.add_argument('--speed-cap', type=int, default=15)
    parser.add_argument('--analog', action='store_true', help='use the native gamepad steering axis')
    parser.add_argument('--lookahead', type=float, help='recorded seconds used for the pursuit target')
    parser.add_argument('--steering-gain', type=float, default=1., help='calibrate the native steering axis')
    parser.add_argument('--camera-diagnostic', action='store_true',
                        help='Log the last rendered camera at frame receipt for offline scoring')
    parser.add_argument('--camera-probe-after-reference', type=float, metavar='SECONDS',
                        help='At a stationary loss past this reference time, capture paired camera offsets and end the drive')
    parser.add_argument('--lab-start-frame', type=int,
                        help='Place the solo test scooter from a parent recording frame, then localize from live video')
    parser.add_argument('--observation-hz', type=int, choices=(5, 8), default=5,
                        help='compare fixed request cadences under the same 250 ms freshness checks')
    parser.add_argument('--record-drive', action='store_true', help='archive continuous live canvas footage')
    parser.add_argument('--archive-receiver-window', type=float, nargs=2, metavar=('START', 'END'),
                        help='archive exact receiver JPEGs for up to 30 seconds of a recorded drive')
    parser.add_argument('--end-handbrake', action='store_true', help='use the native parking brake at a zero speed target')
    parser.add_argument('--analog-pedals', action='store_true', help='regulate speed through the native analog triggers')
    parser.add_argument('--coast-first', action='store_true', help='test a coast band before braking')
    parser.add_argument('--smooth-visual-drive', action='store_true',
                        help='compare continuous visual pace and curve-aware steering in the browser lab')
    parser.add_argument('--straight-visual-pace', action='store_true',
                        help='test bounded correction of short recorded pace dips on straight segments')
    parser.add_argument('--smooth-recorded-speed', action='store_true', help='test a median-filtered speed reference')
    parser.add_argument('--visual-pace-limit', type=int, choices=range(10, 31),
                        help='use camera-relative pace units and exclude speed telemetry from control')
    parser.add_argument('--refresh-headroom', action='store_true',
                        help='request the next frame earlier near the descriptor refresh boundary')
    parser.add_argument('--full-throttle-stress', action='store_true',
                        help='request full native gas on each qualified moving plan in the solo browser')
    parser.add_argument('--strict-descriptor-ratio', action='store_true',
                        help='compare a tighter descriptor ratio while keeping all geometry gates')
    parser.add_argument('--descriptor-refresh-seconds', type=float, choices=(.8, 1.6, 3.2), default=.8,
                        help='compare refresh intervals while verifying current map-anchor PnP on every frame')
    parser.add_argument('--refresh-weak-flow', action='store_true',
                        help='refresh a thinning flow track from current agreeing descriptor measurements')
    parser.add_argument('--rescue-spatial-support', action='store_true',
                        help='retry one wider neighborhood after poor image coverage on a recent track')
    parser.add_argument('--reference-lk', nargs=3, metavar=('JOB', 'ROUTE', 'SHA256'),
                        action='append', default=[], help='use source-bound measured Reference LK for one job')
    parser.add_argument('--reference-lk-on-loss', type=Path, metavar='JOB', action='append', default=[],
                        help='start that bound job with the sparse tracker and switch to native LK on loss')
    parser.add_argument('--reference-midpoints', nargs=3, metavar=('JOB', 'BANK', 'RECEIPT_SHA256'),
                        action='append', default=[], help='try source-bound midpoint references on weak temporal support')
    parser.add_argument('--full-frame-reserve', nargs=7,
                        metavar=('PRIMARY_JOB', 'ALTERNATE_JOB', 'CAPTURE', 'LK_ROUTE', 'LK_SHA', 'ALIGNMENT', 'ALIGNMENT_SHA'),
                        help='use a fitted native reserve after losing a pose in one aligned downstream window')
    parser.add_argument('--reference-neighborhood', action='store_true',
                        help='also test nearby views after this localizer confirms its own current pose')
    parser.add_argument('--reference-temporal', action='store_true',
                        help='track verified native landmarks on adjacent live images between reference checks')
    parser.add_argument('--reference-refresh-seconds', type=float, choices=(.8, 1.6), default=.8,
                        help='compare the independent native reference refresh interval during temporal tracking')
    parser.add_argument('--bounded-reference-refresh', action='store_true',
                        help='compare bounded current-image tracking after a missed reference refresh')
    parser.add_argument('--two-frame-reference-refresh', action='store_true',
                        help='allow a second fresh measurement within the same bounded refresh deadline')
    parser.add_argument('--replenish-reference-anchors', action='store_true',
                        help='test two nearby measured reference views while current anchored tracking is still valid')
    parser.add_argument('--reference-distinct-support', action='store_true',
                        help='withhold repeated exact native landmark measurements during reacquisition')
    parser.add_argument('--reference-loss-context', action='store_true',
                        help='check one prior reference for competing geometry during reacquisition')
    parser.add_argument('--heading-preview', action='store_true',
                        help='compare steering with a bounded preview of recorded camera headings')
    parser.add_argument('--stationary-acquisition', action='store_true',
                        help='collect distinct startup pose votes while visual pace is being measured')
    parser.add_argument('--startup-reference-ambiguity-check', action='store_true',
                        help='check more native reference views when startup support is spatially narrow')
    parser.add_argument('--corridor-correction', action='store_true',
                        help='compare steering correction for lateral departure from the recorded camera path')
    parser.add_argument('--constrain-pose-candidates', action='store_true',
                        help='reject unreachable pose candidates before confirmation')
    parser.add_argument('--prefer-early-overlap', action='store_true',
                        help='use the first verified edge when a complete overlap fails and both edges qualify')
    parser.add_argument('--warm-primary-at-handoff', action='store_true',
                        help='reacquire with the primary descriptors before a verified seam after native recovery')
    parser.add_argument('--retry-primary-after-native-loss', action='store_true',
                        help='give the primary solver another chance after two fresh native misses')
    parser.add_argument('--report-roads', type=Path, help='generate reports with this inspected road graph')
    parser.add_argument('--report-teacher', type=Path, help='include this native road reference in the reports')
    args = parser.parse_args()
    live_conditions = None
    if args.live_hour is not None or args.live_weather is not None:
        live_conditions = dict(hour=12 if args.live_hour is None else args.live_hour,
                               weatherId=0 if args.live_weather is None else args.live_weather, headlights=False)
        try:
            conditions.validate_conditions(live_conditions)
        except ValueError as error:
            parser.error(str(error))
    if bool(args.report_roads) != bool(args.report_teacher):
        parser.error('Supply both report inputs to generate reports after the drive')
    if args.analog_pedals and not (args.analog and args.end_handbrake):
        parser.error('Analog pedals require analog steering and a terminal handbrake')
    if args.coast_first and not args.analog_pedals:
        parser.error('Coast-first testing requires analog pedals')
    if args.next_job and (not args.parent_record or not args.analog_pedals or len(args.next_job) > 7):
        parser.error('Windowed replays need the parent recording, analog pedals and at most eight maps')
    if args.prefer_early_overlap and not args.next_job:
        parser.error('Early overlap selection requires multiple maps')
    if len(args.renderer_fallback) > 2:
        parser.error('Register at most two fallback renderer files')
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
           coast_first=args.coast_first, smooth_recorded_speed=args.smooth_recorded_speed,
           visual_pace_limit=args.visual_pace_limit, refresh_headroom=args.refresh_headroom,
           full_throttle_stress=args.full_throttle_stress, strict_descriptor_ratio=args.strict_descriptor_ratio,
           heading_preview=args.heading_preview,
           renderer_fallback=tuple(path.resolve() for path in args.renderer_fallback),
           descriptor_refresh_seconds=args.descriptor_refresh_seconds,
           reference_neighborhood=args.reference_neighborhood,
           reference_temporal=args.reference_temporal,
           reference_refresh_seconds=args.reference_refresh_seconds,
           bounded_reference_refresh=args.bounded_reference_refresh,
           two_frame_reference_refresh=args.two_frame_reference_refresh,
           replenish_reference_anchors=args.replenish_reference_anchors,
           reference_distinct_support=args.reference_distinct_support,
           reference_loss_context=args.reference_loss_context,
           reference_recovery_jobs=tuple(path.resolve() for path in args.reference_lk_on_loss),
           constrain_pose_candidates=args.constrain_pose_candidates, prefer_early_overlap=args.prefer_early_overlap,
           warm_primary_at_handoff=args.warm_primary_at_handoff, refresh_weak_flow=args.refresh_weak_flow,
           retry_primary_after_native_loss=args.retry_primary_after_native_loss,
           lab_start_frame=args.lab_start_frame, stationary_acquisition=args.stationary_acquisition,
           startup_reference_ambiguity_check=args.startup_reference_ambiguity_check,
           corridor_correction=args.corridor_correction,
           rescue_spatial_support=args.rescue_spatial_support, camera_diagnostic=args.camera_diagnostic,
           full_frame_reserve=tuple(Path(value).resolve() if i not in (4, 6) else value
                                    for i, value in enumerate(args.full_frame_reserve)) if args.full_frame_reserve else None,
           reference_lk_maps=tuple((Path(job).resolve(), Path(path).resolve(), sha)
                                   for job, path, sha in args.reference_lk),
           reference_midpoints=tuple((Path(job).resolve(), Path(path).resolve(), sha)
                                     for job, path, sha in args.reference_midpoints),
           archive_receiver_window=args.archive_receiver_window,
           camera_probe_after_reference=args.camera_probe_after_reference, smooth_visual_drive=args.smooth_visual_drive,
           straight_visual_pace=args.straight_visual_pace, live_conditions=live_conditions)
    if args.report_roads:
        from scripts.pilot.browser_route_lab.plot_faggio import generate

        generate(args.report_roads, args.report_teacher, output)


if __name__ == '__main__':
    main()

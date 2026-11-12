"""Bounded browser flight driven by Sphere JPEG poses and walk plans."""

from __future__ import annotations

import argparse
import base64
from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError

REPO = Path(__file__).resolve().parents[3]

from scripts.pilot.atomic_json import write_json
from scripts.pilot.browser_route_lab.capture_world import (
    DETAIL_STATE, WORLD, install_virtual_pointer_lock, read_share, require_virtual_pointer_lock,
    shifted_scenario, validate_scenario,
)
from scripts.pilot.browser_route_lab.limits import MAX_LAB_SECONDS
from scripts.pilot.route_replay_snapshot import discard_snapshot, snapshot

RUNTIME_FILES = (
    'motor_worker/walk_route.py', 'motor_worker/route_tracking.py',
    'motor_worker/route_localization.py', 'motor_worker/route_reference_view.py',
    'scripts/pilot/route_workspace.py', 'scripts/pilot/browser_route_lab/follow_world.py',
    'scripts/pilot/browser_route_lab/capture_world.py', 'scripts/pilot/browser_route_lab/limits.py',
    'scripts/pilot/browser_route_lab/conditions.py',
)
OBSERVATIONS_PER_SECOND = 5
MAX_OBSERVATIONS = MAX_LAB_SECONDS * OBSERVATIONS_PER_SECOND
MAX_JPEG_BYTES = 2 * 1024**2
MAX_CAPTURE_BYTES = 256 * 1024**2
ACQUISITION_STEP_PIXELS = 4
INITIAL_ACQUISITION_STEPS = 12
RECOVERY_ACQUISITION_STEPS = 6
RECOVERY_TURN_STEP_PIXELS = 20
RECOVERY_MAX_EPISODES = 3
RECOVERY_CONFIRMATION_STEPS = 3
RECOVERY_CONFIRMATION_ONLY_STEPS = 4
RECOVERY_MAX_PIXELS = (RECOVERY_ACQUISITION_STEPS * RECOVERY_TURN_STEP_PIXELS
                       + RECOVERY_CONFIRMATION_STEPS * ACQUISITION_STEP_PIXELS)
END_CONFIRMATION_STEPS = 3
OBSERVER = r"""({cameraDiagnostic = false, width = 960, height = 540, fitSource, reserveSource} = {}) => {
  const source = document.querySelector('canvas');
  if (fitSource && (source?.width !== fitSource[0] || source?.height !== fitSource[1]))
    throw Error('Live world canvas differs from the recorded uncropped source');
  if (!source) throw Error('Live world canvas is missing');
  const track = cameraDiagnostic ? null : source.captureStream(24).getVideoTracks()[0];
  const reader = track && new MediaStreamTrackProcessor({track, maxBufferSize:1}).readable.getReader();
  const canvas = new OffscreenCanvas(width,height);
  const ctx = canvas.getContext('2d',{alpha:false});
  const reserve = reserveSource ? new OffscreenCanvas(width,height) : null;
  const reserveCtx = reserve?.getContext('2d',{alpha:false});
  const drawFit = (context, frame, rect) => {
    const scale = Math.min(width / rect.width, height / rect.height);
    const w = rect.width * scale, h = rect.height * scale;
    context.fillStyle = 'black';
    context.fillRect(0, 0, width, height);
    context.drawImage(frame, (width - w) / 2, (height - h) / 2, w, h);
  };
  const encode = async target => {
    const blob = await target.convertToBlob({type:'image/jpeg',quality:.9});
    return new Promise((resolve,reject) => {
      const file = new FileReader();
      file.onload = () => resolve(file.result.split(',')[1]);
      file.onerror = reject;
      file.readAsDataURL(blob);
    });
  };
  let latest, lastRenderCaptureMs, pending, sequence = 0, stopped = false, error;
  const captureRender = (renderCanvas, camera) => {
    if (stopped || renderCanvas !== source) return;
    sequence++;
    if (!pending) return;
    const receive = pending;
    const observedAt = camera.renderAtMs;
    const timestamp = Math.round(observedAt * 1000);
    if (fitSource && (source.width !== fitSource[0] || source.height !== fitSource[1])) {
      error = `Unexpected source size ${source.width}x${source.height}`;
      receive(null);
      return;
    }
    try {
      // Snapshot the WebGL buffer before the renderer's task returns.
      const frame = new VideoFrame(renderCanvas, {timestamp});
      lastRenderCaptureMs = observedAt;
      error = undefined;
      receive({frame, sequence, observedAt, renderCameraForFrame:{...camera, renderSequence:sequence,
        frameTimestampUs:timestamp}});
    } catch (failure) {
      error = failure.message;
      receive(null);
    }
  };
  if (cameraDiagnostic) globalThis.sphereLabCaptureRender = captureRender;
  const nextRender = () => new Promise(resolve => {
    if (pending) throw Error('Another render capture is in progress');
    const timer = setTimeout(() => pending?.(null), 120);
    pending = frame => {
      clearTimeout(timer);
      pending = undefined;
      resolve(frame);
    };
  });
  const pump = reader && (async () => {
    try {
      while (!stopped) {
        const {done,value} = await reader.read();
        if (done) break;
        if (fitSource && (value.visibleRect.width !== fitSource[0] || value.visibleRect.height !== fitSource[1])) {
          error = `Unexpected source size ${value.visibleRect.width}x${value.visibleRect.height}`;
          value.close();
          latest?.frame.close();
          latest = null;
          continue;
        }
        error = undefined;
        latest?.frame.close();
        latest = {frame:value, sequence:++sequence, observedAt:performance.now()};
      }
    } catch (failure) { error = failure.message; }
  })();
  window.sphereLiveObserver = {
    status() {
      const capturedAt = cameraDiagnostic ? lastRenderCaptureMs : latest?.observedAt;
      return {sequence,error,ageMs:capturedAt === undefined ? null : performance.now()-capturedAt};
    },
    async jpeg(lastSequence, needReserve = false) {
      if (stopped) return null;
      const current = cameraDiagnostic ? await nextRender() : latest;
      if (stopped || !current || current.sequence === lastSequence) {
        if (cameraDiagnostic) current?.frame.close();
        return null;
      }
      const ageAtReadMs = performance.now()-current.observedAt;
      const frameTimestampUs = current.frame.timestamp;
      const rect = current.frame.visibleRect;
      const dual = needReserve && reserveCtx && rect.width === reserveSource[0] && rect.height === reserveSource[1];
      try {
        if (fitSource) {
          drawFit(ctx, current.frame, rect);
        } else {
          const cropWidth = Math.min(rect.width,rect.height*width/height);
          const cropHeight = Math.min(rect.height,rect.width*height/width);
          ctx.drawImage(current.frame,(rect.width-cropWidth)/2,(rect.height-cropHeight)/2,
                        cropWidth,cropHeight,0,0,width,height);
        }
        // Draw both representations before the stream pump can close its VideoFrame.
        if (dual) drawFit(reserveCtx, current.frame, rect);
      } finally {
        if (cameraDiagnostic) current.frame.close();
      }
      const [bytes, reserveJpeg] = dual
        ? await Promise.all([encode(canvas), encode(reserve)])
        : [await encode(canvas)];
      return {jpeg:bytes,sequence:current.sequence,frameTimestampUs,observedAtMs:current.observedAt,
              ageAtReadMs,ageMs:performance.now()-current.observedAt,
              reserveJpeg,
              renderCameraForFrame:current.renderCameraForFrame};
    },
    async stop() {
      stopped=true;
      if (globalThis.sphereLabCaptureRender === captureRender) delete globalThis.sphereLabCaptureRender;
      pending?.(null);
      await reader?.cancel().catch(() => {});
      track?.stop();
      await pump;
      latest?.frame.close();
      latest=null;
      lastRenderCaptureMs=undefined;
    }
  };
}"""


def render_camera_for_frame(render, *, sequence, timestamp_us, browser_ms):
    """Validate an exact renderer snapshot. Camera data is for offline scoring."""
    if (not isinstance(render, dict)
            or type(sequence) is not int or sequence < 1
            or type(timestamp_us) is not int or timestamp_us < 0
            or type(browser_ms) not in (int, float) or not math.isfinite(browser_ms)
            or type(render.get('renderSequence')) is not int or render['renderSequence'] != sequence
            or type(render.get('frameTimestampUs')) is not int or render['frameTimestampUs'] != timestamp_us
            or render.get('renderAtMs') != browser_ms or abs(timestamp_us - browser_ms * 1000) > .501):
        return None
    for name, count in (('position', 3), ('quaternion', 4), ('projection', 4)):
        values = render.get(name)
        if (not isinstance(values, list) or len(values) != count
                or any(type(value) not in (int, float) or not math.isfinite(value) for value in values)):
            return None
    return render


INPUT_LEASE = r"""(allowHandbrake = false) => {
  const allowed = new Set(['KeyW','KeyA','KeyS','KeyD']);
  if (allowHandbrake) allowed.add('Space');
  const held = new Set(), events = [];
  let deadline = 0, timer;
  const emit = (action, code, reason) => {
    window.dispatchEvent(new KeyboardEvent(action === 'down' ? 'keydown' : 'keyup', {
      code, key:code === 'Space' ? ' ' : code.slice(3).toLowerCase(), bubbles:true, cancelable:true, repeat:false,
    }));
    events.push({action,key:code,atMs:performance.now(),reason});
  };
  const sourceAge = () => window.sphereLiveObserver?.status().ageMs;
  const clearTimer = () => { clearTimeout(timer); timer = undefined; };
  const expire = (reason) => {
    clearTimer();
    for (const key of held) emit('up', key, reason);
    held.clear();
  };
  const check = () => {
    clearTimer();
    if (!held.size) return;
    const now = performance.now(), age = sourceAge();
    if (now >= deadline) return expire('reply_timeout');
    if (typeof age !== 'number' || !Number.isFinite(age) || age < 0 || age >= 250)
      return expire('source_stale');
    timer = setTimeout(check, Math.max(1, Math.min(25, deadline-now, 250-age)));
  };
  const state = () => ({held:[...held],events:events.splice(0),nowMs:performance.now(),
                        leaseDeadlineMs:held.size ? deadline : null});
  window.sphereFlightLease = {
    poll() { return state(); },
    apply(keys) {
      if (!Array.isArray(keys) || keys.length > 4 || keys.some(key => !allowed.has(key)))
        throw new Error('Invalid leased flight keys');
      check();
      const age = sourceAge();
      const next = new Set(typeof age === 'number' && Number.isFinite(age) && age >= 0 && age < 250 ? keys : []);
      for (const key of held) if (!next.has(key)) { emit('up',key,'transition'); held.delete(key); }
      deadline = performance.now()+250;
      for (const key of next) if (!held.has(key)) { held.add(key); emit('down',key,'transition'); }
      check();
      return state();
    },
  };
}"""


class BrowserInputLease:
    def __init__(self, page, *, allow_handbrake=False):
        self.page, self.installed = page, False
        self.allow_handbrake = allow_handbrake

    def apply(self, desired):
        if not self.installed:
            if self.allow_handbrake:
                self.page.evaluate(INPUT_LEASE, True)
            else:
                self.page.evaluate(INPUT_LEASE)
            self.installed = True
        return self.page.evaluate('keys => window.sphereFlightLease.apply(keys)', sorted(desired))

    def poll(self):
        return self.page.evaluate('() => window.sphereFlightLease.poll()')



def motion_keys(stick):
    if (not isinstance(stick, (list, tuple)) or len(stick) != 2
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in stick)):
        raise ValueError('Invalid planned stick')
    x, y = stick
    if math.hypot(x, y) < .06:
        return set()
    keys = set()
    if abs(x) > .414 * abs(y):
        keys.add('KeyD' if x > 0 else 'KeyA')
    if abs(y) > .414 * abs(x):
        keys.add('KeyS' if y > 0 else 'KeyW')
    return keys


def frame_qualified(result, source_age_ms):
    return (type(source_age_ms) in (int, float) and math.isfinite(source_age_ms)
            and 0 <= source_age_ms < 250 and result['pose']['state'] == 'localized'
            and result['walk']['phase'] == 'following')


def source_age_upper_bound(observed, host_read_started, host_now):
    # The host starts the read before the browser timestamps it. Count JPEG
    # encoding once, in the host round trip, instead of in both clocks.
    return observed['ageAtReadMs'] + (host_now - host_read_started) * 1000


def camera_motion(look):
    if (not isinstance(look, (list, tuple)) or len(look) != 3
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in look)):
        raise ValueError('Invalid planned camera direction')
    yaw = math.atan2(look[0], look[2])
    pitch = math.atan2(look[1], math.hypot(look[0], look[2]))
    return (round(max(-80, min(80, yaw * .45 / .0022))),
            round(max(-40, min(40, pitch * .45 / .0022))))


class FlightInputs:
    def __init__(self, page, events, elapsed, lease=None):
        self.page, self.events, self.elapsed = page, events, elapsed
        self.held = set()
        self.lease = lease

    def _lease_state(self, state):
        delivered_at = self.elapsed()
        for event in state['events']:
            age = max(0, state['nowMs'] - event['atMs']) / 1000
            self.events.append(dict(seconds=delivered_at-age, action=event['action'], key=event['key'],
                                    browserAtMs=event['atMs'], reason=event['reason'],
                                    recordedAtSeconds=delivered_at))
        self.held = set(state['held'])

    def _leased_keys(self, desired):
        self._lease_state(self.lease.apply(desired))

    def sync(self):
        if self.lease is not None and self.lease.installed:
            if self.page.is_closed():
                raise RuntimeError('Browser page closed before input lease snapshot')
            self._lease_state(self.lease.poll())

    def set_keys(self, desired):
        if self.page.is_closed():
            raise RuntimeError('Browser page closed before applying controls')
        if self.lease is not None:
            self._leased_keys(desired)
            return
        for key in sorted(self.held - desired):
            self.page.keyboard.up(key)
            self.held.remove(key)
            self.events.append(dict(seconds=self.elapsed(), action='up', key=key))
        for key in sorted(desired - self.held):
            # A failing browser call may already have delivered key-down.
            self.held.add(key)
            self.page.keyboard.down(key)
            self.events.append(dict(seconds=self.elapsed(), action='down', key=key))

    def release(self):
        failures = []
        if self.page.is_closed():
            if self.held:
                self.events.append(dict(seconds=self.elapsed(), action='page_closed', keys=sorted(self.held)))
            self.held.clear()
            return failures
        if self.lease is not None:
            if self.lease.installed:
                try:
                    self._leased_keys(set())
                except Exception as error:
                    failures.append(f'Releasing browser input lease: {type(error).__name__}: {error}')
            return failures
        for key in sorted(self.held):
            try:
                self.page.keyboard.up(key)
                self.held.remove(key)
                self.events.append(dict(seconds=self.elapsed(), action='up', key=key))
            except Exception as error:
                failures.append(f'Releasing {key}: {type(error).__name__}: {error}')
        return failures


class FrameWatchdog:
    def __init__(self, controls, clock=time.perf_counter):
        self.controls, self.clock = controls, clock
        self.source_at = None
        self.paused = False

    def received(self, evaluation_started, browser_age_ms):
        self.source_at = evaluation_started - browser_age_ms / 1000
        self.paused = False

    def poll(self):
        if self.source_at is None or self.paused:
            return []
        age = self.clock() - self.source_at
        if age < .25:
            return []
        self.paused = True
        failures = self.controls.release()
        self.controls.events.append(dict(seconds=self.controls.elapsed(), action='frame_pause',
                                         sourceAgeUpperBoundMs=age * 1000))
        return failures


class AcquisitionSweep:
    def __init__(self, clock=time.perf_counter, *, maximum_steps=INITIAL_ACQUISITION_STEPS,
                 step_pixels=ACQUISITION_STEP_PIXELS):
        self.steps = 0
        self.maximum_steps = maximum_steps
        self.step_pixels = step_pixels
        self.pixels_used = 0
        self.acquired = False
        self.last_submitted_sha = None
        self.last_adjusted_at = None
        self.deferred_duplicates = 0
        self.clock = clock

    def accept(self, jpeg_sha):
        now = self.clock()
        if (not self.acquired and self.steps and jpeg_sha == self.last_submitted_sha
                and self.last_adjusted_at is not None and now - self.last_adjusted_at < .25):
            self.deferred_duplicates += 1
            return False
        self.last_submitted_sha = jpeg_sha
        self.last_adjusted_at = None
        return True

    def adjustment(self, qualified, source_age_ms):
        if qualified:
            self.acquired = True
        elif not self.acquired and 0 <= source_age_ms < 250 and self.steps < self.maximum_steps:
            self.steps += 1
            self.pixels_used += abs(self.step_pixels)
            self.last_adjusted_at = self.clock()
            return self.step_pixels
        return 0

    def nudge_on_repeat(self, jpeg_sha, source_age_ms):
        # A late pose reply cannot steer the camera. If the next current frame
        # repeats its pixels, a bounded stationary scan can still request a new view.
        if jpeg_sha == self.last_submitted_sha and self.last_adjusted_at is None:
            return self.adjustment(False, source_age_ms)
        return 0


class RecoverySweep:
    """Bound search and reserve a short confirmation after verified geometry returns."""

    def __init__(self, clock=time.perf_counter):
        self.clock = clock
        self.episodes = []
        self.confirmation_only = None
        self.active = None
        self.armed = False
        self.last_submitted_sha = None
        self.last_qualified_yaw = 0

    def accept(self, jpeg_sha):
        if self.active is not None and not self.active.accept(jpeg_sha):
            return False
        self.last_submitted_sha = jpeg_sha
        return True

    def adjustment(self, qualified, source_age_ms, pose_state, plan_phase, *, yaw_pixels=0):
        if qualified:
            if self.active is not None:
                self.active.acquired = True
            self.active = None
            self.armed = True
            self.last_qualified_yaw = yaw_pixels
            return 0
        if not 0 <= source_age_ms < 250 or plan_phase != 'waiting':
            return 0
        if self.active is None:
            if not self.armed or pose_state not in ('unknown', 'confirming'):
                return 0
            direction = -1 if self.last_qualified_yaw < 0 else 1
            if len(self.episodes) < RECOVERY_MAX_EPISODES:
                step = ACQUISITION_STEP_PIXELS
                if abs(self.last_qualified_yaw) >= 25:
                    step = RECOVERY_TURN_STEP_PIXELS * direction
                self.active = AcquisitionSweep(self.clock, maximum_steps=RECOVERY_ACQUISITION_STEPS,
                                               step_pixels=step)
                self.episodes.append(self.active)
            else:
                if self.confirmation_only is not None or pose_state != 'confirming':
                    return 0
                remaining_pixels = RECOVERY_MAX_EPISODES * RECOVERY_MAX_PIXELS - sum(
                    episode.pixels_used for episode in self.episodes)
                # Two confirming replies can precede the planner's three localized replies.
                steps = min(RECOVERY_CONFIRMATION_ONLY_STEPS, remaining_pixels // ACQUISITION_STEP_PIXELS)
                if steps == 0:
                    return 0
                self.active = self.confirmation_only = AcquisitionSweep(
                    self.clock, maximum_steps=steps, step_pixels=ACQUISITION_STEP_PIXELS * direction)
            self.armed = False
            self.active.last_submitted_sha = self.last_submitted_sha
        # Keep changing real views through localized/waiting: the walk planner
        # still requires its own three fresh localized observations before W.
        if (self.active.steps == self.active.maximum_steps == RECOVERY_ACQUISITION_STEPS
                and pose_state in ('confirming', 'localized')):
            self.active.maximum_steps += RECOVERY_CONFIRMATION_STEPS
            self.active.step_pixels = ACQUISITION_STEP_PIXELS if self.active.step_pixels > 0 else -ACQUISITION_STEP_PIXELS
        return self.active.adjustment(False, source_age_ms)

    def report(self):
        confirmation = self.confirmation_only
        return dict(episodes=len(self.episodes), active=self.active is not None,
                    completed=sum(episode.acquired for episode in self.episodes),
                    steps=[episode.steps for episode in self.episodes],
                    confirmationOnlySteps=confirmation.steps if confirmation else 0,
                    confirmationOnlyCompleted=bool(confirmation and confirmation.acquired),
                    pixelsUsed=sum(episode.pixels_used for episode in self.episodes)
                    + (confirmation.pixels_used if confirmation else 0),
                    deferredDuplicateFrames=sum(episode.deferred_duplicates for episode in self.episodes)
                    + (confirmation.deferred_duplicates if confirmation else 0),
                    maximumEpisodes=RECOVERY_MAX_EPISODES, maximumPixelsPerEpisode=RECOVERY_MAX_PIXELS,
                    maximumTotalPixels=RECOVERY_MAX_EPISODES * RECOVERY_MAX_PIXELS,
                    maximumDuplicateWaitMs=250)


def control_adjustment(result, source_age_ms, controls, initial, recovery, end_confirmation):
    qualified = frame_qualified(result, source_age_ms)
    plan = result['walk']
    # Release translational controls before any acquisition camera movement.
    controls.set_keys(motion_keys(plan['stick']) if qualified else set())
    look = plan.get('targetViewCamera') if qualified else None
    delta_x, delta_y = camera_motion(look) if look is not None else (0, 0)
    optical_kind = None
    initial_step = initial.adjustment(qualified, source_age_ms) if qualified or plan['phase'] == 'waiting' else 0
    recovery_step = recovery.adjustment(
        qualified, source_age_ms, result['pose']['state'], plan['phase'], yaw_pixels=delta_x)
    if initial_step or recovery_step:
        delta_x, delta_y = initial_step or recovery_step, 0
        optical_kind = 'initial_acquisition' if initial_step else 'recovery_acquisition'
    elif plan.get('reason') == 'walk_confirming_end' and result['pose']['state'] == 'localized':
        delta_x = end_confirmation.adjustment(False, source_age_ms)
        if delta_x:
            optical_kind = 'end_confirmation'
    return delta_x, delta_y, optical_kind


def file_sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def hashes_unchanged(root, expected):
    try:
        return bool(expected) and all(file_sha(root / name) == digest for name, digest in expected.items())
    except OSError:
        return False


def save_frame(output, raw, sequence, observed, seconds):
    if (not 0 < len(raw) <= MAX_JPEG_BYTES or type(sequence) is not int
            or not 1 <= sequence <= MAX_OBSERVATIONS):
        raise ValueError('Exact JPEG capture exceeds the bounded frame budget')
    path = output / 'frames' / f'{sequence:06d}.jpg'
    with path.open('xb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return dict(seconds=seconds, sequence=sequence, sourceFrame=observed['sequence'],
                sourceTimestampUs=observed['frameTimestampUs'], browserReportedAgeMs=observed['ageMs'],
                browserAgeAtReadMs=observed['ageAtReadMs'],
                jpegSha256=hashlib.sha256(raw).hexdigest(), jpegBytes=len(raw),
                jpeg=str(path.relative_to(output)))


def serve(folder, info, motor_python):
    from scripts.pilot.route_cpu_runtime import initialize_route_cpu_runtime
    initialize_route_cpu_runtime()
    from scripts.pilot.reconstruction_service import BoundedServer, Jobs, handler

    server = BoundedServer(('127.0.0.1', 0), BaseHTTPRequestHandler)
    jobs = Jobs(folder, motor_python)
    server.RequestHandlerClass = handler(jobs, 'http://127.0.0.1:3015', server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    write_json(info, dict(port=server.server_address[1]))
    try:
        sys.stdin.readline()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)
    if thread.is_alive():
        raise RuntimeError('Motor HTTP server did not close')


def close_worker(worker):
    if worker is None:
        return True
    if worker.stdin is not None:
        try:
            worker.stdin.close()
        except OSError:
            pass
    try:
        worker.wait(timeout=15)
    except subprocess.TimeoutExpired:
        worker.terminate()
        try:
            worker.wait(timeout=5)
        except subprocess.TimeoutExpired:
            worker.kill()
            worker.wait(timeout=5)
    return worker.returncode == 0


def follow(job, scenario, output, seconds, motor_python, *, experimental_worker=None):
    worker_entry = ['-m', 'scripts.pilot.browser_route_lab.follow_world', '--serve-only']
    worker_identity = None
    if experimental_worker is not None:
        script = Path(experimental_worker).resolve(strict=True)
        if not script.is_file() or script.suffix != '.py' or not script.is_relative_to(REPO / '.local-pilot'):
            raise ValueError('Experimental worker must be a local pilot script')
        worker_entry = [str(script)]
        worker_identity = dict(path=script.relative_to(REPO).as_posix(), sha256=file_sha(script))

    params = {field: ','.join(str(value) for value in scenario[field]) for field in ('at', 'to')}
    source_url = f'{WORLD}?{urlencode(dict(params, m="f"), safe=",")}'
    output.mkdir(parents=True, exist_ok=False)
    (output / 'frames').mkdir()
    rows, inputs, errors, cleanup_errors = [], [], [], []
    source_hashes, runtime_hashes = {}, {}
    opened = False
    worker = worker_log = None
    controls = None
    sweep = AcquisitionSweep()
    recovery_sweep = RecoverySweep()
    end_confirmation = AcquisitionSweep(maximum_steps=END_CONFIRMATION_STEPS)
    failure = None
    snapshot_receipt = None
    began = time.perf_counter()
    sid, epoch = secrets.token_hex(16), secrets.token_hex(16)
    secret, identity = secrets.token_hex(32), secrets.token_hex(16)
    target = output / 'jobs' / identity
    port = None
    phase = 'starting'
    progress_every = max(5, math.ceil(seconds / 12))

    def elapsed():
        return time.perf_counter() - began

    def report():
        return dict(
            schema='sphere-public-world-closed-loop-flight-v1', phase=phase,
            browserClosedLoop=True, AndroidActions=0, vehiclePhysics=False,
            experimentalWorker=worker_identity,
            controls='public WASD flight and pointer movement', coordinatesUsedByPlanner=False,
            evaluationCoordinates='rounded public URL only', source=str(job), sourceUrl=source_url,
            scenario=scenario, secondsLimit=seconds, observationRateLimitHz=5,
            initialSweep=dict(steps=sweep.steps, acquired=sweep.acquired,
                              deferredDuplicateFrames=sweep.deferred_duplicates,
                              maximumPixels=INITIAL_ACQUISITION_STEPS * ACQUISITION_STEP_PIXELS),
            recoverySweep=recovery_sweep.report(),
            endConfirmationSweep=dict(steps=end_confirmation.steps,
                                      maximumPixels=END_CONFIRMATION_STEPS * ACQUISITION_STEP_PIXELS),
            opticalSweepBudget=dict(initialMaximumPixels=INITIAL_ACQUISITION_STEPS * ACQUISITION_STEP_PIXELS,
                                    recoveryMaximumPixels=RECOVERY_MAX_EPISODES * RECOVERY_MAX_PIXELS,
                                    combinedMaximumPixels=(INITIAL_ACQUISITION_STEPS + END_CONFIRMATION_STEPS)
                                    * ACQUISITION_STEP_PIXELS
                                    + RECOVERY_MAX_EPISODES * RECOVERY_MAX_PIXELS),
            inputLease=dict(poseAdmissionMaximumAgeMs=250, maximumHoldAfterAcceptedReplyMs=250,
                            observerMaximumSourceAgeMs=250,
                            renewal='fresh_localized_following_replies_only',
                            keyDelivery='public_window_KeyboardEvent',
                            timing='browser_event_age_subtracted_from_host_drain_time_upper_bound',
                            crossThreadPlaywright=False),
            sourceAgeBasis='browser_age_at_read_start_plus_host_evaluate_to_reply_elapsed',
            sourceAgeMeasurement='conservative_upper_bound_including_protocol_return_and_frame_fsync',
            sourceHashes=source_hashes,
            sourceUnchanged=hashes_unchanged(job, source_hashes),
            runtimeSources=runtime_hashes,
            runtimeUnchanged=hashes_unchanged(REPO, runtime_hashes),
            browserInputEvents=len(inputs), poseCounts=dict(Counter(
                row['pose']['state'] for row in rows if row.get('pose'))),
            planReasons=dict(Counter(row['plan']['reason'] for row in rows if row.get('plan'))),
            worldErrors=errors, failure=failure, cleanupErrors=cleanup_errors,
            observations=rows, inputs=inputs,
        )

    def save_progress():
        write_json(output / 'progress.json', report())

    def request(action, body=None, raw=None, sequence=None):
        headers = {'Origin': 'http://127.0.0.1:3015', 'X-Sphere-Reconstruction': '1', 'X-Job-Key': secret}
        if raw is not None:
            if controls is not None:
                controls.sync()
            headers.update({'Content-Type': 'image/jpeg', 'X-Route-Session': sid,
                            'X-Capture-Epoch': epoch, 'X-Frame-Sequence': str(sequence),
                            'X-Walk-Motion': '1' if controls and controls.held else '0'})
        else:
            raw = json.dumps(body).encode()
        uri = f'http://127.0.0.1:{port}/jobs/{identity}/navigation/{action}'
        try:
            with urlopen(Request(uri, data=raw, headers=headers), timeout=10) as reply:
                return json.load(reply)
        except HTTPError as error:
            raise RuntimeError(f'{action}: HTTP {error.code}: {error.read().decode()[:500]}') from error

    save_progress()
    try:
        runtime_hashes = {name: file_sha(REPO / name) for name in RUNTIME_FILES}
        if worker_identity is not None:
            runtime_hashes[worker_identity['path']] = worker_identity['sha256']
        snapshot_receipt = snapshot(job, target, secret)
        source_hashes = snapshot_receipt['sourceHashes']
        capture = json.loads((target / 'input/manifest.json').read_bytes())
        if capture.get('diagnosticSource', {}).get('captureView', 'flight') != 'flight':
            raise ValueError('A driving capture cannot be followed with flight controls')
        server_info = output / 'server-info.json'
        worker_log = (output / 'worker.log').open('xb')
        worker = subprocess.Popen(
            [str(motor_python), *worker_entry,
             '--server-root', str(output / 'jobs'), '--server-info', str(server_info),
             '--motor-python', str(motor_python)],
            cwd=REPO, stdin=subprocess.PIPE, stdout=worker_log, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        deadline = time.perf_counter() + 20
        while not server_info.exists():
            if worker.poll() is not None or time.perf_counter() >= deadline:
                raise RuntimeError('Motor HTTP worker failed before binding a loopback port')
            time.sleep(.05)
        port = json.loads(server_info.read_bytes())['port']
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel='chrome', headless=True)
            page = browser.new_page(viewport={'width': 1280, 'height': 720}, device_scale_factor=1)
            install_virtual_pointer_lock(page)
            controls = FlightInputs(page, inputs, elapsed, BrowserInputLease(page))
            watchdog = FrameWatchdog(controls)
            try:
                page.on('response', lambda reply: errors.append([reply.url, reply.status])
                        if '/game/world/' in reply.url and reply.status >= 400 else None)
                page.on('requestfailed', lambda req: errors.append([req.url, req.failure])
                        if '/game/world/' in req.url else None)
                page.goto(source_url, wait_until='domcontentloaded', timeout=45000)
                page.wait_for_function(f'() => ({DETAIL_STATE})().ready', timeout=90000)
                require_virtual_pointer_lock(page)
                resume = page.get_by_role('button', name='Продолжить', exact=True)
                if resume.is_visible():
                    resume.click()
                if not page.evaluate('!!document.pointerLockElement'):
                    page.locator('canvas').first.click()
                for _ in range(3):
                    page.keyboard.press('F7')
                wheel_steps = scenario.get('wheelSteps', 10)
                if type(wheel_steps) is not int or not 0 <= wheel_steps <= 12:
                    raise ValueError('wheelSteps must be between 0 and 12')
                for _ in range(wheel_steps):
                    page.mouse.wheel(0, 300)
                    page.wait_for_timeout(60)
                page.wait_for_timeout(2500)
                if not page.evaluate('!!document.pointerLockElement'):
                    raise RuntimeError('Public flight controls have no pointer lock')
                page.evaluate(OBSERVER)
                page.wait_for_function('sphereLiveObserver.status().sequence >= 2', timeout=6000)
                request('walk-start', dict(id=sid, captureEpoch=epoch, width=960, height=540,
                        sceneConfirmed=True, footCameraAssumptionConfirmed=True,
                        startMode='recognized_route', cameraTracking=True,
                        cameraControl='continuous_drag_v1', clientVersion='walk_live_v8'))
                opened = True
                began = time.perf_counter()
                phase = 'following'
                frame_sequence, observation_sequence, captured_bytes = 0, 0, 0
                startup_waiting = True
                page.screenshot(path=str(output / 'first-browser.png'))

                def move_camera(dx, dy, purpose):
                    applied = page.evaluate('delta => { '
                        'const age = window.sphereLiveObserver?.status().ageMs; '
                        'if (!document.pointerLockElement || !Number.isFinite(age) || age < 0 || age >= 250) return false; '
                        'document.dispatchEvent(new MouseEvent("mousemove", '
                        '{movementX:delta[0],movementY:delta[1],bubbles:true})); return true; }', [dx, dy])
                    if not applied:
                        raise RuntimeError('Camera input lost its browser lock or fresh source')
                    inputs.append(dict(seconds=elapsed(), action='look', dx=dx, dy=dy, purpose=purpose))

                while elapsed() < seconds and observation_sequence < MAX_OBSERVATIONS:
                    tick = time.perf_counter()
                    observed = page.evaluate('sequence => sphereLiveObserver.jpeg(sequence)', frame_sequence)
                    delivered_at = time.perf_counter()
                    if observed is None:
                        was_paused = watchdog.paused
                        release_failures = watchdog.poll()
                        if release_failures:
                            raise RuntimeError('; '.join(release_failures))
                        if watchdog.paused and not was_paused:
                            save_progress()
                        page.wait_for_timeout(30)
                        continue
                    watchdog.received(tick, observed['ageAtReadMs'])
                    frame_sequence = observed['sequence']
                    raw = base64.b64decode(observed['jpeg'], validate=True)
                    jpeg_sha = hashlib.sha256(raw).hexdigest()
                    if startup_waiting and not controls.held:
                        delta = sweep.nudge_on_repeat(jpeg_sha, source_age_upper_bound(observed, tick, delivered_at))
                        if delta:
                            move_camera(delta, 0, 'initial_repeat_acquisition')
                    if (not sweep.accept(jpeg_sha) or not recovery_sweep.accept(jpeg_sha)
                            or not end_confirmation.accept(jpeg_sha)):
                        page.wait_for_timeout(30)
                        continue
                    if captured_bytes + len(raw) > MAX_CAPTURE_BYTES:
                        raise ValueError('Exact JPEG capture exceeds the bounded frame budget')
                    observation_sequence += 1
                    row = save_frame(output, raw, observation_sequence, observed, elapsed())
                    sha = row['jpegSha256']
                    captured_bytes += len(raw)
                    rows.append(row)
                    result = request('observe-jpeg', raw=raw, sequence=observation_sequence)
                    source_age = source_age_upper_bound(observed, tick, time.perf_counter())
                    row['browserRoundTripMs'] = (delivered_at - tick) * 1000
                    if result['jpegSha256'] != sha or result['physicalActions'] != 0:
                        raise RuntimeError('HTTP pose reply did not bind exact browser JPEG')
                    pose, plan = result['pose'], result['walk']
                    startup_waiting = plan['phase'] == 'waiting'
                    delta_x, delta_y, optical_kind = control_adjustment(
                        result, source_age, controls, sweep, recovery_sweep, end_confirmation)
                    if delta_x or delta_y:
                        move_camera(delta_x, delta_y, optical_kind or 'route_following')
                    row.update(sourceAgeAtReplyMs=source_age, stale=not (0 <= source_age < 250),
                               pose=pose, plan=plan, method=result['method'],
                               localizationDiagnostic=result.get('localizationDiagnostic'),
                               browserKeys=sorted(controls.held),
                               cameraMouse=[delta_x, delta_y], evaluationCamera=read_share(page.url))
                    if observation_sequence % progress_every == 0:
                        save_progress()
                    if plan['phase'] in ('stopped', 'arrived'):
                        phase = plan['phase']
                        break
                    wait = 1 / OBSERVATIONS_PER_SECOND - (time.perf_counter() - tick)
                    page.wait_for_timeout(max(0, math.ceil(wait * 1000)))
                if phase == 'following':
                    phase = 'duration_complete'
            finally:
                cleanup_errors.extend(controls.release())
                if not page.is_closed():
                    for action in (lambda: page.screenshot(path=str(output / 'last-browser.png')),
                                   lambda: page.evaluate('async () => await window.sphereLiveObserver?.stop()')):
                        try:
                            action()
                        except Exception as error:
                            cleanup_errors.append(f'Browser cleanup: {type(error).__name__}: {error}')
                browser.close()
    except Exception as error:
        phase = 'failed'
        failure = f'{type(error).__name__}: {error}'
        if rows and 'pose' not in rows[-1]:
            rows[-1]['failure'] = failure
    finally:
        if opened:
            try:
                request('stop', dict(id=sid))
            except Exception as error:
                cleanup_errors.append(f'Motor stop: {type(error).__name__}: {error}')
        try:
            closed = close_worker(worker)
        except Exception as error:
            closed = False
            cleanup_errors.append(f'Motor shutdown: {type(error).__name__}: {error}')
        if worker_log is not None:
            worker_log.close()
        if snapshot_receipt is not None and closed:
            try:
                discard_snapshot(target, output / 'fixture-receipt.json')
            except Exception as error:
                cleanup_errors.append(f'Fixture cleanup: {type(error).__name__}: {error}')
        elif snapshot_receipt is not None:
            cleanup_errors.append('Motor worker did not exit cleanly; fixture retained')
        save_progress()
        final_report = report()
        write_json(output / 'result.json', final_report)
        print(json.dumps({key: value for key, value in final_report.items()
                          if key not in ('observations', 'inputs')}, indent=2), flush=True)
    if failure:
        raise RuntimeError(failure)
    return final_report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--job', type=Path)
    parser.add_argument('--scenario', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--motor-python', type=Path, default=REPO / '.local-pilot/motor-amd-venv/Scripts/python.exe')
    parser.add_argument('--seconds', type=float, default=40)
    parser.add_argument('--seed', type=int, help='shift the start within 2 map units and 6 degrees of yaw')
    parser.add_argument('--serve-only', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--server-root', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--server-info', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    motor_python = args.motor_python.resolve()
    if not motor_python.is_file():
        parser.error('--motor-python must name an installed interpreter')
    if args.serve_only:
        if args.server_root is None or args.server_info is None:
            parser.error('Motor service requires its isolated root and information file')
        serve(args.server_root.resolve(), args.server_info.resolve(), motor_python)
        return
    if args.output is None or args.job is None or args.scenario is None:
        parser.error('--job, --scenario and --output are required')
    output = args.output.resolve()
    if (not output.is_relative_to(REPO / '.local-pilot') or output.exists()
            or not math.isfinite(args.seconds) or not 5 <= args.seconds <= MAX_LAB_SECONDS):
        parser.error(f'Use a new local pilot output directory and 5–{MAX_LAB_SECONDS} seconds')
    scenario = json.loads(args.scenario.read_bytes())
    validate_scenario(scenario)
    if scenario.get('view', 'flight') != 'flight':
        parser.error('This follower uses flight controls. Faggio captures can be evaluated by HTTP replay.')
    if args.seed is not None:
        scenario = shifted_scenario(scenario, args.seed)
    follow(args.job.resolve(), scenario, output, args.seconds, motor_python)


if __name__ == '__main__':
    main()

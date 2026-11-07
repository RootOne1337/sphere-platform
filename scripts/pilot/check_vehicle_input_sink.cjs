// Local integration driver. The only transport besides loopback HTTP is an
// in-memory endpoint which acknowledges the real TeachingContacts protocol.
const assert = require('node:assert/strict');
const {createHash, randomBytes, randomUUID} = require('node:crypto');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {setTimeout: sleep} = require('node:timers/promises');
const ts = require('../../frontend/node_modules/typescript');

const stream = path.resolve(__dirname, '../../frontend/src/features/stream');
require.extensions['.ts'] = (module, filename) => {
  assert(filename.startsWith(stream + path.sep));
  const {outputText} = ts.transpileModule(readFileSync(filename, 'utf8'), {
    fileName: filename,
    compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022},
  });
  module._compile(outputText, filename);
};
const {freshNavigationFrame, navigationReply} = require(path.join(stream, 'routeNavigation.ts'));
const {TeachingContacts} = require(path.join(stream, 'teachingContacts.ts'));
const {blackRussiaScooterProfile} = require(path.join(stream, 'teachingProfileStorage.ts'));
const {VehicleContacts, readVehicleHudSpeed, readVehiclePlan, vehicleDecisionDeadline,
  vehicleSteeringTarget} = require(path.join(stream, 'vehiclePilot.ts'));

const token = () => randomBytes(16).toString('hex');
const sha = bytes => createHash('sha256').update(bytes).digest('hex');
const now = () => performance.now();

function inputSink(binding, isFresh, {acknowledgeLater = queueMicrotask, idleFresh = () => true} = {}) {
  const profile = blackRussiaScooterProfile(binding);
  const {center} = vehicleSteeringTarget(profile, binding, 0);
  const session = token();
  const envelope = {session_id: session, owner: token(), capture_epoch: binding.captureEpoch,
    contact_protocol: 1, max_pointers: 3};
  const held = new Map();
  const receipts = [];
  let listener, latestSequence = 0, opened = false, deadline = 0, timer;
  const endpoint = {
    session, sharedInput: true, readyState: 1, bufferedAmount: 0,
    capture: () => binding,
    listen(callback) { listener = callback; return () => { listener = null; }; },
    send(raw) {
      const event = JSON.parse(raw);
      acknowledgeLater(() => {
        const acknowledge = (fields) => listener?.({type: 'shared_input_status', ...envelope,
          device_uptime_ms: Math.floor(now()), ...fields});
        const identity = {sequence: 0, gesture: 0, action: 4, pointer_id: -1};
        if (event.type === 'touch_open') {
          assert(!opened);
          opened = true;
          listener({type: 'touch_session', ...envelope,
            frame_width: binding.width, frame_height: binding.height});
          acknowledge({...identity, outcome: 'ready'});
          return;
        }
        if (event.type === 'touch_close') {
          held.clear();
          acknowledge({...identity, action: 3, outcome: 'closed'});
          return;
        }
        assert(opened && event.sequence > latestSequence);
        latestSequence = event.sequence;
        const {sequence, gesture, action, pointer_id: id, x, y} = event;
        if (action !== 4) {
          assert.equal(event.type, 'touch_contact_event');
          assert([0, 1].includes(id));
          if (action === 0) assert(!held.has(id));
          else assert(held.has(id));
          if (action === 1) held.delete(id);
          else held.set(id, {x, y});
        }
        acknowledge({sequence, gesture, action, pointer_id: id ?? -1, outcome: action === 4 ? 'alive' : 'applied'});
      });
    },
  };
  const controls = new TeachingContacts(endpoint, binding, isFresh, event => receipts.push(event),
    () => {}, undefined, idleFresh, center, true, 'vehicle');
  const contacts = new VehicleContacts(controls, profile, binding);
  function neutral() {
    clearTimeout(timer);
    deadline = 0;
    contacts.neutral(now());
    controls.neutralize();
  }
  return {
    controls, held, receipts, neutral,
    moving() {
      const steer = held.get(1);
      return isFresh() && now() < deadline && (held.has(0) || !!steer && steer.x !== center.x);
    },
    centered() {
      const steer = held.get(1);
      return !held.has(0) && (!steer || steer.x === center.x && steer.y === center.y);
    },
    apply(plan, permitUntil) {
      assert(controls.isReady && isFresh() && permitUntil > now());
      clearTimeout(timer);
      deadline = permitUntil;
      timer = setTimeout(neutral, Math.ceil(permitUntil - now()));
      contacts.apply(plan, now(), permitUntil);
    },
    async close() { neutral(); return controls.close(); },
  };
}

async function run(input) {
  const {job, key, port, origin, source, width, height, frames, experimental} = input;
  assert.match(job, /^[a-f0-9]{32}$/);
  assert.match(key, /^[a-f0-9]{64}$/);
  assert(Number.isSafeInteger(port) && port > 0 && port < 65536);
  const sid = token(), epoch = randomUUID();
  const cap = experimental ? 5 : 35;
  const speedMode = experimental ? 'visual_tempo_live_hud' : 'recorded_hud';
  const prefix = `http://127.0.0.1:${port}/jobs/${job}/navigation/`;
  const baseHeaders = {'Origin': origin, 'X-Sphere-Reconstruction': '1', 'X-Job-Key': key};
  async function request(action, body, headers = {'Content-Type': 'application/json'}) {
    const response = await fetch(prefix + action, {method: 'POST', headers: {...baseHeaders, ...headers},
      body, redirect: 'error', signal: AbortSignal.timeout(10000)});
    return {status: response.status, value: await response.json()};
  }
  const json = (action, body) => request(action, JSON.stringify(body));
  const startBody = {id: sid, captureEpoch: epoch, width, height, sceneConfirmed: true, expectedSource: source,
    vehicleCameraAssumptionConfirmed: true, cameraFollowsBodyConfirmed: true, hudProfile: 'black_russia_scooter_v1',
    maxSpeedKmh: cap, cameraTracking: true, cameraControl: 'continuous_drag_v1', clientVersion: 'vehicle_live_v1',
    startMode: 'recognized_route', speedMode, maxSeconds: 60};
  const wrong = {...source, geometry_sha256: source.geometry_sha256 === '0'.repeat(64) ? '1'.repeat(64) : '0'.repeat(64)};
  const rejected = await json('vehicle-start', {...startBody, expectedSource: wrong});
  assert.equal(rejected.value.error, 'route_start_source_changed');
  assert(rejected.status >= 400 && !rejected.value.vehicle);
  const started = await json('vehicle-start', startBody);
  assert.equal(started.status, 200);
  const opened = started.value;
  assert.equal(opened.id, sid);
  assert.equal(opened.job, job);
  assert.equal(opened.phase, 'observing');
  assert.equal(opened.mode, 'vehicle_camera_trace_v1');
  assert.equal(opened.physicalActions, 0);
  assert.equal(opened.motionProtocol, 'applied_vehicle_v1');
  assert.equal(opened.observationProtocol, 'jpeg_binary_v1');
  assert.equal(opened.speedMode, speedMode);
  assert.equal(opened.maxSpeedKmh, cap);
  assert.equal(opened.maxSeconds, startBody.maxSeconds);
  for (const name of ['startMode', 'cameraTracking', 'cameraControl', 'cameraFollowsBodyConfirmed',
    'hudProfile', 'clientVersion']) assert.equal(opened[name], startBody[name]);

  let sequence = 0, offset = 0, lastCapture = now(), lastSent = -Infinity;
  let previousFrame, sink;
  const observations = [];
  const checks = {wrongGeometryStart: {status: rejected.status, reason: rejected.value.error}};
  try {
    sink = inputSink({captureEpoch: epoch, width, height}, () => freshNavigationFrame(lastCapture, now()));
    await sleep(0);
    assert(sink.controls.isReady);
    assert.equal(sink.held.size, 0);
    async function observe(label, {repeat = false, delay = 0, scheduledAt, delayFollowing = false} = {}) {
      const wait = 100 - (now() - lastSent);
      if (wait > 0) await sleep(wait);
      const frame = repeat ? previousFrame : frames[offset++];
      assert(frame, `source window exhausted at ${label}`);
      while (scheduledAt > now()) await sleep(Math.ceil(scheduledAt - now()));
      const presentedAt = now();
      if (scheduledAt !== undefined && presentedAt - scheduledAt > 34) return null;
      const bytes = readFileSync(frame.path);
      const captureAt = lastCapture = scheduledAt ?? presentedAt;
      assert(freshNavigationFrame(captureAt, now()));
      const applied = sink.moving();
      const frameSequence = ++sequence;
      lastSent = now();
      const {status, value} = await request('observe-jpeg', bytes, {'Content-Type': 'image/jpeg',
        'X-Route-Session': sid, 'X-Capture-Epoch': epoch, 'X-Frame-Sequence': String(frameSequence),
        'X-Walk-Motion': applied ? '1' : '0'});
      assert.equal(status, 200, value.error);
      const deliveredAfter = delayFollowing && value.vehicle?.phase === 'following' ? 275 : delay;
      if (deliveredAfter > 0) await sleep(Math.max(0, captureAt + deliveredAfter - now()));
      const answeredAt = now();
      const reply = navigationReply(value, sid, epoch, frameSequence, sha(bytes));
      const plan = readVehiclePlan(value.vehicle);
      assert(reply && plan && reply.geometrySha256 === source.geometry_sha256);
      assert.equal(plan.maxSpeedKmh, cap);
      assert.equal(plan.maxSeconds, opened.maxSeconds);
      assert.equal(value.vehicle.motionActive, applied);
      if (experimental) assert.match(value.verificationPolicy, /:offline_measured_provider_v1$/);
      const speed = value.speedObservation;
      assert.equal(speed.sequence, frameSequence);
      assert.equal(speed.jpeg_sha256, reply.jpegSha256);
      assert.equal(speed.epoch, reply.pose.capture_epoch);
      assert.equal(speed.received_at, reply.pose.received_at);
      assert.equal(speed.source_rgb_sha256, reply.pose.source_rgb_sha256);
      const frontendHudSpeed = readVehicleHudSpeed(speed, reply);
      assert.equal(frontendHudSpeed, speed.status === 'accepted' ? speed.speed_kmh : null,
        `HUD diagnostic did not match HTTP observation ${frameSequence}`);
      if (plan.phase === 'following') {
        assert.equal(reply.pose.state, 'localized');
        assert.equal(speed.status, 'accepted');
        assert(plan.speedAccepted && plan.observedSpeedKmh === speed.speed_kmh);
      }
      const permit = vehicleDecisionDeadline(captureAt, answeredAt);
      if (permit !== null && plan.phase === 'following') sink.apply(plan, permit);
      else sink.neutral();
      await sleep(0);
      previousFrame = frame;
      const sample = {label, sequence: frameSequence, sourceIndex: frame.index, mediaSeconds: frame.seconds,
        jpegSha256: reply.jpegSha256, rgbSha256: reply.pose.source_rgb_sha256,
        ageMs: answeredAt - captureAt, phase: plan.phase, reason: plan.reason, pedal: plan.pedal,
        progressFraction: plan.progressFraction, maxSpeedKmh: plan.maxSpeedKmh, targetSpeedKmh: plan.targetSpeedKmh,
        presentationLagMs: presentedAt - captureAt,
        pose: reply.pose.state, speed: speed.status, permit: permit !== null,
        frontendHudDiagnosticAccepted: frontendHudSpeed !== null,
        feedbackApplied: applied, motionSeconds: value.vehicle.motionSeconds,
        acknowledgedMoving: sink.moving(), centered: sink.centered(),
        distinctVotes: value.vehicle.confirmationValidCount};
      observations.push(sample);
      if (!experimental) assert(!['stopped', 'arrived'].includes(sample.phase), sample.reason);
      return sample;
    }
    async function untilMoving(label, predicate = () => true) {
      for (let i = 0; i < 15; i++) {
        const sample = await observe(label);
        if (sample.acknowledgedMoving && predicate(sample)) return sample;
      }
      assert.fail(`no acknowledged moving plan at ${label}`);
    }
    async function experimentalReplay() {
      const startAt = now(), firstMedia = frames[0].seconds;
      let firstMoving = null, stale = null, skippedLate = 0;
      for (const frame of frames) {
        const scheduledAt = startAt + (frame.seconds - firstMedia) * 1000;
        const sample = await observe('measured_holdout', {scheduledAt, delayFollowing: !!firstMoving && !stale});
        if (!sample) {
          skippedLate++;
          continue;
        }
        if (!firstMoving && sample.acknowledgedMoving) {
          assert(sample.phase === 'following' && sample.pose === 'localized' && sample.frontendHudDiagnosticAccepted);
          firstMoving = sample;
        } else if (firstMoving && !stale && sample.phase === 'following') {
          assert(sample.ageMs >= 250 && !sample.permit && sample.centered && !sample.acknowledgedMoving);
          stale = sample;
        }
        if (['stopped', 'arrived'].includes(sample.phase)) break;
      }
      assert(firstMoving, 'no acknowledged moving plan from measured holdout');
      assert(stale, 'no delayed authorized HTTP reply from measured holdout');
      checks.start = firstMoving.sequence;
      checks.staleReply = stale.sequence;
      checks.skippedLate = skippedLate;
      assert(observations.some(row => row.feedbackApplied), 'no acknowledgment fed back through HTTP');
    }
    async function stockFaults() {
      const initial = await untilMoving('start', sample => sample.pedal === 'throttle' && sample.feedbackApplied);
      checks.start = initial.sequence;
      assert(initial.motionSeconds > 0);
      const stale = await observe('delayed_delivery', {delay: 275});
      assert.equal(stale.phase, 'following', 'delay must affect an otherwise authorized plan');
      assert(stale.ageMs >= 250 && !stale.permit && !stale.acknowledgedMoving && stale.centered);
      checks.staleReply = stale.sequence;

      const afterStale = await untilMoving('after_delay');
      const frozen = await observe('repeated_jpeg', {repeat: true});
      assert.equal(frozen.jpegSha256, afterStale.jpegSha256);
      assert.equal(frozen.rgbSha256, afterStale.rgbSha256);
      assert(frozen.permit && frozen.phase === 'waiting' && !frozen.acknowledgedMoving && frozen.centered);
      checks.repeatedJpeg = frozen.sequence;
      const beforeGap = await untilMoving('after_repeat');
      const beganGap = now();
      await sleep(600);
      const holeMs = now() - beganGap;
      assert(sink.controls.isVideoPaused && sink.centered() && !sink.moving());
      const gap = await observe('after_source_hole');
      assert(gap.phase === 'waiting' && !gap.feedbackApplied && !gap.acknowledgedMoving && gap.centered);
      const recovered = await untilMoving('reacquire');
      assert(recovered.distinctVotes >= 3);
      checks.sourceHole = {holeMs, lastMoving: beforeGap.sequence, firstAfterHole: gap.sequence,
        resumed: recovered.sequence, distinctVotes: recovered.distinctVotes};
    }
    if (experimental) await experimentalReplay();
    else await stockFaults();
  } finally {
    try {
      if (sink) assert(await sink.close());
    } finally {
      const stopped = await json('stop', {id: sid});
      assert.equal(stopped.status, 200);
      assert.equal(stopped.value.phase, 'closed');
      assert.equal(stopped.value.physicalActions, 0);
    }
  }
  assert.equal(sink.held.size, 0);
  const acked = sink.receipts.filter(event => event.stage === 'receipt' && event.pointer_id === 0);
  assert(acked.some(event => event.action === 0) && acked.some(event => event.action === 1));
  assert(sink.receipts.some(event => event.stage === 'closed' && event.outcome === 'closed'));
  return {checks, observations, acknowledgedPedalDown: acked.filter(event => event.action === 0).length,
    acknowledgedPedalUp: acked.filter(event => event.action === 1).length, contactCloseConfirmed: true,
    speedMode, maxSpeedKmh: cap};
}

module.exports = {inputSink};
if (require.main === module) {
  run(JSON.parse(readFileSync(0, 'utf8'))).then(report => console.log(JSON.stringify(report)), error => {
    console.error(error.message);
    process.exitCode = 1;
  });
}

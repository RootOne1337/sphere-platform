// Deterministic software contact endpoint for the oracle bicycle-plant tests.
// JSONL stdin/stdout only. No browser, network, Android or image localization.
const assert = require('node:assert/strict');
const {createInterface} = require('node:readline');
const {inputSink} = require('./check_vehicle_input_sink.cjs');
const {PilotCommandLoop} = require('../../frontend/src/features/stream/pilotCommandLoop.ts');
const {freshNavigationFrame} = require('../../frontend/src/features/stream/routeNavigation.ts');
const {fromPercent} = require('../../frontend/src/features/stream/teachingKeymap.ts');
const {blackRussiaScooterProfile} = require('../../frontend/src/features/stream/teachingProfileStorage.ts');
const {vehicleDecisionDeadline, vehicleSteeringTarget} = require('../../frontend/src/features/stream/vehiclePilot.ts');

class FixtureClock {
  now = 1000;
  nextId = 0;
  jobs = new Map();

  add(callback, delay, repeat = 0) {
    const id = ++this.nextId;
    this.jobs.set(id, {id, callback, at: this.now + Math.max(1, delay), repeat});
    return id;
  }

  advance(end) {
    let count = 0;
    while (true) {
      const next = [...this.jobs.values()].sort((a, b) => a.at - b.at || a.id - b.id)[0];
      if (!next || next.at > end) break;
      assert(++count <= 100, 'fixture_timer_quota');
      this.now = next.at;
      if (next.repeat) next.at += next.repeat;
      else this.jobs.delete(next.id);
      next.callback();
    }
    this.now = end;
  }
}

async function run() {
  const clock = new FixtureClock();
  globalThis.performance = {now: () => clock.now, timeOrigin: 0};
  globalThis.setTimeout = (callback, delay) => clock.add(callback, delay);
  globalThis.setInterval = (callback, delay) => clock.add(callback, delay, delay);
  globalThis.clearTimeout = globalThis.clearInterval = id => clock.jobs.delete(id);
  const begin = clock.now;
  let lastFrame = begin;
  const binding = {captureEpoch: 'e'.repeat(32), width: 960, height: 540};
  const fresh = () => freshNavigationFrame(lastFrame, clock.now);
  const sink = inputSink(binding, fresh, {acknowledgeLater: callback => clock.add(callback, 12),
    idleFresh: () => clock.now - lastFrame < 3000});
  const drive = new PilotCommandLoop({maxHoldMs: 350, ready: () => sink.controls.isReady, fresh,
    neutral: sink.neutral, apply: (plan, _, until) => sink.apply(plan, until), failure: error => { throw error; }});
  const profile = blackRussiaScooterProfile(binding);
  const throttle = fromPercent(profile.vehicle.forward, binding);
  const brake = fromPercent(profile.vehicle.reverse, binding);
  const {center} = vehicleSteeringTarget(profile, binding, 0);
  const radius = profile.radius / 100 * Math.min(binding.width, binding.height);
  const samePoint = (a, b) => a?.x === b.x && a?.y === b.y;
  function applied() {
    const pedalPoint = sink.held.get(0), steerPoint = sink.held.get(1);
    let pedal = 'coast';
    if (pedalPoint) {
      assert(samePoint(pedalPoint, throttle) || samePoint(pedalPoint, brake));
      pedal = samePoint(pedalPoint, throttle) ? 'throttle' : 'brake';
    }
    if (steerPoint) assert.equal(steerPoint.y, center.y);
    return {pedal, steering: steerPoint ? (steerPoint.x - center.x) / radius : 0,
      throttleFeedback: pedal === 'throttle' && sink.moving(), sourceFresh: fresh()};
  }

  clock.advance(begin + 25);
  assert(sink.controls.isReady);
  let ticks = 0;
  for await (const line of createInterface({input: process.stdin, crlfDelay: Infinity})) {
    assert(line.length <= 512 && ++ticks <= 2401, 'fixture_input_quota');
    const row = JSON.parse(line);
    if (row.close === true) {
      drive.close();
      const closed = sink.close();
      clock.advance(clock.now + 100);
      assert(await closed && sink.held.size === 0);
      const applied = sink.receipts.filter(event => event.stage === 'receipt' && event.outcome === 'applied');
      console.log(JSON.stringify({closed: true, appliedContacts: applied.length,
        pedalDowns: applied.filter(event => event.pointer_id === 0 && event.action === 0).length,
        brakeDowns: applied.filter(event => event.pointer_id === 0 && event.action === 0 && samePoint(event, brake)).length,
        steeringMoves: applied.filter(event => event.pointer_id === 1 && event.action === 2).length}));
      return;
    }
    assert(Number.isSafeInteger(row.atMs) && row.atMs === (ticks - 1) * 50 && typeof row.frame === 'boolean');
    clock.advance(begin + 25 + row.atMs);
    if (row.frame) lastFrame = clock.now;
    let staleReplyRejected = false;
    if (row.plan === null) drive.pause();
    else if (row.plan) {
      assert(Number.isSafeInteger(row.capturedMs) && row.capturedMs >= 0 && row.capturedMs <= row.atMs);
      const permit = vehicleDecisionDeadline(begin + 25 + row.capturedMs, clock.now);
      if (permit === null) { staleReplyRejected = true; drive.pause(); }
      else drive.update(row.plan, permit);
    }
    console.log(JSON.stringify({...applied(), staleReplyRejected}));
  }
  throw Error('fixture_close_required');
}

run().catch(error => { console.error(error.stack); process.exitCode = 1; });

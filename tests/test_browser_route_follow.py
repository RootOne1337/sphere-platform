"""Browser follower control leases and evidence, without starting a browser."""

import base64
import hashlib
import io
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from scripts.pilot.browser_route_lab import capture_world, follow_world as follow


@pytest.mark.parametrize('stick, expected', [
    ([0., -.35], {'KeyW'}), ([.35, 0.], {'KeyD'}),
    ([-.35, 0.], {'KeyA'}), ([0., .35], {'KeyS'}),
    ([.2, -.2], {'KeyW', 'KeyD'}), ([-.2, -.2], {'KeyW', 'KeyA'}),
    ([.2, .2], {'KeyS', 'KeyD'}), ([-.2, .2], {'KeyS', 'KeyA'}),
    ([.03, .03], set()), ([.02, -.3], {'KeyW'}),
])
def test_motion_uses_cardinal_and_diagonal_keys(stick, expected):
    assert follow.motion_keys(stick) == expected


@pytest.mark.parametrize('stick', [[0.], [0., float('nan')], [True, 0.], None])
def test_invalid_stick_grants_no_keys(stick):
    with pytest.raises(ValueError, match='Invalid planned stick'):
        follow.motion_keys(stick)


def fake_page(events, *, closed=False, failing_down=None):
    def down(key):
        events.append(('down', key))
        if key == failing_down:
            raise RuntimeError('Browser failed after key delivery')

    return SimpleNamespace(
        is_closed=lambda: closed,
        keyboard=SimpleNamespace(down=down, up=lambda key: events.append(('up', key))),
    )


def test_forward_stays_held_when_steering_changes():
    events = []
    controls = follow.FlightInputs(fake_page(events), [], lambda: 1.)
    for keys in ({'KeyW'}, {'KeyW'}, {'KeyW', 'KeyD'}, {'KeyW', 'KeyD'}, {'KeyW'}):
        controls.set_keys(keys)
    controls.release()
    assert events == [('down', 'KeyW'), ('down', 'KeyD'), ('up', 'KeyD'), ('up', 'KeyW')]
    assert controls.held == set()


def test_failed_key_delivery_releases_the_attempted_and_held_keys():
    events = []
    controls = follow.FlightInputs(fake_page(events, failing_down='KeyD'), [], lambda: 1.)
    try:
        controls.set_keys({'KeyW'})
        controls.set_keys({'KeyW', 'KeyD'})
    except RuntimeError:
        failures = controls.release()
    assert failures == []
    assert events == [('down', 'KeyW'), ('down', 'KeyD'), ('up', 'KeyD'), ('up', 'KeyW')]
    assert controls.held == set()


def test_release_skips_keyboard_calls_after_page_closed():
    events, records = [], []
    controls = follow.FlightInputs(fake_page(events), records, lambda: 1.)
    controls.set_keys({'KeyW'})
    controls.page = fake_page(events, closed=True)
    assert controls.release() == []
    assert events == [('down', 'KeyW')]
    assert records[-1] == dict(seconds=1., action='page_closed', keys=['KeyW'])
    assert controls.held == set()


def test_lab_pointer_lock_only_changes_dom_state():
    node = shutil.which('node')
    if node is None:
        pytest.skip('Node is needed to execute the pointer lock shim')
    script = r"""
const assert = require('node:assert/strict');
let nativeCalls = 0;
global.Element = class { requestPointerLock() { nativeCalls++; } };
global.HTMLCanvasElement = class extends Element {};
global.Document = class extends EventTarget {
  exitPointerLock() { nativeCalls++; }
  get pointerLockElement() { nativeCalls++; return null; }
};
global.MouseEvent = class extends Event {
  constructor(name, init) { super(name, init); this.movementX = init.movementX; }
};
global.document = new Document();
""" + capture_world.VIRTUAL_POINTER_LOCK + '\nconst movePointer = ' + capture_world.MOVE_POINTER + r""";
(async () => {
  const canvas = Object.assign(new HTMLCanvasElement(), {ownerDocument: document, isConnected: true});
  const changes = [], moves = [], errors = [];
  document.addEventListener('pointerlockchange', () => changes.push(document.pointerLockElement));
  document.addEventListener('pointerlockerror', event => errors.push(event.type));
  document.addEventListener('mousemove', event => moves.push(event.movementX));
  assert.equal(sphereLabPointerMode, 'virtual');
  assert.equal(document.pointerLockElement, null);
  await canvas.requestPointerLock();
  await canvas.requestPointerLock();
  assert.equal(document.pointerLockElement, canvas);
  movePointer(-7);
  document.exitPointerLock();
  await assert.rejects(new Element().requestPointerLock(), {name: 'NotSupportedError'});
  canvas.isConnected = false;
  await assert.rejects(canvas.requestPointerLock(), {name: 'NotSupportedError'});
  assert.deepEqual(changes, [canvas, null]);
  assert.deepEqual(moves, [-7]);
  assert.equal(errors.length, 2);
  assert.equal(document.pointerLockElement, null);
  assert.equal(nativeCalls, 0);
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    subprocess.run([node, '-'], input=script, text=True, check=True, timeout=10)


def test_lab_pointer_lock_failure_prevents_vehicle_entry():
    page = SimpleNamespace(evaluate=lambda _: False)
    with pytest.raises(RuntimeError, match='without virtual pointer lock'):
        capture_world.enter_faggio(page, None, None)


def test_exact_render_observer_pins_pixels_pose_and_freshness_to_one_render():
    node = shutil.which('node')
    if node is None:
        pytest.skip('Node is needed to execute the render observer')
    script = r"""
const assert = require('node:assert/strict');
let now=0, closed=0;
const source={width:64,height:32,color:'initial'};
global.window=global;
global.document={querySelector:()=>source};
global.performance={now:()=>now};
global.VideoFrame=class {
  constructor(canvas,{timestamp}) {
    this.pixel=canvas.color; this.timestamp=timestamp;
    this.visibleRect={x:0,y:0,width:canvas.width,height:canvas.height};
  }
  close() { closed++; }
};
global.OffscreenCanvas=class {
  getContext() { return {drawImage: frame=>{this.pixel=frame.pixel;}}; }
  async convertToBlob() { return this.pixel; }
};
global.FileReader=class {
  readAsDataURL(value) { this.result='data:,'+value; this.onload(); }
};
""" + '\n(' + follow.OBSERVER + r""")({cameraDiagnostic:true,width:64,height:32});
(async () => {
  const observer=sphereLiveObserver;
  const pending=observer.jpeg(0);
  now=10; source.color='red';
  sphereLabCaptureRender(source,{renderAtMs:now,position:[1,2,3]});
  now=23; source.color='green';
  sphereLabCaptureRender(source,{renderAtMs:now,position:[2,2,3]});
  const frame=await pending;
  assert.equal(frame.jpeg,'red');
  assert.equal(frame.frameTimestampUs,10000);
  assert.equal(frame.observedAtMs,10);
  assert.equal(frame.renderCameraForFrame.renderSequence,frame.sequence);
  assert.deepEqual(frame.renderCameraForFrame.position,[1,2,3]);
  assert.equal(observer.status().ageMs,13);
  assert.equal(closed,1);
  const waiting=observer.jpeg(frame.sequence);
  await observer.stop();
  assert.equal(await waiting,null);
  assert.equal(observer.status().ageMs,null);
  assert.equal(global.sphereLabCaptureRender,undefined);
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    subprocess.run([node, '-'], input=script, text=True, check=True, timeout=10)


def test_browser_lease_keeps_normal_holds_and_expires_during_host_http_wait():
    node = shutil.which('node')
    if node is None:
        pytest.skip('Node is needed to execute the actual browser lease timer')
    script = r"""
const assert = require('node:assert/strict');
let now=0, lastFrame=0, nextTimer=0;
const timers=new Map(), delivered=[];
global.performance={now:()=>now};
global.KeyboardEvent=class { constructor(type, values) { this.type=type; Object.assign(this,values); } };
global.window={sphereLiveObserver:{status:()=>({ageMs:now-lastFrame})},
  dispatchEvent:event=>delivered.push({type:event.type,code:event.code,at:now})};
global.setTimeout=(fn, delay)=>{const id=++nextTimer;timers.set(id,{fn,at:now+delay});return id;};
global.clearTimeout=id=>timers.delete(id);
function advance(ms) {
  const end=now+ms;
  while (true) {
    const due=[...timers].filter(([,task])=>task.at<=end).sort((a,b)=>a[1].at-b[1].at)[0];
    if (!due) break;
    now=due[1].at;timers.delete(due[0]);due[1].fn();
  }
  now=end;
}
""" + '\n(' + follow.INPUT_LEASE + ')();\n' + r"""
const lease=window.sphereFlightLease;
assert.deepEqual(lease.apply(['KeyW']).held,['KeyW']);
for (let reply=0;reply<10;reply++) {
  advance(200);lastFrame=now;
  assert.deepEqual(lease.apply(['KeyW']).events,[]);
}
assert.deepEqual(delivered,[{type:'keydown',code:'KeyW',at:0}]);
// No host call while HTTP is blocked: the browser timer releases the real
// public key state at the 250ms deadline, before the host resumes at 4000ms.
advance(2000);
assert.deepEqual(delivered.at(-1),{type:'keyup',code:'KeyW',at:2250});
const expired=lease.poll();
assert.deepEqual(expired.held,[]);
assert.equal(expired.events.length,1);
assert.equal(expired.events[0].reason,'reply_timeout');
assert.equal(expired.events[0].atMs,2250);
// Reacquisition emits one fresh key-down. Diagonal steering only changes D.
lastFrame=now;
lease.apply(['KeyW']);lease.apply(['KeyW','KeyD']);lease.apply(['KeyW']);
assert.deepEqual(delivered.slice(-3).map(event=>[event.type,event.code]),
  [['keydown','KeyW'],['keydown','KeyD'],['keyup','KeyD']]);
// Fresh replies cannot prolong input after source frames stop arriving.
advance(150);lease.apply(['KeyW']);advance(100);
const stale=lease.apply([]);
assert.equal(stale.events[0].reason,'source_stale');
assert.equal(delivered.at(-1).at,4250);
lastFrame=now;
assert.throws(()=>lease.apply(['KeyE']),/Invalid leased flight keys/);
assert.deepEqual(lease.apply([]).held,[]);
// An ordinary header snapshot neither emits keys nor postpones expiry.
lease.apply(['KeyW']);advance(200);lastFrame=now;
const deliveredBeforePoll=delivered.length;
assert.deepEqual(lease.poll().held,['KeyW']);
assert.equal(delivered.length,deliveredBeforePoll);
advance(50);
assert.equal(lease.poll().events[0].reason,'reply_timeout');
assert.equal(delivered.at(-1).at,4500);
assert.equal(timers.size,0);
"""
    result = subprocess.run([node, '-e', script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_expired_browser_lease_synchronizes_local_keys_before_new_transitions():
    events, records = [], []
    now = [.1]
    replies = iter([
        dict(held=['KeyW'], nowMs=100., events=[dict(action='down', key='KeyW', atMs=100., reason='transition')]),
        dict(held=['KeyW'], nowMs=2000., events=[dict(action='down', key='KeyW', atMs=2000., reason='transition')]),
    ])
    requested, polls = [], []
    def poll():
        polls.append(True)
        return dict(held=[], nowMs=2000., events=[dict(action='up', key='KeyW', atMs=350., reason='reply_timeout')])
    lease = SimpleNamespace(installed=True, apply=lambda keys: requested.append(set(keys)) or next(replies), poll=poll)
    controls = follow.FlightInputs(fake_page(events), records, lambda: now[0], lease)
    controls.set_keys({'KeyW'})
    assert controls.held == {'KeyW'}
    now[0] = 2.
    controls.sync()
    assert controls.held == set()
    assert records[-1]['seconds'] == pytest.approx(.350)
    assert records[-1]['recordedAtSeconds'] == 2.
    controls.set_keys({'KeyW'})
    assert controls.held == {'KeyW'}
    assert requested == [{'KeyW'}, {'KeyW'}] and polls == [True]
    assert events == []  # No duplicate CDP keys or cross-thread Playwright.
    assert [row['action'] for row in records] == ['down', 'up', 'down']


def test_browser_lease_installs_once_and_applies_keys_atomically():
    calls = []
    page = SimpleNamespace(evaluate=lambda *args: calls.append(args) or dict(held=[], events=[], nowMs=0))
    lease = follow.BrowserInputLease(page)
    lease.apply({'KeyW'})
    lease.apply(set())
    lease.poll()
    assert len(calls) == 4
    assert calls[0] == (follow.INPUT_LEASE,)
    assert calls[1:] == [('keys => window.sphereFlightLease.apply(keys)', ['KeyW']),
                         ('keys => window.sphereFlightLease.apply(keys)', []),
                         ('() => window.sphereFlightLease.poll()',)]


def test_missing_new_frames_releases_forward_once_at_the_freshness_deadline():
    events, records = [], []
    now = [1.]
    controls = follow.FlightInputs(fake_page(events), records, lambda: now[0])
    watchdog = follow.FrameWatchdog(controls, clock=lambda: now[0])
    controls.set_keys({'KeyW'})
    watchdog.received(1., 10.)
    now[0] = 1.20
    assert watchdog.poll() == []
    assert events == [('down', 'KeyW')]
    now[0] = 1.25
    assert watchdog.poll() == []
    assert events == [('down', 'KeyW'), ('up', 'KeyW')]
    assert records[-1]['action'] == 'frame_pause'
    assert records[-1]['sourceAgeUpperBoundMs'] == pytest.approx(260)
    now[0] = 1.6
    watchdog.poll()
    assert sum(row['action'] == 'frame_pause' for row in records) == 1
    watchdog.received(1.6, 0.)
    controls.set_keys({'KeyW'})
    now[0] = 1.86
    watchdog.poll()
    assert events == [('down', 'KeyW'), ('up', 'KeyW'), ('down', 'KeyW'), ('up', 'KeyW')]
    assert sum(row['action'] == 'frame_pause' for row in records) == 2


def test_initial_sweep_waits_for_changed_pixels_and_stays_monotonic_and_bounded():
    sweep = follow.AcquisitionSweep()
    assert sweep.accept('first')
    assert sweep.adjustment(False, 20.) == 4
    assert not sweep.accept('first')
    assert sweep.deferred_duplicates == 1
    assert sweep.steps == 1
    for index in range(follow.INITIAL_ACQUISITION_STEPS - 1):
        assert sweep.accept(f'new-{index}')
        assert sweep.adjustment(False, 20.) == 4
    assert sweep.steps == follow.INITIAL_ACQUISITION_STEPS
    assert sweep.adjustment(False, 20.) == 0
    assert sweep.accept('localized-but-planner-still-waiting')
    assert sweep.adjustment(True, 20.) == 0
    assert sweep.acquired is True
    assert sweep.accept('localized-but-planner-still-waiting')
    assert sweep.adjustment(False, 20.) == 0


def test_initial_sweep_uses_only_fresh_waiting_observations():
    sweep = follow.AcquisitionSweep()
    assert sweep.adjustment(False, 250.) == 0
    assert sweep.adjustment(False, float('nan')) == 0
    assert sweep.steps == 0
    assert sweep.adjustment(False, 249.) == 4
    assert sweep.adjustment(True, 10.) == 0
    assert sweep.adjustment(False, 10.) == 0
    assert sweep.steps == 1


def test_acquisition_duplicate_wait_expires_without_hiding_the_core_timeout():
    now = [1.]
    sweep = follow.AcquisitionSweep(clock=lambda: now[0], maximum_steps=6)
    assert sweep.accept('before-camera')
    now[0] = 1.2  # A slow response must not consume the post-camera wait.
    assert sweep.adjustment(False, 200.) == 4
    now[0] = 1.44
    assert not sweep.accept('before-camera')
    now[0] = 1.45
    assert sweep.accept('before-camera')
    for index in range(5):
        assert sweep.accept(f'independent-{index}')
        assert sweep.adjustment(False, 10.) == 4
    now[0] = 1.71
    assert sweep.accept('independent-4')
    assert sweep.adjustment(False, 10.) == 0
    # Once the bounded camera movement is exhausted, duplicate observations
    # continue to reach the existing core recovery timeout.
    assert sweep.accept('independent-4')


def test_late_start_reply_does_not_force_next_identical_image_into_localizer():
    now = [1.]
    sweep = follow.AcquisitionSweep(clock=lambda: now[0], maximum_steps=2)
    assert sweep.accept('initial')
    now[0] = 1.26
    assert sweep.adjustment(False, 260.) == 0
    assert sweep.nudge_on_repeat('different', 25.) == 0
    assert sweep.nudge_on_repeat('initial', 25.) == 4
    assert not sweep.accept('initial')
    now[0] = 1.31
    assert sweep.nudge_on_repeat('initial', 25.) == 0
    assert sweep.accept('changed-by-camera')
    assert sweep.adjustment(False, 200.) == 4
    now[0] = 1.57
    assert sweep.accept('changed-by-camera')
    assert sweep.nudge_on_repeat('changed-by-camera', 25.) == 0


def test_recovery_sweep_needs_previous_actual_following_and_fresh_waiting_frames():
    recovery = follow.RecoverySweep()
    assert recovery.adjustment(False, 10., 'unknown', 'waiting') == 0
    assert recovery.adjustment(False, 10., 'confirming', 'waiting') == 0
    assert recovery.episodes == []
    recovery.adjustment(True, 10., 'localized', 'following')
    for age in (-1., 250., float('nan')):
        assert recovery.adjustment(False, age, 'unknown', 'waiting') == 0
    assert recovery.adjustment(False, 10., 'unknown', 'stopped') == 0
    assert recovery.adjustment(False, 10., 'localized', 'waiting') == 0
    assert recovery.episodes == []
    assert recovery.adjustment(False, 249., 'unknown', 'waiting') == 4
    assert recovery.report()['episodes'] == 1
    # A localized pose is not yet a grant to move: change real views until
    # the planner has independently confirmed its three fresh votes.
    assert recovery.adjustment(False, 10., 'confirming', 'waiting') == 4
    assert recovery.adjustment(False, 10., 'localized', 'waiting') == 4
    assert recovery.adjustment(True, 10., 'localized', 'following') == 0
    assert recovery.active is None
    assert recovery.report()['completed'] == 1


@pytest.mark.parametrize('last_yaw,step_pixels', [(0, 4), (80, 20), (-80, -20)])
def test_recovery_camera_has_three_episode_and_six_step_budgets(last_yaw, step_pixels):
    recovery = follow.RecoverySweep()
    recovery.adjustment(True, 10., 'localized', 'following', yaw_pixels=last_yaw)
    for episode in range(3):
        for step in range(6):
            assert recovery.adjustment(False, 10., 'unknown', 'waiting') == step_pixels
        for _ in range(10):
            assert recovery.adjustment(False, 10., 'unknown', 'waiting') == 0
        assert recovery.report()['episodes'] == episode + 1
        recovery.adjustment(True, 10., 'localized', 'following', yaw_pixels=last_yaw)
    assert recovery.adjustment(False, 10., 'unknown', 'waiting') == 0
    report = recovery.report()
    assert report['episodes'] == report['maximumEpisodes'] == 3
    assert report['steps'] == [6, 6, 6]
    assert report['pixelsUsed'] == 18 * abs(step_pixels)
    assert report['maximumTotalPixels'] == 396
    assert report['maximumPixelsPerEpisode'] == 132
    assert report['active'] is False and report['completed'] == 3


@pytest.mark.parametrize('reserve_used,remaining', [(0, 3), (2, 1), (3, 0)])
def test_after_search_limit_only_fresh_verified_pose_can_spend_remaining_budget(reserve_used, remaining):
    recovery = follow.RecoverySweep()
    recovery.adjustment(True, 10., 'localized', 'following', yaw_pixels=-80)
    for episode in range(3):
        for _ in range(6):
            assert recovery.adjustment(False, 10., 'unknown', 'waiting') == -20
        for _ in range(reserve_used if episode == 2 else 3):
            assert recovery.adjustment(False, 10., 'confirming', 'waiting') == -4
        recovery.adjustment(True, 10., 'localized', 'following', yaw_pixels=-80)

    assert recovery.adjustment(False, 10., 'unknown', 'waiting') == 0
    assert recovery.adjustment(False, 250., 'confirming', 'waiting') == 0
    assert recovery.adjustment(False, 10., 'confirming', 'stopped') == 0
    for _ in range(remaining):
        assert recovery.adjustment(False, 10., 'confirming', 'waiting') == -4
    assert recovery.adjustment(False, 10., 'confirming', 'waiting') == 0
    report = recovery.report()
    assert report['episodes'] == 3
    assert report['confirmationOnlySteps'] == remaining
    assert report['pixelsUsed'] == report['maximumTotalPixels'] == 396
    recovery.adjustment(True, 10., 'localized', 'following')
    assert recovery.report()['confirmationOnlyCompleted'] is bool(remaining)
    assert recovery.adjustment(False, 10., 'confirming', 'waiting') == 0


def test_confirmation_only_can_collect_the_third_localized_view_after_two_confirming_views():
    recovery = follow.RecoverySweep()
    for _ in range(3):
        recovery.adjustment(True, 10., 'localized', 'following', yaw_pixels=-80)
        assert recovery.adjustment(False, 10., 'unknown', 'waiting') == -20
    recovery.adjustment(True, 10., 'localized', 'following', yaw_pixels=-80)
    for state in ('confirming', 'confirming', 'localized', 'localized'):
        assert recovery.adjustment(False, 10., state, 'waiting') == -4
    assert recovery.adjustment(False, 10., 'localized', 'waiting') == 0
    recovery.adjustment(True, 10., 'localized', 'following')
    assert recovery.report()['confirmationOnlyCompleted'] is True


def test_recovery_reserves_small_new_views_after_verified_geometry_returns():
    recovery = follow.RecoverySweep()
    recovery.adjustment(True, 10., 'localized', 'following', yaw_pixels=-80)
    for _ in range(6):
        assert recovery.adjustment(False, 10., 'unknown', 'waiting') == -20
    assert recovery.adjustment(False, 10., 'unknown', 'waiting') == 0
    assert recovery.adjustment(False, 250., 'confirming', 'waiting') == 0
    assert recovery.adjustment(False, 10., 'confirming', 'waiting') == -4
    assert recovery.adjustment(False, 10., 'unknown', 'waiting') == -4
    assert recovery.adjustment(False, 10., 'localized', 'waiting') == -4
    assert recovery.adjustment(False, 10., 'localized', 'waiting') == 0
    assert recovery.report()['pixelsUsed'] == 132


def test_recovery_waits_for_changed_pixels_but_never_waits_forever():
    now = [1.]
    recovery = follow.RecoverySweep(clock=lambda: now[0])
    recovery.adjustment(True, 10., 'localized', 'following')
    assert recovery.accept('before-stop')
    assert recovery.adjustment(False, 10., 'unknown', 'waiting') == 4
    now[0] = 1.2
    assert not recovery.accept('before-stop')
    assert recovery.accept('after-camera')
    assert recovery.adjustment(False, 10., 'confirming', 'waiting') == 4
    assert not recovery.accept('after-camera')
    now[0] = 1.46
    assert recovery.accept('after-camera')
    assert recovery.report()['deferredDuplicateFrames'] == 2
    recovery.adjustment(True, 10., 'localized', 'following')
    assert recovery.accept('after-camera')


def test_recovery_releases_movement_before_looking_and_waits_for_following():
    events = []
    controls = follow.FlightInputs(fake_page(events), [], lambda: 1.)
    initial, recovery = follow.AcquisitionSweep(), follow.RecoverySweep()
    end = follow.AcquisitionSweep(maximum_steps=follow.END_CONFIRMATION_STEPS)
    following = dict(pose=dict(state='localized'), walk=dict(phase='following', stick=[0., -.35]))
    assert follow.control_adjustment(following, 10., controls, initial, recovery, end) == (0, 0, None)
    waiting = dict(pose=dict(state='unknown'), walk=dict(phase='waiting', stick=[0., -.35]))
    delta_x, delta_y, purpose = follow.control_adjustment(waiting, 10., controls, initial, recovery, end)
    events.append(('look', delta_x, delta_y))
    assert events == [('down', 'KeyW'), ('up', 'KeyW'), ('look', 4, 0)]
    assert purpose == 'recovery_acquisition' and controls.held == set()
    waiting['pose']['state'] = 'localized'
    assert follow.control_adjustment(waiting, 10., controls, initial, recovery, end) == (4, 0, 'recovery_acquisition')
    assert controls.held == set()
    assert follow.control_adjustment(waiting, 250., controls, initial, recovery, end) == (0, 0, None)
    assert controls.held == set()
    follow.control_adjustment(following, 10., controls, initial, recovery, end)
    assert events[-1] == ('down', 'KeyW')
    assert recovery.report()['completed'] == 1


def test_terminal_start_reply_does_not_move_camera():
    events = []
    controls = follow.FlightInputs(fake_page(events), [], lambda: 1.)
    initial, recovery = follow.AcquisitionSweep(), follow.RecoverySweep()
    end = follow.AcquisitionSweep(maximum_steps=follow.END_CONFIRMATION_STEPS)
    stopped = dict(pose=dict(state='unknown'), walk=dict(phase='stopped', stick=[0., 0.]))
    assert follow.control_adjustment(stopped, 20., controls, initial, recovery, end) == (0, 0, None)
    assert not events and initial.steps == 0


def test_end_confirmation_requests_distinct_views_without_reapplying_movement():
    events = []
    controls = follow.FlightInputs(fake_page(events), [], lambda: 1.)
    initial, recovery = follow.AcquisitionSweep(), follow.RecoverySweep()
    end = follow.AcquisitionSweep(maximum_steps=follow.END_CONFIRMATION_STEPS)
    initial.adjustment(True, 10.)
    controls.set_keys({'KeyW'})
    waiting = dict(pose=dict(state='localized'),
                   walk=dict(phase='waiting', reason='walk_confirming_end', stick=[0., 0.]))
    assert follow.control_adjustment(waiting, 250., controls, initial, recovery, end) == (0, 0, None)
    for _ in range(follow.END_CONFIRMATION_STEPS):
        assert follow.control_adjustment(waiting, 20., controls, initial, recovery, end) == (4, 0, 'end_confirmation')
    assert follow.control_adjustment(waiting, 20., controls, initial, recovery, end) == (0, 0, None)
    assert events == [('down', 'KeyW'), ('up', 'KeyW')]


@pytest.mark.parametrize('state, phase, age, expected', [
    ('localized', 'following', 249.9, True),
    ('localized', 'following', 250., False),
    ('localized', 'following', -1., False),
    ('localized', 'following', float('nan'), False),
    ('localized', 'stopped', 10., False),
    ('confirming', 'following', 10., False),
    ('unknown', 'following', 10., False),
])
def test_only_fresh_localized_following_frames_qualify(state, phase, age, expected):
    result = dict(pose=dict(state=state), walk=dict(phase=phase))
    assert follow.frame_qualified(result, age) == expected


def test_browser_source_age_counts_jpeg_conversion_once():
    observed = dict(ageAtReadMs=12., ageMs=50.)
    age = follow.source_age_upper_bound(observed, 1., 1.223)
    result = dict(pose=dict(state='localized'), walk=dict(phase='following'))
    assert age == pytest.approx(235.)
    assert follow.frame_qualified(result, age)
    assert not follow.frame_qualified(result, follow.source_age_upper_bound(observed, 1., 1.239))


def test_module_import_does_not_load_browser_or_native_vision():
    code = """
import builtins
original = builtins.__import__
def guarded(name, *args, **kwargs):
    if name.split('.')[0] in {'playwright', 'cv2', 'av', 'numpy', 'torch', 'pycolmap'}:
        raise AssertionError(name)
    return original(name, *args, **kwargs)
builtins.__import__ = guarded
import scripts.pilot.browser_route_lab.follow_world
"""
    result = subprocess.run([sys.executable, '-c', code], cwd=follow.REPO, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_every_submitted_jpeg_has_a_bound_first_frame(tmp_path):
    (tmp_path / 'frames').mkdir()
    raw = b'exact already-encoded JPEG'
    observed = dict(sequence=7, frameTimestampUs=123456, ageAtReadMs=3., ageMs=8.)
    row = follow.save_frame(tmp_path, raw, 1, observed, .2)
    assert (tmp_path / row['jpeg']).read_bytes() == raw
    assert row['jpegSha256'] == hashlib.sha256(raw).hexdigest()
    assert row['sequence'] == 1 and row['sourceFrame'] == 7
    with pytest.raises(FileExistsError):
        follow.save_frame(tmp_path, raw, 1, observed, .3)
    with pytest.raises(ValueError, match='frame budget'):
        follow.save_frame(tmp_path, b'', 2, observed, .4)


def test_empty_hash_evidence_never_reports_verified_unchanged(tmp_path):
    assert follow.hashes_unchanged(tmp_path, {}) is False
    assert follow.hashes_unchanged(tmp_path / 'missing', {}) is False
    asset = tmp_path / 'geometry.json'
    asset.write_bytes(b'original')
    expected = {'geometry.json': follow.file_sha(asset)}
    assert follow.hashes_unchanged(tmp_path, expected) is True
    asset.write_bytes(b'changed')
    assert follow.hashes_unchanged(tmp_path, expected) is False


def test_failure_before_hash_capture_reports_both_sources_unverified(tmp_path, monkeypatch):
    monkeypatch.setattr(follow, 'REPO', tmp_path)
    monkeypatch.setattr(follow, 'RUNTIME_FILES', ('missing-runtime.py',))
    output = tmp_path / 'failure-before-hashes'
    scenario = dict(at=[0, 0, 10], to=[0, -10, 10], stages=[])
    with pytest.raises(RuntimeError, match='FileNotFoundError'):
        follow.follow(tmp_path / 'missing-job', scenario, output, 5, Path(sys.executable))
    result = json.loads((output / 'result.json').read_bytes())
    assert result['phase'] == 'failed' and result['observations'] == []
    assert result['sourceHashes'] == result['runtimeSources'] == {}
    assert result['sourceUnchanged'] is result['runtimeUnchanged'] is False


def test_motor_startup_failure_persists_a_report_and_closes_before_cleanup(tmp_path, monkeypatch):
    job = tmp_path / 'ready-job'
    job.mkdir()
    (job / 'geometry.json').write_bytes(b'geometry fixture')
    events = []

    def snapshot(source, target, key):
        (target / 'input').mkdir(parents=True)
        (target / 'input/manifest.json').write_text('{}', encoding='utf-8')
        return dict(sourceHashes={'geometry.json': follow.file_sha(source / 'geometry.json')})

    def launch(*args, **kwargs):
        raise OSError('Motor interpreter unavailable')

    monkeypatch.setattr(follow, 'snapshot', snapshot)
    monkeypatch.setattr(follow, 'RUNTIME_FILES', ())
    monkeypatch.setattr(follow.subprocess, 'Popen', launch)
    monkeypatch.setattr(follow, 'close_worker', lambda worker: events.append('closed') or True)
    monkeypatch.setattr(follow, 'discard_snapshot', lambda *args: events.append('discarded'))
    scenario = dict(at=[0, 0, 10], to=[0, -10, 10], stages=[])
    output = tmp_path / 'failed-start'
    with pytest.raises(RuntimeError, match='Motor interpreter unavailable'):
        follow.follow(job, scenario, output, 5, Path(sys.executable))
    result = json.loads((output / 'result.json').read_bytes())
    assert result['phase'] == 'failed' and result['observations'] == []
    assert result['failure'].startswith('OSError:')
    assert json.loads((output / 'progress.json').read_bytes()) == result
    assert result['sourceUnchanged'] is True
    assert events == ['closed', 'discarded']


@pytest.mark.parametrize('first_moves', [False, True])
def test_failed_http_observation_keeps_exact_jpeg_and_expired_motion_header(tmp_path, monkeypatch, first_moves):
    job = tmp_path / 'ready-job'
    job.mkdir()
    (job / 'geometry.json').write_bytes(b'geometry fixture')
    events, requests, motion_headers = [], [], []
    raw = b'exact submitted JPEG fixture'
    observed = dict(jpeg=base64.b64encode(raw).decode(), sequence=3, frameTimestampUs=99123,
                    ageAtReadMs=1., ageMs=4.)
    page = fake_page(events)
    page.url = 'https://samp.directory/tools/world?at=0,0,10&to=0,-10,10'
    page.on = lambda *args: None
    page.add_init_script = lambda *_: None
    page.goto = lambda *args, **kwargs: None
    page.wait_for_function = lambda *args, **kwargs: None
    page.wait_for_timeout = lambda *args: None
    page.screenshot = lambda **kwargs: None
    page.get_by_role = lambda *args, **kwargs: SimpleNamespace(is_visible=lambda: False)
    page.keyboard.press = lambda *args: None
    page.mouse = SimpleNamespace(wheel=lambda *args: None)
    actual_keys = set()
    capture_count = [0]
    def evaluate(script, *args):
        if 'sphereLabPointerMode' in script:
            return True
        if 'sphereLiveObserver.jpeg' in script:
            capture_count[0] += 1
            return dict(observed, sequence=2+capture_count[0])
        if 'pointerLockElement' in script:
            return True
        if 'window.sphereFlightLease.apply(keys)' in script:
            desired = set(args[0])
            changes = [dict(action='up', key=key, reason='transition', atMs=0.) for key in actual_keys-desired]
            changes += [dict(action='down', key=key, reason='transition', atMs=0.) for key in desired-actual_keys]
            actual_keys.clear()
            actual_keys.update(desired)
            return dict(held=sorted(actual_keys), events=changes, nowMs=0.)
        if 'window.sphereFlightLease.poll()' in script:
            # The real browser timer has already released W, while the host
            # FlightInputs.held still contains it until this read-only drain.
            changes = [dict(action='up', key=key, reason='reply_timeout', atMs=0.) for key in actual_keys]
            actual_keys.clear()
            return dict(held=[], events=changes, nowMs=0.)
    page.evaluate = evaluate
    browser = SimpleNamespace(new_page=lambda **kwargs: page, close=lambda: events.append('browser_closed'))

    class PlaywrightContext:
        def __enter__(self):
            return SimpleNamespace(chromium=SimpleNamespace(launch=lambda **kwargs: browser))

        def __exit__(self, *args):
            return False

    package = ModuleType('playwright')
    package.__path__ = []
    api = ModuleType('playwright.sync_api')
    api.sync_playwright = PlaywrightContext
    monkeypatch.setitem(sys.modules, 'playwright', package)
    monkeypatch.setitem(sys.modules, 'playwright.sync_api', api)

    def snapshot(source, target, key):
        (target / 'input').mkdir(parents=True)
        (target / 'input/manifest.json').write_text('{}', encoding='utf-8')
        return dict(sourceHashes={'geometry.json': follow.file_sha(source / 'geometry.json')})

    def launch(arguments, **kwargs):
        info = Path(arguments[arguments.index('--server-info') + 1])
        info.write_text('{"port": 1}')
        return SimpleNamespace(
            returncode=0, stdin=SimpleNamespace(close=lambda: events.append('stdin_closed')),
            wait=lambda **kwargs: events.append('worker_closed'), poll=lambda: None,
        )

    def request(value, **kwargs):
        action = value.full_url.rsplit('/', 1)[-1]
        requests.append((action, value.data))
        if action == 'observe-jpeg':
            motion_headers.append(value.get_header('X-walk-motion'))
            if first_moves and len(motion_headers) == 1:
                response = dict(jpegSha256=hashlib.sha256(raw).hexdigest(), physicalActions=0,
                                pose=dict(state='localized'), method='fixture',
                                walk=dict(phase='following', reason='walk_camera_relative_pursuit', stick=[0., -.35]))
                return io.BytesIO(json.dumps(response).encode())
            raise RuntimeError('Observation HTTP failed')
        return io.BytesIO(b'{}')

    monkeypatch.setattr(follow, 'snapshot', snapshot)
    monkeypatch.setattr(follow, 'RUNTIME_FILES', ())
    monkeypatch.setattr(follow.subprocess, 'Popen', launch)
    monkeypatch.setattr(follow, 'urlopen', request)
    monkeypatch.setattr(follow, 'discard_snapshot', lambda *args: events.append('discarded'))
    output = tmp_path / 'failed-query'
    scenario = dict(at=[0, 0, 10], to=[0, -10, 10], stages=[], wheelSteps=0)
    with pytest.raises(RuntimeError, match='Observation HTTP failed'):
        follow.follow(job, scenario, output, 5, Path(sys.executable))
    result = json.loads((output / 'result.json').read_bytes())
    assert len(result['observations']) == (2 if first_moves else 1)
    row = result['observations'][-1]
    assert row['sequence'] == (2 if first_moves else 1) and row['sourceFrame'] == (4 if first_moves else 3)
    assert row['failure'].endswith('Observation HTTP failed')
    assert (output / row['jpeg']).read_bytes() == raw
    assert row['jpegSha256'] == hashlib.sha256(raw).hexdigest()
    assert requests[1] == ('observe-jpeg', raw)
    assert [action for action, _ in requests] == ['walk-start', *(['observe-jpeg'] * len(motion_headers)), 'stop']
    assert motion_headers == (['0', '0'] if first_moves else ['0'])
    if first_moves:
        assert result['observations'][0]['browserKeys'] == ['KeyW']
        assert [row['action'] for row in result['inputs']] == ['down', 'up']
        assert result['inputs'][-1]['reason'] == 'reply_timeout'
    assert not {'at', 'to', 'evaluationCamera'} & set(json.loads(requests[0][1]))
    assert events.index('browser_closed') < events.index('worker_closed') < events.index('discarded')
    assert json.loads((output / 'progress.json').read_bytes()) == result
    assert result['sourceAgeMeasurement'].startswith('conservative_upper_bound')

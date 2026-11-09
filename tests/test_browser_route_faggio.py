import shutil
import subprocess

import pytest

from scripts.pilot.browser_route_lab.follow_faggio import (
    ANALOG_STEERING, RecordedSpeed, StationaryPitchProbe, motion_keys,
)


def test_stationary_probe_is_bounded_and_leaves_moving_vehicle_alone():
    probe = StationaryPitchProbe()
    for moving, waiting, fresh in [(True, True, True), (False, False, True), (False, True, False)]:
        assert probe.next(moving=moving, waiting=waiting, fresh=fresh) == 0
        assert probe.steps == 0
    offset = 0
    for _ in probe.OFFSETS:
        offset += probe.next(moving=False, waiting=True, fresh=True)
        assert abs(offset) <= 12
    assert offset == 0
    assert probe.next(moving=False, waiting=True, fresh=True) == 0


def test_speed_reference_is_interpolated_in_source_time():
    reference = RecordedSpeed([dict(seconds=0, speed=0), dict(seconds=1, speed=5),
                               dict(seconds=2, speed=0)])
    assert reference.sample(45000) == pytest.approx(9)
    assert reference.preview(135000, 45000) == 0
    with pytest.raises(ValueError, match='Invalid recorded Faggio speed'):
        RecordedSpeed([dict(seconds=1, speed=0), dict(seconds=1, speed=0)])


def test_steering_changes_do_not_require_dropping_the_accelerator():
    assert motion_keys(dict(pedal='throttle', steering=0)) == {'KeyW'}
    assert motion_keys(dict(pedal='throttle', steering=.2)) == {'KeyW', 'KeyD'}
    assert motion_keys(dict(pedal='brake', steering=-.1)) == {'KeyS', 'KeyA'}
    assert motion_keys(dict(pedal='coast', steering=.04)) == set()


def test_native_analog_axis_neutralizes_on_expiry_stale_frames_and_pointer_unlock():
    node = shutil.which('node')
    if node is None:
        pytest.skip('Node is needed to execute the native axis adapter')
    script = r'''
const assert = require('node:assert/strict');
let now=0, age=0;
globalThis.navigator={};
globalThis.window={dispatchEvent(){}};
globalThis.document={pointerLockElement:{}};
globalThis.performance={now:()=>now};
globalThis.sphereLiveObserver={status:()=>({ageMs:age})};
(''' + ANALOG_STEERING + r''')();
const axis=()=>navigator.getGamepads()[0].axes[0];
window.sphereFaggioSteering(.75);
assert.ok(Math.abs(axis() - .79) < .000001);
now=250;
assert.equal(axis(),0);
window.sphereFaggioSteering(-.75);
age=250;
assert.equal(axis(),0);
age=1;
assert.ok(Math.abs(axis() + .79) < .000001);
document.pointerLockElement=null;
assert.equal(axis(),0);
assert.throws(()=>window.sphereFaggioSteering(1.01), /Invalid lab steering/);
'''
    result = subprocess.run([node, '-e', script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr

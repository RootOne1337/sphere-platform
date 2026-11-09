import json
import shutil
import subprocess

import pytest

from scripts.pilot.browser_route_lab.follow_faggio import (
    ANALOG_STEERING,
    RecordedSpeed,
    StationaryPitchProbe,
    motion_keys,
    reference_source,
)
from scripts.pilot.browser_route_lab.follow_world import file_sha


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


def test_first_slice_requires_its_own_parent_and_binds_the_source_end(tmp_path):
    parent = tmp_path / 'parent'
    segment = tmp_path / 'segment'
    parent.mkdir()
    segment.mkdir()
    original = dict(videoSha256='a'*64, frames=[dict(timestampUs=n) for n in (2500, 42500, 82500)])
    parent_receipt = parent / 'capture.json'
    parent_receipt.write_text(json.dumps(original))
    partition = dict(sourceCaptureReceiptSha256=file_sha(parent_receipt), sourceVideoSha256='a'*64,
                     firstFrameIndex=0, lastFrameIndex=1, firstTimestampUs=2500, lastTimestampUs=42500)
    slice_receipt = segment / 'capture.json'
    first = dict(captureSlice=partition, frames=[dict(timestampUs=n) for n in (0, 40000)])
    slice_receipt.write_text(json.dumps(first))
    assert reference_source(segment, parent) == (original, parent, .04)
    with pytest.raises(ValueError, match='Only the first slice'):
        reference_source(segment, None)
    partition['lastTimestampUs'] += 1
    slice_receipt.write_text(json.dumps(first))
    with pytest.raises(ValueError, match='does not match'):
        reference_source(segment, parent)

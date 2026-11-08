"""The replay's normal entry point must satisfy the current live HTTP contract."""

import hashlib
import importlib.util
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from scripts.pilot import check_route_full_replay as replay


@pytest.mark.skipif(not all(importlib.util.find_spec(name) for name in ('cv2', 'numpy')),
                   reason='optional CPU vision dependencies required')
@pytest.mark.parametrize('drop_windows, expected_times, max_seconds, decoder_stall', [
    ((), [0., .1, .2, .3, .4], 5, 0),
    (((.2, .3), (.1, .2)), [0., .3, .4], 120, 0),
    ((), [0., .2, .3, .4], 5, .175),
])
def test_full_replay_starts_and_observes_without_claiming_applied_input(
        tmp_path, monkeypatch, drop_windows, expected_times, max_seconds, decoder_stall):
    import numpy as np

    from motor_worker import browser_teach
    from scripts.pilot import resource_guard, route_workspace
    from tests.test_motor_route_localization import SparseLocalizationTests

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(resource_guard, 'windows_memory', lambda: {'availableRamBytes': 8 * 1024**3})
    monkeypatch.setattr(route_workspace, 'resource_checkpoint', lambda *args, **kwargs: None)
    # Runtime source hashes and fixture files stay inside the isolated test root.
    for name in ('motor_worker/route_localization.py', 'motor_worker/route_tracking.py',
                 'motor_worker/walk_route.py', 'motor_worker/route_reference_view.py',
                 'scripts/pilot/route_workspace.py', 'scripts/pilot/check_route_full_replay.py'):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('fixture runtime stamp')

    source = tmp_path / '.local-pilot/reconstruction-jobs' / ('a' * 32)
    inputs = source / 'input'
    inputs.mkdir(parents=True)
    geometry = b'{}'
    manifest = b'{"id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}'
    (source / 'geometry.json').write_bytes(geometry)
    (inputs / 'manifest.json').write_bytes(manifest)
    (inputs / 'video.h264').write_bytes(b'synthetic decoder fixture')
    (source / 'state.json').write_text('{"phase":"sparse_complete"}')
    (source / 'control.json').write_text('{"mask":"none","steps":5000}')
    navigation = source / 'navigation' / ('c' * 32)
    navigation.mkdir(parents=True)
    (navigation.parent / 'active.json').write_text(json.dumps({'id': navigation.name}))
    (navigation / 'state.json').write_text('{"phase":"ready"}')
    fixture = SparseLocalizationTests('test_blank_real_rgb_has_no_pose')
    fixture.setUp()
    source_sha = hashlib.sha256(manifest).hexdigest()
    route = replace(fixture.route, source_capture_sha256=source_sha)
    route_sha = route.save(navigation / 'route.json')
    (navigation / 'receipt.json').write_text(json.dumps(dict(
        sha256=route_sha, geometry_sha256=hashlib.sha256(geometry).hexdigest(),
        source_capture_sha256=source_sha, cameras=8, landmarks=240,
        pipeline_sha256=route.pipeline_sha256, camera_trace_only=True,
        map_support=dict(all_reference_neighborhoods_supported=True, all_reference_intervals_observed=True),
        source_coverage=dict(endpoints_observed=True))))

    capture = SimpleNamespace(root=inputs, geometry=(960, 540), manifest=json.loads(manifest))
    image = SimpleNamespace(to_ndarray=lambda **kwargs: np.zeros((540, 960, 3), np.uint8))
    frames = [({'index': 8 + index, 'relative_ticks_90k': index * 9000}, image) for index in range(5)]
    monkeypatch.setattr(browser_teach, 'validate_browser', lambda directory: capture)
    if decoder_stall:
        # A slow decoder leaves the next frame 75 ms behind the real source
        # clock. Skip that queued image, then wait for the original 200 ms tick.
        clock = [0.]
        real_time = replay.time
        monkeypatch.setattr(replay, 'time', SimpleNamespace(
            perf_counter=lambda: clock[0], process_time=real_time.process_time,
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds)))

        def decoded(_capture):
            for at, frame in enumerate(frames):
                if at == 1:
                    clock[0] += decoder_stall
                yield frame
        monkeypatch.setattr(browser_teach, 'decoded_browser', decoded)
    else:
        monkeypatch.setattr(browser_teach, 'decoded_browser', lambda capture: iter(frames))

    report = replay.run(source, tmp_path / '.local-pilot/result', max_seconds=max_seconds, drop_windows=drop_windows)

    assert report['observations'] == len(expected_times)
    assert [sample['seconds'] for sample in report['samples']] == expected_times
    assert report['skippedLate'] == bool(decoder_stall)
    assert report['presentationLagLimitMs'] == 50
    assert report['droppedSourceFrames'] == len(drop_windows)
    assert report['dropWindows'] == [
        dict(startSeconds=start, endSeconds=end, droppedSourceFrames=1)
        for start, end in sorted(drop_windows)
    ]
    assert all(sample['sourceAgeMs'] >= sample['queryAgeMs'] for sample in report['samples'])
    assert report['physicalActions'] == 0
    assert report['counts'] == {'unknown': len(expected_times)}
    assert report['sourceUnchanged'] and report['runtimeUnchanged']
    assert all(sample['stick'] == [0, 0] for sample in report['samples'])
    cleanup = json.loads((tmp_path / '.local-pilot/result/fixture-receipt.json').read_bytes())
    assert cleanup['temporaryCopiesRemoved'] is True


@pytest.mark.parametrize('windows, error', [
    (((-.1, 1.),), 'range'),
    (((1., 1.),), 'range'),
    (((1., 5.1),), 'range'),
    (((float('nan'), 1.),), 'range'),
    (((0., 2.), (1., 3.)), 'overlap'),
])
def test_drop_window_validation(windows, error):
    with pytest.raises(ValueError, match=f'full_replay_drop_window_{error}'):
        replay.validate_drop_windows(windows, 5)

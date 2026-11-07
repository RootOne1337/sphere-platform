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
def test_full_replay_starts_and_observes_without_claiming_applied_input(tmp_path, monkeypatch):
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
    frames = [({'index': 8 + index, 'relative_ticks_90k': index * 9000}, image) for index in range(2)]
    monkeypatch.setattr(browser_teach, 'validate_browser', lambda directory: capture)
    monkeypatch.setattr(browser_teach, 'decoded_browser', lambda capture: iter(frames))

    report = replay.run(source, tmp_path / '.local-pilot/result', max_seconds=5)

    assert report['observations'] == 2
    assert report['physicalActions'] == 0
    assert report['counts'] == {'unknown': 2}
    assert report['sourceUnchanged'] and report['runtimeUnchanged']
    assert all(sample['stick'] == [0, 0] for sample in report['samples'])
    cleanup = json.loads((tmp_path / '.local-pilot/result/fixture-receipt.json').read_bytes())
    assert cleanup['temporaryCopiesRemoved'] is True

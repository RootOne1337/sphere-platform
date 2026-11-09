import hashlib
import json
import sqlite3
import sys
import time
from contextlib import closing
from types import SimpleNamespace

import pytest

from scripts.pilot import route_fused_recovery as native
from scripts.pilot import route_learned_global_recovery as global_recovery
from scripts.pilot.learned_route_features import SOURCE, WEIGHTS


def fixture(tmp_path, monkeypatch):
    folder = tmp_path / 'learned-recovery'
    (folder / 'images').mkdir(parents=True)
    rows = []
    for index in range(14):
        name = f'{index:08}.png'
        (folder / 'images' / name).write_bytes(b'source RGB')
        rows.append(dict(image='images/' + name,
                         png_sha256=hashlib.sha256(b'source RGB').hexdigest()))
    (folder / 'reconstruction-input.json').write_text(json.dumps(dict(images=rows)))
    (folder / 'features.json').write_text(json.dumps(dict(
        method='opencv-rootsift-lightglue', lightglue_source=SOURCE, weights_sha256=WEIGHTS,
        geometric_verification_complete=True, views=14, max_features=1024)))
    with closing(sqlite3.connect(folder / 'database.db')) as db, db:
        db.executescript('CREATE TABLE images(image_id INTEGER,name TEXT);'
                         'CREATE TABLE keypoints(image_id INTEGER,rows INTEGER);'
                         'CREATE TABLE descriptors(image_id INTEGER,rows INTEGER,cols INTEGER);'
                         'CREATE TABLE two_view_geometries(pair_id INTEGER,rows INTEGER,config INTEGER);')
        db.executemany('INSERT INTO images VALUES(?,?)', [(i+1, f'{i:08}.png') for i in range(14)])
        db.executemany('INSERT INTO keypoints VALUES(?,32)', [(i+1,) for i in range(14)])
        db.executemany('INSERT INTO descriptors VALUES(?,32,128)', [(i+1,) for i in range(14)])
        db.execute('INSERT INTO two_view_geometries VALUES(1,25,2)')
    binary = tmp_path / 'colmap.exe'
    binary.write_bytes(b'pinned fixture')
    monkeypatch.setattr(native, 'COLMAP', binary)
    monkeypatch.setattr(native, 'COLMAP_SHA256', hashlib.sha256(binary.read_bytes()).hexdigest())
    calls = []

    class Model:
        def write(self, target):
            for name in ('cameras', 'images', 'points3D', 'frames', 'rigs'):
                (target / (name + '.bin')).write_bytes(b'measured model')

    model = Model()
    monkeypatch.setitem(sys.modules, 'pycolmap', SimpleNamespace(Reconstruction=lambda _: model))

    def run(arguments, output, label, maximum, check):
        check()
        calls.append(dict(arguments=arguments, maximum=maximum, label=label))
        target = output / 'models/0'
        target.mkdir()
        model.write(target)
        return dict(status='completed', maximum_seconds=maximum)

    monkeypatch.setattr(native, 'run_native', run)
    monkeypatch.setattr(global_recovery, '_qualify_model',
                        lambda model, *args: (model, dict(before_ba_removed=3, after_ba_removed=0,
                                                        audit=dict(structural='complete'))))
    return folder, model, calls


def assessment(*, admitted=True, error=1.):
    return dict(route_admissible=admitted, scene_admissible=True, coverage=1., registered=14,
                reprojection_px=error, points=500)


def run(folder, **kwargs):
    return global_recovery.recover_global(folder, kwargs.pop('baseline_report', None), 14, 0., 7.,
        remaining_seconds=kwargs.pop('remaining_seconds', 200),
        check=kwargs.pop('check', lambda: None),
        evaluate=kwargs.pop('evaluate', lambda *a, **k: (dict(cameras=[]), assessment())), **kwargs)


def test_copies_only_verified_database_and_adopts_strictly_qualified_better_model(tmp_path, monkeypatch):
    folder, model, calls = fixture(tmp_path, monkeypatch)
    before = (folder / 'database.db').read_bytes()
    chosen, report = run(folder)
    assert chosen is model and report['accepted'] and report['chosen_model'] == 'global/0'
    assert len(calls) == 1 and calls[0]['maximum'] <= 90
    assert calls[0]['arguments'][3] == folder / 'global-fallback/database.db'
    assert (folder / 'database.db').read_bytes() == before
    assert report['source_modified'] is False and report['features_reused']
    assert report['models'][0]['track_policy']['before_ba_removed'] == 3
    assert len(report['model_sha256']) == 5 and not report['physical_actions']
    assert json.loads((folder / 'global-fallback/result.json').read_bytes())['accepted']


@pytest.mark.parametrize('kind', ['rejected', 'rank_worse', 'strict_audit_failed'])
def test_global_exit_success_does_not_override_quality_rank_or_native_audit(tmp_path, monkeypatch, kind):
    folder, _, _ = fixture(tmp_path, monkeypatch)
    options = {}
    if kind == 'rejected':
        options['evaluate'] = lambda *a, **k: (None, assessment(admitted=False))
    elif kind == 'rank_worse':
        options['baseline_report'] = assessment(error=.5)
    else:
        def reject(*args):
            raise ValueError('component_merge_duplicate_image_observation')
        monkeypatch.setattr(global_recovery, '_qualify_model', reject)
    chosen, report = run(folder, **options)
    assert chosen is None and not report['accepted']
    if kind == 'strict_audit_failed':
        assert report['models'][0]['error_code'] == 'component_merge_duplicate_image_observation'


@pytest.mark.parametrize('kind,reason', [
    ('missing_database', 'learned_global_verified_database_unavailable'),
    ('missing_binary', 'learned_global_native_unavailable'),
    ('wrong_binary', 'learned_global_native_identity_mismatch'),
    ('unverified', 'learned_global_verified_database_required'),
    ('short_budget', 'learned_global_insufficient_remaining_budget'),
    ('bad_namespace', 'learned_global_database_images'),
])
def test_unavailable_or_unverified_inputs_never_launch_native(tmp_path, monkeypatch, kind, reason):
    folder, _, calls = fixture(tmp_path, monkeypatch)
    options = {}
    if kind == 'missing_database':
        (folder / 'database.db').unlink()
    elif kind == 'missing_binary':
        native.COLMAP.unlink()
    elif kind == 'wrong_binary':
        native.COLMAP.write_bytes(b'wrong binary')
    elif kind == 'unverified':
        (folder / 'features.json').write_text('{}')
    elif kind == 'short_budget':
        options['remaining_seconds'] = 59
    elif kind == 'bad_namespace':
        with closing(sqlite3.connect(folder / 'database.db')) as db, db:
            db.execute("UPDATE images SET name='another.png' WHERE image_id=1")
    chosen, report = run(folder, **options)
    assert chosen is None and not report['accepted'] and not calls
    assert report.get('error_code', report['reason']) == reason


@pytest.mark.parametrize('reason', ['cancelled', 'resource_guard_host_commit'])
def test_cancellation_or_resource_refusal_propagates_and_keeps_receipt(tmp_path, monkeypatch, reason):
    folder, _, _ = fixture(tmp_path, monkeypatch)
    def fail(*args):
        raise RuntimeError(reason)
    monkeypatch.setattr(native, 'run_native', fail)
    with pytest.raises(RuntimeError, match=reason):
        run(folder)
    report = json.loads((folder / 'global-fallback/result.json').read_bytes())
    assert not report['accepted'] and report['reason'] == reason


def test_changed_source_database_defeats_otherwise_accepted_candidate(tmp_path, monkeypatch):
    folder, _, _ = fixture(tmp_path, monkeypatch)
    def evaluate(*args, **kwargs):
        with closing(sqlite3.connect(folder / 'database.db')) as db, db:
            db.execute('UPDATE keypoints SET rows=31 WHERE image_id=1')
        return dict(cameras=[]), assessment()
    chosen, report = run(folder, evaluate=evaluate)
    assert chosen is None and not report['accepted']
    assert report['source_modified'] and report['reason'] == 'learned_global_source_changed'


def test_existing_global_intent_cannot_repeat_native_work(tmp_path, monkeypatch):
    folder, _, calls = fixture(tmp_path, monkeypatch)
    run(folder)
    with pytest.raises(RuntimeError, match='learned_global_existing_intent'):
        run(folder)
    assert len(calls) == 1


@pytest.mark.parametrize('can_prune', [False, True])
def test_maximum_only_failure_can_remove_a_bounded_whole_track(monkeypatch, can_prune):
    from scripts.pilot import route_native_track_policy as policy
    from tests.test_route_native_track_policy import model

    reconstruction = model()
    reconstruction.update_point_3d_errors = lambda: None
    reconstruction.images[1].points2D[0].xy[0] += 9
    before = policy.measurement_signature(reconstruction)
    if not can_prune:
        with pytest.raises(policy.NativeTrackMeasuredSupportError):
            global_recovery._audit_with_track_pruning(reconstruction, lambda: None)
        assert policy.measurement_signature(reconstruction) == before
        return

    # Permit exactly one track out of this small fixture.
    monkeypatch.setattr(global_recovery, 'MAX_OUTLIER_TRACK_FRACTION', .05)
    audit, removed = global_recovery._audit_with_track_pruning(reconstruction, lambda: None)
    assert removed == [1]
    assert audit['minimum_camera_support_4px'] == 19
    assert audit['actual_reprojection_px']['maximum'] < 1e-10
    del before['xyz'][1]
    assert policy.measurement_signature(reconstruction) == before


@pytest.mark.parametrize('kind', ['audit_failure', 'intrinsics_changed', 'pixels_changed', 'success'])
def test_qualification_runs_fixed_k_child_and_strict_native_audit(tmp_path, monkeypatch, kind):
    from scripts.pilot import route_native_track_policy as policy
    folder, model, _ = fixture(tmp_path, monkeypatch)
    # Exercise the real qualifier rather than the main fixture's simple stand-in.
    monkeypatch.undo()
    target = folder / 'qualification'
    target.mkdir()
    signature = dict(cameras={1: 'fixed K'}, images={1: ('frame.png', 1, 'pose', 'all XY')})
    measured = dict(cameras=dict(signature['cameras']), images=dict(signature['images']))
    if kind == 'intrinsics_changed':
        measured['cameras'][1] = 'different K'
    if kind == 'pixels_changed':
        measured['images'][1] = ('frame.png', 1, 'pose', 'different XY')
    calls = []
    monkeypatch.setattr(model, 'num_points3D', lambda: 500, raising=False)
    monkeypatch.setattr(model, 'update_point_3d_errors', lambda: None, raising=False)
    monkeypatch.setitem(sys.modules, 'pycolmap', SimpleNamespace(Reconstruction=lambda _: model))
    monkeypatch.setattr(policy, 'filter_whole_tracks', lambda *a, **k: dict(removed_count=3))
    signatures = iter([signature, measured])
    monkeypatch.setattr(policy, 'measurement_signature', lambda *a, **k: next(signatures))
    def audit(*args, **kwargs):
        calls.append('audit')
        if kind == 'audit_failure':
            raise ValueError('component_merge_duplicate_image_observation')
        return dict(structural='complete')
    monkeypatch.setattr(policy, 'audit_native_model', audit)
    def child(arguments, output, label, seconds, check):
        calls.append('child')
        assert label.endswith('fixed-k-ba') and seconds <= 60
        adjusted = arguments[-1]
        adjusted.mkdir()
        model.write(adjusted)
        return dict(status='completed')
    monkeypatch.setattr(native, 'run_native', child)
    if kind == 'success':
        chosen, report = global_recovery._qualify_model(model, target, '0', native,
                                                      time.monotonic()+100, lambda: None)
        assert chosen is model and report['before_ba_removed'] == 3
        assert calls == ['child', 'audit']
    else:
        reason = dict(audit_failure='component_merge_duplicate_image_observation',
                      intrinsics_changed='native_track_ba_changed_intrinsics',
                      pixels_changed='native_track_ba_changed_pixels')[kind]
        with pytest.raises(ValueError, match=reason):
            global_recovery._qualify_model(model, target, '0', native,
                                          time.monotonic()+100, lambda: None)
        assert calls[0] == 'child'

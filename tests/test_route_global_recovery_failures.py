"""Solver/component failures cannot hide a separately verified global route."""

import json
import sys
from types import SimpleNamespace

import pytest

from scripts.pilot import route_fused_recovery as native
from scripts.pilot import route_learned_global_recovery as global_recovery
from tests.test_route_learned_global_recovery import fixture, run as run_global
from tests.test_route_learned_recovery import model, run as run_learned, setup_native, setup_source


@pytest.mark.parametrize('failure', ['incremental_solver_failed', 'cancelled',
                                    'resource_guard_host_commit', 'learned_recovery_timeout'])
def test_incremental_solver_failure_can_reuse_verified_features_but_not_cancelled_work(
        tmp_path, monkeypatch, failure):
    job, prepared = setup_source(tmp_path)
    seen = setup_native(monkeypatch, {})
    alternative = model()
    global_calls = []

    def failed(*args, **kwargs):
        raise RuntimeError(failure)

    def recover(*args, **kwargs):
        kwargs['check']()
        global_calls.append(args[0])
        return alternative, dict(accepted=True, models=[], chosen_model='global/0', method='verified_global')

    monkeypatch.setattr(sys.modules['pycolmap'], 'incremental_mapping', failed)
    monkeypatch.setattr(global_recovery, 'recover_global', recover)
    if failure in {'cancelled', 'resource_guard_host_commit'}:
        with pytest.raises(RuntimeError, match=failure):
            run_learned(job, prepared, None)
    else:
        chosen, report = run_learned(job, prepared, None)
        assert (chosen is alternative) == (failure == 'incremental_solver_failed')
        assert report['accepted'] == (failure == 'incremental_solver_failed')
        if global_calls:
            assert report['incremental_failure']['error_code'] == failure
    assert len(global_calls) == (failure == 'incremental_solver_failed')
    assert seen['matcher_calls'] == 1


@pytest.mark.parametrize('bad_first', [False, True])
def test_bad_component_keeps_independently_qualified_global_component(tmp_path, monkeypatch, bad_first):
    folder, good, _ = fixture(tmp_path, monkeypatch)
    original = native.run_native
    bad = object()

    def mapping(*args):
        receipt = original(*args)
        target = folder / 'global-fallback/models/1'
        target.mkdir()
        good.write(target)
        return receipt

    monkeypatch.setattr(native, 'run_native', mapping)
    bad_id = '0' if bad_first else '1'
    monkeypatch.setitem(sys.modules, 'pycolmap', SimpleNamespace(
        Reconstruction=lambda path: bad if path.name == bad_id else good))

    def qualify(candidate, *args):
        if candidate is bad:
            raise ValueError('native_track_points_insufficient')
        return candidate, dict(audit=dict(structural='complete'))

    monkeypatch.setattr(global_recovery, '_qualify_model', qualify)
    chosen, report = run_global(folder)
    assert chosen is good and report['accepted']
    assert report['chosen_model'] == ('global/1' if bad_first else 'global/0')
    rejected = next(row for row in report['models'] if not row['route_admissible'])
    assert rejected['error_code'] == 'native_track_points_insufficient'
    assert json.loads((folder / 'global-fallback/result.json').read_bytes())['accepted']


@pytest.mark.parametrize('failure', ['cancelled', 'resource_guard_host_commit', 'fused_child_memory_quota'])
def test_shared_refusal_defeats_an_already_qualified_global_component(tmp_path, monkeypatch, failure):
    folder, good, _ = fixture(tmp_path, monkeypatch)
    original = native.run_native

    def mapping(*args):
        receipt = original(*args)
        target = folder / 'global-fallback/models/1'
        target.mkdir()
        good.write(target)
        return receipt

    monkeypatch.setattr(native, 'run_native', mapping)

    def qualify(candidate, output, label, *args):
        if label == 'model-1':
            raise RuntimeError(failure)
        return candidate, dict(audit=dict(structural='complete'))

    monkeypatch.setattr(global_recovery, '_qualify_model', qualify)
    expected = 'resource_guard_learned_global_child_memory' if failure == 'fused_child_memory_quota' else failure
    with pytest.raises(RuntimeError, match=expected):
        run_global(folder)
    report = json.loads((folder / 'global-fallback/result.json').read_bytes())
    assert not report['accepted'] and report['chosen_model'] is None

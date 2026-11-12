import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.pilot.browser_route_lab import run_faggio_condition_matrix as runner


def case(hour=6.5, weather=9):
    minute = round(hour * 60)
    return dict(id=f't{minute // 60:02d}{minute % 60:02d}-w{weather:02d}',
                hour=hour, weatherId=weather, headlights=False)


def test_plan_requires_matching_unique_scenario_ids(tmp_path):
    path = tmp_path / 'plan.json'
    entry = case()
    path.write_text(json.dumps(dict(scenarios=[entry])), encoding='utf-8')
    assert runner.load_plan(path) == {'t0630-w09': entry}
    path.write_text(json.dumps(dict(scenarios=[entry, entry])), encoding='utf-8')
    with pytest.raises(ValueError, match='duplicate scenario'):
        runner.load_plan(path)


def test_restart_skips_terminal_receipts_and_archives_only_launch_errors(tmp_path, monkeypatch):
    scenario_a, scenario_b = case(6.5), case(20.5)
    skipped, retry = (tmp_path / item['id'] for item in (scenario_a, scenario_b))
    skipped.mkdir()
    retry.mkdir()
    (skipped / 'progress.json').write_text(json.dumps(dict(completeEvidence=True, phase='vehicle_relocalization_timeout')))
    (retry / 'progress.json').write_text(json.dumps(dict(completeEvidence=True, phase='error')))
    spawned = []

    def spawn(command, **kwargs):
        spawned.append(command)
        destination = Path(command[command.index('--output') + 1])
        destination.mkdir()
        runner.write_json(destination / 'progress.json', dict(completeEvidence=True, phase=runner.TERMINAL_SUCCESS))
        return SimpleNamespace(pid=123, poll=lambda: 0)

    monkeypatch.setattr(runner.subprocess, 'Popen', spawn)
    monkeypatch.setattr(runner, 'available_to_start', lambda _, **_options: None)
    monkeypatch.setattr(runner, 'POLL_INTERVAL', 0)
    plan = {item['id']: item for item in (scenario_a, scenario_b)}
    assert runner.launch(tmp_path, plan, ['--analog'], parallelism=2, retry_errors=True) == 0
    assert len(spawned) == 1 and spawned[0][-4:] == ['--live-hour', '20.5', '--live-weather', '9']
    archived, = (tmp_path / '_launcher' / 'archive').iterdir()
    assert runner.read_progress(archived)['phase'] == 'error'
    states = json.loads((tmp_path / '_launcher' / 'state.json').read_bytes())['scenarios']
    assert states[scenario_a['id']]['status'] == 'route_stopped'
    assert states[scenario_b['id']]['status'] == 'finished'
    with pytest.raises(ValueError, match='Frozen Faggio arguments differ'):
        runner.launch(tmp_path, plan, ['--coast-first'], parallelism=2)


def test_pressure_defers_queue_without_spawning(tmp_path, monkeypatch):
    item = case()
    monkeypatch.setattr(runner, 'available_to_start', lambda _, **_options: 'example resource finding')
    assert runner.launch(tmp_path, {item['id']: item}, ['--analog'], parallelism=2) == 1
    status = json.loads((tmp_path / '_launcher' / 'state.json').read_bytes())['scenarios'][item['id']]
    assert status == dict(status='deferred', reason='example resource finding')


def test_second_renderer_needs_more_commit_runway(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, 'os', SimpleNamespace(name='nt'))
    monkeypatch.setattr(runner.shutil, 'disk_usage', lambda _: SimpleNamespace(free=12 * runner.GIB))
    monkeypatch.setattr(runner, 'windows_memory', lambda: dict(
        committedBytes=42 * runner.GIB, commitLimitBytes=50 * runner.GIB, availableRamBytes=10 * runner.GIB))
    assert runner.available_to_start(tmp_path) is None
    assert '5 GiB' in runner.available_to_start(tmp_path, active_workers=1)


def test_resume_treats_different_spellings_as_the_same_path(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, 'REPO', tmp_path)
    path = tmp_path / 'recordings' / 'source'
    expected = ['--record', str(path), '--seconds', '200']
    assert runner.comparable_arguments(['--record=recordings/source', '--seconds', '200']) == expected
    assert runner.comparable_arguments(['--record', path.as_posix(), '--seconds', '200']) == expected
    assert runner.comparable_arguments(['--record', path.as_posix(), '--seconds', '210']) != expected


def test_final_observation_supersedes_stale_launcher_poll():
    data = {'observations': [{'seconds': 4, 'referenceProgressFraction': .25},
                             {'seconds': 6, 'referenceProgressFraction': None}]}
    assert runner.final_observation(data) == dict(seconds=6, observations=2, progress=.25)


def test_missing_renderer_preserves_failure_and_defers_unstarted_scenarios(tmp_path, monkeypatch):
    cases = [case(hour) for hour in (6.5, 9, 12)]
    plan = {item['id']: item for item in cases}
    launched = []

    def spawn(command, **_options):
        destination = Path(command[command.index('--output') + 1])
        destination.mkdir()
        launched.append(destination.name)
        runner.write_json(destination / 'progress.json', dict(
            completeEvidence=True, phase='error', failure=runner.RENDERER_NOT_DELIVERED,
            conditions={'startupStage': 'conditions'}))
        return SimpleNamespace(pid=123, poll=lambda: 1)

    monkeypatch.setattr(runner.subprocess, 'Popen', spawn)
    monkeypatch.setattr(runner, 'available_to_start', lambda _, **_options: None)
    monkeypatch.setattr(runner, 'POLL_INTERVAL', 0)
    assert runner.launch(tmp_path, plan, ['--analog'], parallelism=2) == 1
    assert launched == [cases[0]['id']]
    states = json.loads((tmp_path / '_launcher' / 'state.json').read_bytes())['scenarios']
    assert [states[key]['status'] for key in plan] == ['execution_error', 'deferred', 'deferred']

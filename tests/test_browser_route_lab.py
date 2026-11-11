import json
import math
from types import SimpleNamespace

import pytest

from scripts.pilot.browser_route_lab import pipeline
from scripts.pilot.browser_route_lab.capture_world import (
    play_scenario,
    shifted_scenario,
    validate_scenario,
)
from scripts.pilot.browser_route_lab.split_capture import plan_windows


def scenario(seconds):
    return {
        'at': [2824, -1616, 12.5],
        'to': [2824, -1636, 12.5],
        'stages': [{'seconds': duration, 'keys': ['KeyW']} for duration in seconds],
    }


def test_capture_geometry_requires_the_full_canvas_to_match_the_source():
    assert pipeline.capture_geometry(dict(width=960, height=540)) == (960, 540)
    full = dict(canvasFraming='full', width=1230, height=560, sourceWidth=1230, sourceHeight=560)
    assert pipeline.capture_geometry(full) == (1230, 560)
    assert pipeline.capture_geometry(dict(full, canvasFraming='fit', width=960, height=540)) == (960, 540)
    with pytest.raises(ValueError, match='outside the bounded source'):
        pipeline.capture_geometry(dict(full, canvasFraming='fit', width=960, height=540, sourceHeight=True))
    with pytest.raises(ValueError, match='bounded source'):
        pipeline.capture_geometry(dict(full, sourceWidth=1228))
    with pytest.raises(ValueError, match='bounded source'):
        pipeline.capture_geometry(dict(full, width=1231, sourceWidth=1231))
    with pytest.raises(ValueError, match='bounded source'):
        pipeline.capture_geometry(dict(full, width=1920, height=1080, sourceWidth=1920, sourceHeight=1080))
    with pytest.raises(ValueError, match='verified full canvas'):
        pipeline.capture_geometry(dict(full, canvasFraming=None))


def test_five_minute_scenario_fits_with_time_for_recovery():
    assert validate_scenario(scenario([15] * 20)) == 300
    assert validate_scenario(scenario([15] * 24)) == 360
    with pytest.raises(ValueError, match='5–360 seconds'):
        validate_scenario(scenario([15] * 24 + [.25]))


def test_five_minute_capture_is_partitioned_with_seekable_overlap():
    frames = [{'timestampUs': round(index / 24 * 1_000_000)} for index in range(7201)]
    keyframes = list(range(0, len(frames), 24))
    windows = plan_windows(frames, keyframes, 70, 10)
    assert len(windows) == 5
    assert windows[0][0] == 0 and windows[-1][1] == len(frames)
    assert all(start in keyframes and end - start <= 70 * 24 + 1 for start, end in windows)
    assert all(end - 1 - next_start >= 10 * 24 for (_, end), (next_start, _) in zip(windows, windows[1:]))
    with pytest.raises(ValueError, match='no seekable overlap'):
        plan_windows(frames, [0, 70 * 24, 140 * 24], 70, 10)


def test_direct_window_preparation_writes_control_before_running_worker(tmp_path, monkeypatch):
    calls = []

    def invoke(module, args, log):
        control = json.loads((tmp_path / 'control.json').read_bytes())
        assert control['route_only'] is True
        assert control['physicalActions'] == 0
        calls.append(module)
        if module.endswith('prepare_route_workspace'):
            (tmp_path / 'navigation' / args[-1] / 'state.json').write_text('{"phase":"ready"}')

    monkeypatch.setattr(pipeline, 'invoke', invoke)
    assert pipeline.prepare(tmp_path).is_dir()
    assert calls == ['scripts.pilot.reconstruct_route', 'scripts.pilot.prepare_route_workspace']
    with pytest.raises(ValueError, match='fresh job'):
        pipeline.prepare(tmp_path)


def test_faggio_scenario_cannot_use_flight_controls():
    configured = scenario([2, 2, 2])
    configured['view'] = 'faggio-first-person'
    configured['stages'][1]['keys'] = ['KeyW', 'KeyD']
    assert validate_scenario(configured) == 6
    configured['stages'][1]['mouseX'] = 100
    with pytest.raises(ValueError, match='fixed first-person camera'):
        validate_scenario(configured)


def test_randomized_start_is_repeatable_and_changes_only_the_initial_view():
    nominal = scenario([2, 2, 2])
    shifted = shifted_scenario(nominal, 308)
    assert shifted == shifted_scenario(nominal, 308)
    assert shifted['startJitter'] != shifted_scenario(nominal, 309)['startJitter']
    assert 0 < math.dist(shifted['at'], nominal['at']) <= 2
    assert 0 < abs(shifted['startJitter']['yawDegrees']) <= 6
    assert math.dist(shifted['at'], shifted['to']) == pytest.approx(20)
    assert shifted['stages'] == nominal['stages']


def test_forward_key_stays_held_through_turn():
    events = []
    page = SimpleNamespace(
        url='https://samp.directory/tools/world?at=0,0,0&to=1,0,0',
        keyboard=SimpleNamespace(down=lambda key: events.append(('down', key)),
                                 up=lambda key: events.append(('up', key))),
        evaluate=lambda *args: 0 if len(args) == 1 else events.append(('look', args[1])),
        wait_for_timeout=lambda _: None,
        is_closed=lambda: False,
    )
    configured = scenario([1, 1, 1])
    configured['stages'][1].update(mouseX=60, steps=2)
    play_scenario(page, configured, 0)
    assert events == [('down', 'KeyW'), ('look', 30), ('look', 30), ('up', 'KeyW')]


def test_replay_summary_excludes_an_old_source_even_when_http_reply_is_fast():
    from scripts.pilot.browser_route_lab.pipeline import summarize

    samples = [dict(seconds=at, pose='localized', queryExpired=query_expired,
                    sourceExpired=source_expired, poseReason='verified', phase='following')
               for at, query_expired, source_expired in
               ((.1, False, True), (.2, False, False), (.3, True, True), (.4, False, False))]
    result = dict.fromkeys(('counts', 'observations', 'skippedLate', 'expiredQueries',
        'referenceFramesExcluded', 'queryAgeMs', 'sourceAgeMs', 'expiredSourceFrames', 'dropWindows',
        'droppedSourceFrames', 'planReasons', 'physicalActions', 'sourceUnchanged'), None)
    summary = summarize(dict(result, samples=samples))
    assert summary['freshLocalized'] == 2
    assert summary['firstFreshSeconds'] == .2
    assert summary['lastFreshSeconds'] == .4
    assert summary['maxFreshPoseGapSeconds'] == .2
    assert summary['freshnessBasis'] == 'both_query_and_original_source_clock_under_250ms'

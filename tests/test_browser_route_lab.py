import math
from types import SimpleNamespace

import pytest

from scripts.pilot.browser_route_lab.capture_world import play_scenario, shifted_scenario, validate_scenario


def scenario(seconds):
    return {
        'at': [2824, -1616, 12.5],
        'to': [2824, -1636, 12.5],
        'stages': [{'seconds': duration, 'keys': ['KeyW']} for duration in seconds],
    }


def test_two_minute_scenario_is_bounded():
    assert validate_scenario(scenario([15] * 8)) == 120
    with pytest.raises(ValueError, match='5–120 seconds'):
        validate_scenario(scenario([15] * 8 + [.25]))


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

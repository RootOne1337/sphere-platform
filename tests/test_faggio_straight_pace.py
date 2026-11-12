"""Regression tests for the browser lab's scale-free reference pace profile."""

from types import SimpleNamespace

import numpy as np
import pytest

from scripts.pilot.browser_route_lab.faggio_straight_pace import StraightVisualPace
from scripts.pilot.browser_route_lab.faggio_visual_pace import TerminalVisualPace, VisualPace


def recorded_route(*, dip=(3.3, 3.9), slow_pace=13., corner=None, scale=1.):
    times = np.arange(0., 8.05, .1)
    rates = np.where((times[1:] > dip[0]) & (times[1:] <= dip[1]), slow_pace, 20.)
    steps = np.zeros((len(rates), 3))
    turns = np.zeros(len(rates), dtype=bool) if corner is None else times[1:] >= corner
    steps[:, 0] = np.where(turns, rates, 0.)
    steps[:, 2] = np.where(turns, 0., rates)
    trace = np.vstack((np.zeros(3), np.cumsum(steps * np.diff(times)[:, None], axis=0))) * scale
    return SimpleNamespace(source_seconds=times, camera_trace=trace)


@pytest.mark.parametrize('scale', [.03, 1., 18.])
def test_bridges_a_short_dip_and_its_preview_on_a_straight(scale):
    route = recorded_route(scale=scale)
    raw, candidate = VisualPace(route), StraightVisualPace(route)
    middle = round(3.6 * 90000)
    ahead = middle - 45000

    assert candidate.scale == pytest.approx(raw.scale)
    assert candidate.sample(middle) == pytest.approx(raw.sample(middle) + candidate.MAX_PACE_LIFT)
    assert candidate.preview(ahead, 45000) > raw.preview(ahead, 45000)
    assert candidate.sample(2 * 90000) == raw.sample(2 * 90000)
    assert candidate.sample(5 * 90000) == raw.sample(5 * 90000)


@pytest.mark.parametrize('route', [
    recorded_route(corner=3.6),
    recorded_route(corner=4.3),
    recorded_route(dip=(2.8, 5.0)),
    recorded_route(slow_pace=0.),
    recorded_route(dip=(.3, .9)),
    recorded_route(dip=(6.8, 7.4)),
])
def test_keeps_turns_sustained_slowdowns_stops_and_window_edges(route):
    raw, candidate = VisualPace(route), StraightVisualPace(route)

    for ticks in range(0, 8 * 90000 + 1, 4500):
        assert candidate.sample(ticks) == raw.sample(ticks)
        assert candidate.preview(ticks, 45000) == raw.preview(ticks, 45000)


def test_terminal_approach_keeps_its_distance_cap():
    route = recorded_route()
    steps = np.linalg.norm(np.diff(route.camera_trace, axis=0), axis=1)
    arc = np.r_[0., steps.cumsum()]
    raw = TerminalVisualPace(VisualPace(route), arc, np.median(steps))
    candidate = TerminalVisualPace(StraightVisualPace(route), arc, np.median(steps))

    for ticks in range(7 * 90000, 8 * 90000 + 1, 4500):
        progress = np.interp(ticks / 90000., route.source_seconds, arc)
        assert candidate.pace_limit(progress) == raw.pace_limit(progress)
        assert candidate.sample(ticks) == raw.sample(ticks)
        assert candidate.preview(ticks, 45000) == raw.preview(ticks, 45000)

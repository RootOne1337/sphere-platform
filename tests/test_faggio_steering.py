from types import SimpleNamespace

import numpy as np
import pytest

from scripts.pilot.browser_route_lab.faggio_steering import SteeringStabilizer, route_turn_demand


@pytest.mark.parametrize('interval', [.125, .20])
def test_alternating_straight_commands_have_less_authority(interval):
    stabilizer = SteeringStabilizer()
    commands = [.10, -.10] * 8
    filtered = [stabilizer.update(command, timestamp=i * interval, permitted=True)
                for i, command in enumerate(commands)]

    assert sum(map(abs, filtered)) < .5 * sum(map(abs, commands))
    assert all(command * steering >= 0. for command, steering in zip(commands, filtered))


def test_persistent_correction_builds_and_turn_demand_keeps_immediate_authority():
    stabilizer = SteeringStabilizer()
    first = stabilizer.update(.12, timestamp=1., permitted=True)
    settled = [stabilizer.update(.12, timestamp=1. + i / 8., permitted=True) for i in range(1, 9)]
    turning = stabilizer.update(-.38, timestamp=2.125, permitted=True, turn_demand=1.)

    assert 0. < first < .07
    assert .115 < settled[-1] <= .12
    assert turning < -.35
    assert abs(stabilizer.update(-.03, timestamp=2.25, permitted=True)) <= .03
    assert stabilizer.update(0., timestamp=2.375, permitted=True) == 0.


def test_gate_closure_releases_immediately_and_restarts_from_neutral():
    stabilizer = SteeringStabilizer()
    assert stabilizer.update(.6, timestamp=1., permitted=True, turn_demand=1.) > .55
    assert stabilizer.update(.6, timestamp=1.125, permitted=False, turn_demand=1.) == 0.
    restarted = stabilizer.update(-.12, timestamp=1.25, permitted=True)

    assert restarted == pytest.approx(SteeringStabilizer().update(-.12, timestamp=1.25, permitted=True))


def test_late_and_repeated_timestamps_cannot_continue_previous_steering():
    stabilizer = SteeringStabilizer()
    stabilizer.update(.6, timestamp=1., permitted=True, turn_demand=1.)

    assert stabilizer.update(.6, timestamp=1., permitted=True) == 0.
    assert stabilizer.update(.6, timestamp=.9, permitted=True) == 0.
    assert stabilizer.update(.6, timestamp=1., permitted=True) == 0.
    restarted = stabilizer.update(.12, timestamp=1.5, permitted=True)

    assert restarted == pytest.approx(SteeringStabilizer().update(.12, timestamp=1.5, permitted=True))


class Trace:
    np = np

    def __init__(self, *, bend=False, step=1.):
        self.bend = bend
        self.step = step
        self.total = 12. * step

    def _point_at_arc(self, progress):
        if self.bend and progress > 6. * self.step:
            return np.array([progress - 6. * self.step, 0., 6. * self.step])
        return np.array([0., 0., progress])


def test_turn_demand_comes_from_path_bend_or_departure_and_is_scale_free():
    pose = SimpleNamespace(state='localized', progress_units=5., cross_track_units=.1,
                           rotation=(1., 0., 0., 0., 1., 0., 0., 0., 1.))
    assert route_turn_demand(Trace(), pose) == 0.
    assert route_turn_demand(Trace(bend=True), pose) == 1.

    pose.cross_track_units = .875
    assert route_turn_demand(Trace(), pose) == pytest.approx(.5)
    pose.progress_units *= 4.
    pose.cross_track_units *= 4.
    assert route_turn_demand(Trace(step=4.), pose) == pytest.approx(.5)
    pose.state = 'confirming'
    assert route_turn_demand(Trace(step=4., bend=True), pose) == 0.

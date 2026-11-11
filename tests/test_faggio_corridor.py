from types import SimpleNamespace

import numpy as np
import pytest

from scripts.pilot.browser_route_lab.faggio_corridor import adjust_corridor_control


class StraightTrace:
    np = np

    def __init__(self, step=1.):
        self.step = step
        self.total = 12. * step

    @staticmethod
    def _point_at_arc(progress):
        return np.array([0., 0., progress])


def camera(x, *, state='localized', yaw=0., step=1.):
    cosine, sine = np.cos(yaw), np.sin(yaw)
    return SimpleNamespace(
        state=state,
        cross_track_units=abs(x) * step,
        progress_units=5. * step,
        center=(x * step, 0., 5. * step),
        rotation=(cosine, 0., -sine, 0., 1., 0., sine, 0., cosine),
    )


@pytest.mark.parametrize('x, direction', [(-1.5, 1), (1.5, -1)])
def test_off_route_corrects_towards_line_and_suppresses_opposing_preview(x, direction):
    result = adjust_corridor_control(StraightTrace(), camera(x), pursuit=0.,
                                     heading_preview=-.2 * direction, target_pace=12.)

    assert result.steering == pytest.approx(.24 * direction)
    assert result.heading_preview == 0.
    assert result.cross_track_steps == pytest.approx(1.5)
    assert result.target_pace == pytest.approx(7.8)
    assert result.coast_only


def test_rejoin_turn_tapers_when_camera_already_faces_back_toward_line():
    straight = adjust_corridor_control(StraightTrace(), camera(1.), pursuit=0.,
                                       heading_preview=0., target_pace=12.)
    pointed_back = adjust_corridor_control(StraightTrace(), camera(1., yaw=-.35), pursuit=0.,
                                           heading_preview=0., target_pace=12.)

    assert straight.steering < 0.
    assert abs(pointed_back.steering) < abs(straight.steering)
    assert pointed_back.cross_track_steps == pytest.approx(straight.cross_track_steps)


def test_counters_outward_pursuit_before_reaching_a_full_trace_step():
    result = adjust_corridor_control(StraightTrace(), camera(.82, yaw=.13), pursuit=.13,
                                     heading_preview=0., target_pace=12.)

    assert result.steering < 0.
    assert result.correction == pytest.approx(-.24)
    assert 10. < result.target_pace < 12.


def test_keeps_normal_steering_when_already_correcting_toward_trace():
    result = adjust_corridor_control(StraightTrace(), camera(.82), pursuit=-.22,
                                     heading_preview=.02, target_pace=12.)

    assert result.steering == pytest.approx(-.20)
    assert result.target_pace == 12.
    assert not result.coast_only


@pytest.mark.parametrize('pose, pace', [
    (camera(.4), 12.),
    (camera(1.5, state='confirming'), 12.),
    (camera(1.5, yaw=np.pi), 12.),
    (camera(1.5), 0.),
    (camera(1.5), None),
])
def test_nominal_pose_or_unavailable_rejoin_preserves_baseline(pose, pace):
    result = adjust_corridor_control(StraightTrace(), pose, pursuit=.30,
                                     heading_preview=-.12, target_pace=pace)

    assert result.steering == pytest.approx(.18)
    assert result.heading_preview == -.12
    assert result.correction == 0.
    assert result.target_pace == pace
    assert not result.coast_only


def test_corridor_correction_is_independent_of_reconstruction_scale():
    nominal = adjust_corridor_control(StraightTrace(), camera(.9), pursuit=.02,
                                      heading_preview=-.09, target_pace=12.)
    scaled = adjust_corridor_control(StraightTrace(step=5.), camera(.9, step=5.), pursuit=.02,
                                     heading_preview=-.09, target_pace=12.)

    assert nominal.steering == pytest.approx(scaled.steering)
    assert nominal.cross_track_steps == pytest.approx(scaled.cross_track_steps)
    assert nominal.target_pace == pytest.approx(scaled.target_pace)
    assert nominal.coast_only == scaled.coast_only

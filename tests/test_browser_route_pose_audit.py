"""Viewer positions are held-out report evidence and bound to the recorded map."""

import numpy as np
import pytest

from scripts.pilot.browser_route_lab.audit_drive_poses import fit_viewer_alignment, score_window


def test_alignment_uses_held_out_cameras_only_for_scoring():
    arc = np.linspace(0, 4, 15)
    trace = np.column_stack((arc, arc**2, np.cos(arc)))
    expected = np.array([[0., -2., 0.], [2., 0., 0.], [0., 0., 2.]])
    offset = np.array([7., -4., 2.])
    viewer = trace @ expected.T + offset
    viewer[1::3, 0] += 3

    linear, translation, report = fit_viewer_alignment(trace, viewer)

    np.testing.assert_allclose(linear, expected, atol=1e-12)
    np.testing.assert_allclose(translation, offset, atol=1e-12)
    assert report == pytest.approx(dict(fitCameras=10, heldOutCameras=5, p95MapUnits=3., maximumMapUnits=3.))
    with pytest.raises(ValueError, match='degenerate'):
        fit_viewer_alignment(np.column_stack((arc, arc, arc)), viewer)


def test_pose_audit_keeps_localization_when_command_is_stale_but_rejects_wrong_map():
    pose = dict(state='localized', route_id='map', world_revision='world', receiver_sequence=4,
                center=[3, 4, 0], inliers=36)
    row = dict(pose=pose, sequence=4, at=[0, 0], seconds=1., referenceSeconds=2., sourceBrowserMs=10.,
               decisionBrowserMs=260., plan=dict(phase='following', speedAccepted=True))
    binding = dict(id='map', world_revision='world')

    scored, = score_window([row], binding, np.eye(3), np.zeros(3))
    assert scored['errorMapUnits'] == 5
    assert not scored['following']
    row['decisionBrowserMs'] = 259.
    assert score_window([row], binding, np.eye(3), np.zeros(3))[0]['following']
    pose['world_revision'] = 'another'
    with pytest.raises(ValueError, match='recorded map and sequence'):
        score_window([row], binding, np.eye(3), np.zeros(3))

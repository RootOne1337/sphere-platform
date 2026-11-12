from pathlib import Path

import numpy as np
import pytest

from scripts.pilot.browser_route_lab.replay_loss_matrix import (
    frame_path,
    make_localizer,
    merge_neighbor_measurements,
    score_position,
    select_case,
)


def observation(sequence, window=1, *, archived=True):
    return dict(sequence=sequence, seconds=float(sequence), window=window,
                frame=f"frames/{sequence:06d}.jpg" if archived else None)


def test_loss_case_keeps_gaps_and_excludes_frames_from_other_map_windows():
    drive = dict(observations=[observation(1, 0), observation(2), observation(3, archived=False),
                               observation(4), observation(5), observation(6, 2)])
    rows, clipped = select_case(drive, 4, 3, 2)
    assert [row["sequence"] for row in rows] == [2, 3, 4, 5]
    assert rows[1]["frame"] is None
    assert clipped == 2
    with pytest.raises(ValueError, match="Exact incident"):
        select_case(drive, 3, 3, 2)


def test_frame_binding_checks_receiver_sequence(tmp_path: Path):
    frames = tmp_path / "frames"
    frames.mkdir()
    expected = frames / "000042.jpg"
    expected.write_bytes(b"example")
    assert frame_path(tmp_path / "progress.json", observation(42)) == expected
    wrong = dict(observation(42), frame="frames/000043.jpg")
    with pytest.raises(ValueError, match="Unexpected receiver frame path"):
        frame_path(tmp_path / "progress.json", wrong)


def test_neighbor_pool_deduplicates_xyz_and_drops_conflicting_pixels():
    world, pixels = merge_neighbor_measurements([
        ([[0, 1, 2], [2, 1, 0]], [[10, 10], [20, 20]]),
        ([[0, 1, 2], [2, 1, 0], [3, 4, 5]], [[11, 10], [30, 20], [40, 30]]),
    ], np)
    np.testing.assert_equal(world, [[0, 1, 2], [3, 4, 5]])
    np.testing.assert_equal(pixels, [[10.5, 10], [40, 30]])


def test_neighbor_pool_reaches_pnp_and_verifies_the_held_tiles(monkeypatch):
    import cv2 as cv

    from scripts.pilot.browser_route_lab.reference_temporal import ReferenceTemporalLocalizer

    monkeypatch.setattr(ReferenceTemporalLocalizer, '__init__', lambda *_args, **_kwargs: None)
    monkeypatch.setattr(ReferenceTemporalLocalizer, 'close', lambda _localizer: None)
    localizer = make_localizer('pooled-neighbors', {'referenceRefreshSeconds': .8}, None, lambda: 0.)
    localizer.cv, localizer.np = cv, np
    localizer.K = np.array([[500., 0., 480.], [0., 500., 270.], [0., 0., 1.]])
    localizer._allows_verified_center = lambda _center: True
    pixels = np.array([(x, y) for y in range(55, 500, 57) for x in range(100, 900, 79)], dtype=float)
    depths = 4. + np.random.default_rng(16).uniform(0., 4., len(pixels))
    world = ((np.column_stack((pixels, np.ones(len(pixels)))) @ np.linalg.inv(localizer.K).T)
             * depths[:, None])
    localizer.measured = {2: (world[::2], pixels[::2]), 3: (world[1::2], pixels[1::2])}

    [(_, _, evidence)] = localizer._pooled_proposals()

    assert evidence is not None
    pose, (inliers, total, tiles) = evidence
    np.testing.assert_allclose(pose[0], np.zeros(3), atol=1e-5)
    assert inliers == total >= 8 and tiles >= 5


def test_pose_score_uses_flat_rotation_from_policy_pose_and_checks_render_age():
    row = dict(sourceBrowserMs=200, renderCameraAtReceipt=dict(
        renderAtMs=199, position=[1, 3, -2], quaternion=[0, 0, 0, 1]))
    alignment = np.eye(3), np.zeros(3), dict(p95MapUnits=.2)
    rotation = (1, 0, 0, 0, 0, -1, 0, 1, 0)
    assert score_position(row, [1, 2, 3], rotation, alignment, np) == dict(xyError=0., yawErrorDeg=0.)
    row["renderCameraAtReceipt"]["renderAtMs"] = 150
    assert score_position(row, [1, 2, 3], rotation, alignment, np) is None


def test_exact_frame_pose_requires_identity_and_uses_the_same_progress_axis():
    from types import SimpleNamespace

    row = dict(sequence=17, sourceBrowserMs=200.25, timing=dict(frameTimestampUs=200250),
               renderCameraForFrame=dict(renderSequence=17, renderAtMs=200.25, frameTimestampUs=200250,
                                         position=[1, 3, -2], quaternion=[0, 0, 0, 1],
                                         projection=[1, 1, 0, 0]))
    alignment = np.eye(3), np.zeros(3), dict(p95MapUnits=.2)
    rotation = (1, 0, 0, 0, -1, 0, 0, 1, 0)
    tracker = SimpleNamespace(_nearest=lambda point: (0, point[0], 0),
                              cumulative=[0, 10], reference_times=[20, 25])
    score = score_position(row, [2, 2, 3], rotation, alignment, np, tracker)
    assert score == dict(xyError=1., yawErrorDeg=0., sameRenderFrame=True,
                         signedSourceProgressErrorSeconds=.5)
    row["renderCameraForFrame"]["renderSequence"] = 18
    with pytest.raises(ValueError, match="does not belong"):
        score_position(row, [2, 2, 3], rotation, alignment, np, tracker)

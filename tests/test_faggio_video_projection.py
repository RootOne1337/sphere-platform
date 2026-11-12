import cv2 as cv
import numpy as np

from scripts.pilot.browser_route_lab.faggio_video_projection import (
    ReportCameraTrack,
    track_report_points,
)

CAPTURE = dict(sourceWidth=1230, sourceHeight=560, width=960, height=540)


def row(time, *, position=(0, 0, 0), quaternion=(0, 0, 0, 1)):
    timestamp = round(time * 1000)
    return dict(sourceBrowserMs=time, sequence=timestamp, timing=dict(frameTimestampUs=timestamp),
                renderCameraForFrame=dict(renderAtMs=time, frameTimestampUs=timestamp,
                                          renderSequence=timestamp, position=list(position),
                                          quaternion=list(quaternion), projection=[560 / 1230, 1, 0, 0]))


def test_projection_crops_the_actual_camera_viewport_and_breaks_at_invalid_depth():
    track = ReportCameraTrack([row(1)], CAPTURE)
    path = [[0, -10, 0], [0, 10, 0], [5, 10, 2], [0, 0, 0], [0, 20, 0]]

    np.testing.assert_allclose(track.project(1, path), [[480, 270], [615, 216]])


def test_projection_fits_the_actual_camera_viewport_when_recorded_with_bars():
    track = ReportCameraTrack([row(1)], dict(CAPTURE, canvasFraming='fit'))

    np.testing.assert_allclose(track.project(1, [[0, 10, 0], [5, 10, 2]]),
                               [[480, 270], [480 + 240 * 560 / 1230, 270 - 96 * 560 / 1230]])


def test_interpolation_uses_camera_rotation_and_does_not_extrapolate():
    turn = float(np.sqrt(.5))
    track = ReportCameraTrack([row(1), row(101, quaternion=(0, -turn, 0, -turn))], CAPTURE)

    np.testing.assert_allclose(track.project(51, [[-10, 10, 0]]), [[480, 270]])
    assert not len(track.project(0, [[0, 10, 0]]))
    assert not len(track.project(102, [[-10, 0, 0]]))


def test_interpolation_does_not_cross_a_long_gap_or_mismatched_camera_receipt():
    invalid = row(101)
    invalid['renderCameraForFrame']['renderSequence'] += 1
    track = ReportCameraTrack([row(1), invalid, row(151), row(500)], CAPTURE)

    assert track.sample(101) is None
    assert track.sample(80) is None
    assert track.sample(300) is None
    assert track.sample(500) is not None


def test_projection_does_not_reconnect_after_an_offscreen_point():
    track = ReportCameraTrack([row(1)], CAPTURE)
    path = [[-100, 10, 0], [-5, 10, 0], [0, 10, 0], [100, 10, 0], [5, 10, 0]]

    np.testing.assert_allclose(track.project(1, path), [[345, 270], [480, 270]])


def test_report_landmarks_follow_verified_image_translation():
    reference = np.random.default_rng(5).integers(0, 256, (200, 260), dtype=np.uint8)
    reference = cv.GaussianBlur(reference, (5, 5), 0)
    current = cv.warpAffine(reference, np.float32([[1, 0, 3], [0, 1, -2]]), (260, 200))
    points = np.float32([(x, y) for x in (70, 110, 150, 190) for y in (65, 100, 135)])

    np.testing.assert_allclose(track_report_points(reference, current, points), points + [3, -2], atol=.1)
    assert not len(track_report_points(reference, np.zeros_like(reference), points))
    assert not len(track_report_points(reference, current, points[:7]))

import cv2 as cv
import numpy as np
import pytest

from scripts.pilot.route_epipolar_proposals import EpipolarProposals, epipolar_warp, track_warp


def test_warp_rejects_matches_concentrated_in_one_image_region():
    points = np.random.default_rng(17).uniform((408, 211), (425, 226), size=(48, 2)).astype(np.float32)

    assert epipolar_warp(points, points + (6, 3)) is None


def test_warp_measures_the_current_frame_and_excludes_hud():
    rng = np.random.default_rng(17)
    reference = rng.integers(0, 256, (540, 960), dtype=np.uint8)
    points = np.array([(x, y) for x in range(120, 800, 80) for y in range(120, 440, 80)], np.float32)
    shift = (8, -4)
    query = cv.warpAffine(reference, np.float32([[1, 0, shift[0]], [0, 1, shift[1]]]), (960, 540))
    mask = np.full(reference.shape, 255, np.uint8)
    mask[:, :470] = 0
    # Deliberately seed the tracks at the wrong pixels.
    warp = np.float32([[1, 0, 7], [0, 1, -3], [0, 0, 1]])

    kept, measured = track_warp(reference, query, points, warp, mask)

    assert len(kept) == 16
    assert (measured[:, 0] >= 470).all()
    np.testing.assert_allclose(measured, points[kept] + shift, atol=.12)


@pytest.mark.parametrize("exact_local", [False, True])
def test_reference_search_returns_measured_current_pixels(exact_local):
    rng = np.random.default_rng(17)
    reference = cv.GaussianBlur(rng.integers(0, 256, (540, 960), dtype=np.uint8), (5, 5), 1.)
    points = np.array([(x, y) for x in range(230, 775, 56) for y in range(115, 355, 40)], np.float32)
    mask = np.full(reference.shape, 255, np.uint8)
    bank = dict(grays=[reference], mask=mask, offsets=[0, len(points)], pixels=points)
    transform = cv.getRotationMatrix2D((480, 270), 3.0, 1.0)
    query = cv.warpAffine(reference, transform, (960, 540))
    provider = EpipolarProposals(bank, exact_local=exact_local)

    [(rows, pixels)] = list(provider.measure(query))

    assert len(rows) >= 24
    expected = points[rows] @ transform[:, :2].T + transform[:, 2]
    np.testing.assert_allclose(pixels, expected, atol=.5)

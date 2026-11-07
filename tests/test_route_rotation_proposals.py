import cv2 as cv
import numpy as np
import pytest

from scripts.pilot.route_rotation_proposals import RotationProposalBank, THUMBNAIL_SIZE, view_rotation


def test_recovers_two_axis_proposal_with_a_masked_query_overlay():
    rng = np.random.default_rng(10)
    shape = THUMBNAIL_SIZE[::-1]
    reference = cv.GaussianBlur(rng.integers(0, 256, shape, dtype=np.uint8), (5, 5), 0)
    other = cv.GaussianBlur(rng.integers(0, 256, shape, dtype=np.uint8), (5, 5), 0)
    source_mask = np.full(shape, 255, np.uint8)
    query_mask = np.ones(shape, np.bool_)
    query_mask[:, :20] = False
    k = np.array(((40., 0, 47.5), (0, 40., 26.5), (0, 0, 1.)))
    transform = k @ view_rotation(24, -16) @ np.linalg.inv(k)
    query = cv.warpPerspective(reference, transform, THUMBNAIL_SIZE)
    query[~query_mask] = rng.integers(0, 256, (~query_mask).sum(), dtype=np.uint8)
    bank = RotationProposalBank({4: reference, 8: other}, source_mask, query_mask, k)

    score, view, yaw, pitch = bank.rank(query)[0]

    assert (view, yaw, pitch) == (4, 24, -16)
    assert score == pytest.approx(1.0, abs=1e-4)
    assert not bank.rank(np.zeros(shape, np.uint8))


def test_empty_overlap_yields_no_candidate():
    shape = THUMBNAIL_SIZE[::-1]
    reference = np.arange(shape[0] * shape[1], dtype=np.uint8).reshape(shape)
    bank = RotationProposalBank({0: reference}, np.zeros(shape, np.uint8),
                                np.ones(shape, np.bool_), np.eye(3), angles=((0, 0),))

    assert bank.rank(reference) == []

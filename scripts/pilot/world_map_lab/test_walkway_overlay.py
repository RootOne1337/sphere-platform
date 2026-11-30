import numpy as np
import pytest

from scripts.pilot.world_map_lab.build_walkway_overlay import gravel_band, gravel_faces


def test_original_uv_wrap_clips_only_reviewed_columns():
    face = np.array([[0, 0, 0], [2, 0, 0], [0, 2, 0]], dtype=float)
    uv = face[:, :2]
    result = np.array(gravel_faces(face, uv, (0.6, 0.9)))
    assert len(result) > 0
    for triangle in result:
        x = triangle[:, 0]
        repeat = int(np.floor(np.mean(x)))
        assert np.min(x) >= repeat + 0.6 - 1e-6
        assert np.max(x) <= repeat + 0.9 + 1e-6


def test_grass_only_texture_does_not_create_gravel_support():
    grass = np.tile([20, 85, 15], (16, 32, 1))
    assert gravel_band(grass) is None
    grass[:, 16:] = [120, 120, 120]
    assert gravel_band(grass) == pytest.approx((17 / 32, 31 / 32))

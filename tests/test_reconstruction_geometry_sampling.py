"""Viewer sampling does not truncate the separately retained sparse model."""
import json
from types import SimpleNamespace

import numpy as np
import pytest

from scripts.pilot.reconstruct_route import model_geometry


class Point:
    __slots__ = ('index', 'xyz', 'color', 'error')

    def __init__(self, index, override=None):
        self.index = index
        self.xyz = np.asarray([index, 1., 2.], dtype=np.float64)
        self.color = np.asarray([12, 34, 56], dtype=np.uint8)
        self.error = 1.
        if override:
            for key, value in override.items():
                setattr(self, key, value)


class SparsePoints:
    def __init__(self, count, overrides=None):
        self.count = count
        self.overrides = overrides or {}

    def values(self):
        return (Point(index, self.overrides.get(index)) for index in range(self.count))


def fixture(prepared, count, overrides=None):
    (prepared / 'reconstruction-input.json').write_text(json.dumps({
        'images': [], 'source_manifest_sha256': 'a' * 64,
    }), encoding='utf-8')
    points = SparsePoints(count, overrides)
    def no_write(*_args, **_kwargs):
        pytest.fail('viewer geometry must not write or mutate the source sparse model')
    rec = SimpleNamespace(points3D=points, reg_image_ids=lambda:(),
                          num_points3D=lambda:points.count, write=no_write)
    return rec, points


@pytest.mark.parametrize(('count','expected_stride'), [
    (0, 1), (1, 1), (50001, 1), (59999, 1), (60000, 1),
    (60001, 2), (99999, 2), (100000, 2), (120000, 2), (120001, 3),
])
def test_viewer_limit_uses_integer_ceiling_without_reducing_small_maps(tmp_path, count, expected_stride):
    rec, points = fixture(tmp_path, count)
    result = model_geometry(rec, tmp_path)
    expected_indices = list(range(0, count, expected_stride))
    assert [row[0] for row in result['points']] == expected_indices
    assert len(result['points']) <= 60000
    assert all(row[1:] == [1., 2., 12, 34, 56] for row in result['points'])
    assert rec.points3D is points and rec.num_points3D() == count
    assert result['execution_qualified'] is False


def test_sampled_points_still_obey_finite_coordinates_and_error_threshold(tmp_path):
    overrides = {
        0: {'xyz': np.asarray([float('nan'), 1., 2.])},
        2: {'xyz': np.asarray([float('inf'), 1., 2.])},
        4: {'error': 4.01},
        6: {'error': float('nan')},
        8: {'error': 4.0},
        # This bad point is outside the deterministic sample.
        9: {'xyz': np.asarray([float('nan'), 1., 2.])},
    }
    rec, points = fixture(tmp_path, 60001, overrides)
    first = model_geometry(rec, tmp_path)
    second = model_geometry(rec, tmp_path)
    assert first == second
    indices = [row[0] for row in first['points']]
    assert indices == list(range(8, 60001, 2))
    assert len(indices) == 29997 and 8 in indices
    assert rec.points3D is points and rec.num_points3D() == 60001

import numpy as np
import pytest

from scripts.pilot import black_russia_capture as sensor


def test_yaw_needs_a_consistent_shift():
    rng = np.random.default_rng(16)
    points = rng.uniform(100, 300, (180, 2))
    features = rng.integers(0, 256, (180, 32), dtype=np.uint8)
    other = points.copy()
    scale = (points[:, 1] - 170.5) * np.sin(-0.06) + np.cos(-0.06) * 203.5
    other[:, 0] = np.tan(sensor.bearing(points) + np.radians(26)) * scale + 319.6
    other[0:30, 0] += 500
    assert sensor.turn((points, features), (other, features)) == pytest.approx(26)
    assert sensor.turn((points, features), (other, features ^ 67)) is None


def test_missing_blank_and_static(tmp_path):
    with pytest.raises(ValueError, match="missing_local_clip"):
        sensor.extract(tmp_path / "absent.mp4")
    with pytest.raises(ValueError, match="wrong_resolution"):
        sensor.select([np.zeros((360, 640, 3), dtype=np.uint8)])
    array = np.zeros((1080, 1920, 3), dtype=np.uint8)
    with pytest.raises(ValueError, match="incomplete"):
        sensor.select([array] * 3)
    still = np.random.default_rng(8).integers(0, 256, array.shape, dtype=np.uint8)
    with pytest.raises(ValueError, match="incomplete"):
        sensor.select([still] * 4)


def test_one_pass_budget(monkeypatch):
    static = np.random.default_rng(12).integers(0, 256, (1080, 1920, 3), dtype=np.uint8)
    monkeypatch.setattr(sensor, "turn", lambda a, b: 22)
    result = sensor.select([static] * 48)
    assert result.views == 9 and result.span == 352 and result.ring.descriptors.shape[1] == 32


def test_bad_names_and_bank_size(tmp_path):
    with pytest.raises(ValueError, match="invalid_reference_name"):
        sensor.main(["clip.mp4", "--save", "with space.npz"])
    with pytest.raises(ValueError, match="invalid_reference_bank"):
        sensor.references(tmp_path)
    for i in range(13):
        (tmp_path / f"{i}.npz").touch()
    with pytest.raises(ValueError, match="invalid_reference_bank"):
        sensor.references(tmp_path)

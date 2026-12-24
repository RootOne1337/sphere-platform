import cv2
import numpy as np
import pytest

from scripts.pilot.black_russia_views import (
    Ring,
    Support,
    choose,
    compare,
    describe_frame,
    identify,
)


def ring(seed=12, n=96):
    desc = np.random.default_rng(seed).integers(0, 256, (n, 32), dtype=np.uint8)
    rays = np.column_stack(
        ((np.arange(n) * 11) % 360, np.arange(n) % 40 - 20, np.arange(n) % 8)
    ).astype("f")
    return Ring(desc, rays)


def test_seam_and_competing_locations():
    ref = ring()
    query = ring()
    query.rays[:, 0] = (query.rays[:, 0] + 359.8) % 360
    assert compare(query, ref).inliers == 96
    other = ring(9)
    assert identify(query, {"place": ref, "other": other}).place == "place"
    assert identify(query, {"distant": other}).place is None
    assert identify(query, {}).place is None
    decision = identify(query, {"first": ref, "second": ref})
    assert decision.place is None and decision.reason == "ambiguous_place"


def test_repeated_building_or_frame_is_not_enough():
    for idx in (0, 2):
        probe = ring()
        probe.rays[:, idx] = 0
        assert identify(probe, {"same": probe}).place is None
    ref = ring()
    probe = Ring(np.repeat(ref.descriptors[:1], 96, axis=0), ref.rays)
    assert compare(probe, ref).pairs == 1
    assert compare(ref, probe).pairs == 0
    assert not compare(ring(n=8), ref).enough


def test_reject_wrong_pitch_or_close_second():
    query = ring()
    query.rays[:, 1] += 10
    assert not compare(query, ring()).enough
    high = Support(70, 54, 4, 4, 14)
    second = Support(80, 29, 5, 4, 22)
    assert choose({"a": high, "b": second}).place is None
    assert choose({"a": high}).place == "a"


def test_archive_has_no_images(tmp_path):
    path = tmp_path / "ref.npz"
    ref = ring()
    ref.save(path)
    restored = Ring.load(path)
    np.testing.assert_array_equal(restored.descriptors, ref.descriptors)
    np.testing.assert_array_equal(restored.rays, ref.rays)
    with pytest.raises(FileExistsError):
        ref.save(path)
    wrong = tmp_path / "wrong.npz"
    np.savez(wrong, orb=ref.descriptors, rays=ref.rays, other=ref.rays)
    with pytest.raises(ValueError):
        Ring.load(wrong)
    ref.rays[4, 0] = np.nan
    with pytest.raises(ValueError):
        Ring(ref.descriptors, ref.rays)


def test_blank_and_wrong_resolution():
    det = cv2.ORB_create(1000)
    gray = np.zeros((1080, 1920), dtype=np.uint8)
    assert describe_frame(det, gray, 0, 0) is None
    with pytest.raises(ValueError):
        describe_frame(det, gray[::2], 0, 0)
    with pytest.raises(ValueError):
        describe_frame(det, gray, 0, 0, focal=120)

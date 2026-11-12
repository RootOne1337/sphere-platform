"""The lab midpoint sidecar is bound to source frames and native observations."""

import hashlib
import json
from types import SimpleNamespace

import numpy as np
import pytest

from scripts.pilot.browser_route_lab.reference_midpoints import SCHEMA, ReferenceMidpoints


def sha(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def midpoint_artifact(tmp_path):
    frames = [{'sha256': sha(bytes([at])), 'relative_ticks_90k': 3750 * at} for at in range(21)]
    source = SimpleNamespace(frames=frames, originals={'manifest.json': b'sealed source'})
    native_data = dict(xyz=np.arange(288, dtype=np.float64).reshape(-1, 3),
                       native_ids=np.arange(96, dtype=np.uint64),
                       offsets=np.array([0, 32, 64, 96], dtype=np.int64), mask=np.full((540, 960), 255, np.uint8))
    native = SimpleNamespace(_lease=SimpleNamespace(arrays=native_data), source_frame_indices=(0, 10, 20),
                             source_geometry_sha256=sha(b'geometry'))
    gray = np.zeros((540, 960), np.uint8)
    pixels = np.column_stack((np.arange(60) + 40, np.full(60, 65))).astype(np.float32)
    arrays = dict(grays=gray[None], offsets=np.array([0, 60], np.int64), nativeCacheRows=np.arange(60, dtype=np.int64),
                  pixels=pixels, nativeIds=native_data['native_ids'][:60].copy())
    view = dict(sourceIndex=5, parentIndices=[0, 1], sourceSeconds=frames[5]['relative_ticks_90k'] / 90000,
                sourceAccessUnitSha256=frames[5]['sha256'], sourceGraySha256=sha(gray.tobytes()),
                inliers=60, trainInliers=36, heldoutInliers=24, heldoutCount=30, heldoutMedianErrorPx=.8)
    capture_sha, route_sha = sha(b'parent capture'), sha(b'native route')
    receipt = dict(schema=SCHEMA, nativeRouteSha256=route_sha, sourceCaptureSha256=capture_sha,
                   sourceWindowManifestSha256=sha(b'sealed source'), sourceGeometrySha256=native.source_geometry_sha256,
                   views=[view])

    def seal_and_load(**overrides):
        sidecar = tmp_path / 'midpoints.npz'
        np.savez_compressed(sidecar, **arrays)
        receipt['sidecarSha256'] = sha(sidecar.read_bytes())
        raw = json.dumps(receipt).encode()
        (tmp_path / 'receipt.json').write_bytes(raw)
        arguments = dict(source_capture_sha256=capture_sha, native_route_sha256=route_sha, source=source, native=native)
        arguments.update(overrides)
        return ReferenceMidpoints.load(tmp_path, sha(raw), **arguments)

    return seal_and_load, arrays, view


def test_midpoint_keeps_verified_native_xyz_and_selects_only_nearby_source_time(midpoint_artifact):
    load, _, view = midpoint_artifact
    bank = load()
    assert bank.source_indices == (5,) and bank.candidate(view['sourceSeconds']) == 0
    assert bank.candidate(view['sourceSeconds'] + .51) is None
    xyz = bank._image_lookup._cache.arrays['xyz']
    np.testing.assert_array_equal(xyz, np.arange(180).reshape(60, 3))
    assert not xyz.flags.writeable
    with pytest.raises(ValueError, match='another source or map'):
        load(native_route_sha256=sha(b'separate map'))


@pytest.mark.parametrize(('mutation', 'reason'), [
    ('source_bytes', 'do not match the source'),
    ('wrong_parent_rows', 'unrelated measurements'),
    ('duplicate_pixel', 'duplicate or unrelated'),
    ('wrong_native_id', 'do not match the native map'),
])
def test_midpoint_rejects_resealed_inconsistent_measurements(midpoint_artifact, mutation, reason):
    load, arrays, view = midpoint_artifact
    if mutation == 'source_bytes':
        view['sourceAccessUnitSha256'] = sha(b'different source')
    elif mutation == 'wrong_parent_rows':
        arrays['nativeCacheRows'][-1] = arrays['nativeIds'][-1] = 65
    elif mutation == 'duplicate_pixel':
        arrays['pixels'][-1] = arrays['pixels'][0]
    else:
        arrays['nativeIds'][0] = 7
    with pytest.raises(ValueError, match=reason):
        load()


@pytest.mark.parametrize('preserve', [False, True])
def test_midpoint_merge_keeps_old_support_and_deduplicates_world_and_pixels(midpoint_artifact, preserve):
    load, _, _ = midpoint_artifact
    bank = load()
    center, axes = np.zeros(3), np.eye(3)
    old_world = np.arange(96).reshape(32, 3)
    old_pixels = np.column_stack((np.arange(32) + 50, np.full(32, 70))).astype(float)
    extra_world = np.arange(96, 156).reshape(20, 3)
    extra_pixels = np.column_stack((np.arange(20) + 500, np.full(20, 100))).astype(float)
    extra_world[0] = old_world[0]
    extra_pixels[1] = old_pixels[1]
    flow = center, axes, len(old_world), .5, np.arange(len(old_world)), old_pixels
    midpoint = center.copy(), axes.copy(), len(extra_world), .5, np.ones(len(extra_world), bool)

    def verify(world, pixels):
        np.testing.assert_array_equal(world, np.vstack((old_world, extra_world[2:])))
        np.testing.assert_array_equal(pixels, np.vstack((old_pixels, extra_pixels[2:])))
        keep = np.ones(len(world), bool)
        if not preserve:
            keep[:9] = False
        return center, axes, int(keep.sum()), .5, keep

    owner = SimpleNamespace(xyz=old_world, _verified_current=[(midpoint, extra_world, extra_pixels)],
                            _verify_correspondences=verify)
    merged = bank.merge(owner, flow, midpoint)
    if preserve:
        assert merged[2] == 50
    else:
        assert merged is None

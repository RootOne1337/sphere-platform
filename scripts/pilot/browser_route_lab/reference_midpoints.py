"""Source-bound supplementary reference images for the isolated browser lab."""

import hashlib
import io
import json
import math
import zipfile
from dataclasses import dataclass
from types import SimpleNamespace

import numpy as np

from motor_worker.route_localization import SIZE, RouteLocalizer, trace_step_scale
from scripts.pilot.browser_route_lab.reference_seeded_refresh import _measure_partition
from scripts.pilot.check_route_coarse_retrieval import evaluate_reference

SCHEMA = 'sphere-lab-reference-midpoints-v1'
MAX_VIEWS = 24
MAX_POINTS_PER_VIEW = 512
MAX_BANK_BYTES = 14 * 1024 * 1024
ARRAY_NAMES = {'grays', 'offsets', 'nativeCacheRows', 'pixels', 'nativeIds'}


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _read(path, limit):
    with path.open('rb') as stream:
        data = stream.read(limit + 1)
    if not 0 < len(data) <= limit:
        raise ValueError('Reference midpoint file size outside the lab limit')
    return data


def _read_arrays(payload):
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        entries = archive.infolist()
        if (len(entries) != len(ARRAY_NAMES)
                or {item.filename for item in entries} != {name + '.npy' for name in ARRAY_NAMES}
                or sum(item.file_size for item in entries) > MAX_BANK_BYTES):
            raise ValueError('Invalid reference midpoint array archive')
    with np.load(io.BytesIO(payload), allow_pickle=False) as arrays:
        return {name: arrays[name] for name in ARRAY_NAMES}


def _validate_view(view, source, native, gray, count):
    index, parents = view.get('sourceIndex'), view.get('parentIndices')
    if (type(index) is not int or not 0 <= index < len(source.frames)
            or type(parents) is not list or len(parents) != 2
            or any(type(parent) is not int for parent in parents)
            or not 0 <= parents[0] < parents[1] < len(native.source_frame_indices)
            or parents[1] != parents[0] + 1
            or not native.source_frame_indices[parents[0]] < index < native.source_frame_indices[parents[1]]):
        raise ValueError('Reference midpoint is outside its measured parent frames')
    frame = source.frames[index]
    seconds = frame['relative_ticks_90k'] / 90000
    inlier_fields = ('inliers', 'trainInliers', 'heldoutInliers', 'heldoutCount')
    if (view.get('sourceSeconds') != seconds or view.get('sourceAccessUnitSha256') != frame['sha256']
            or view.get('sourceGraySha256') != _sha(gray.tobytes())
            or any(type(view.get(key)) is not int for key in inlier_fields)
            or view['inliers'] != count or not 24 <= view['trainInliers'] <= count
            or not 20 <= view['heldoutInliers'] <= min(count, view['heldoutCount'])
            or 2 * view['heldoutInliers'] < view['heldoutCount']
            or type(view.get('heldoutMedianErrorPx')) not in (int, float)
            or not 0 <= view['heldoutMedianErrorPx'] <= 2.):
        raise ValueError('Reference midpoint measurements do not match the source')
    return index, seconds, parents


@dataclass(frozen=True)
class ReferenceMidpoints:
    source_indices: tuple[int, ...]
    seconds: tuple[float, ...]
    sidecar_sha256: str
    _image_lookup: SimpleNamespace

    @classmethod
    def load(cls, directory, sha256, *, source_capture_sha256, native_route_sha256, source, native):
        raw = _read(directory / 'receipt.json', 64 * 1024)
        if _sha(raw) != sha256:
            raise ValueError('Reference midpoint receipt hash mismatch')
        receipt = json.loads(raw)
        expected = dict(schema=SCHEMA, nativeRouteSha256=native_route_sha256,
                        sourceCaptureSha256=source_capture_sha256,
                        sourceWindowManifestSha256=_sha(source.originals['manifest.json']),
                        sourceGeometrySha256=native.source_geometry_sha256)
        if type(receipt) is not dict or any(receipt.get(key) != value for key, value in expected.items()):
            raise ValueError('Reference midpoint receipt belongs to another source or map')
        payload = _read(directory / 'midpoints.npz', MAX_BANK_BYTES)
        digest = _sha(payload)
        if digest != receipt.get('sidecarSha256'):
            raise ValueError('Reference midpoint array hash mismatch')
        views = receipt.get('views')
        if (type(views) is not list or not 1 <= len(views) <= MAX_VIEWS
                or any(type(view) is not dict for view in views)):
            raise ValueError('Invalid reference midpoint view list')
        bank = _read_arrays(payload)
        grays, offsets, rows, pixels, ids = (bank[key] for key in
                                            ('grays', 'offsets', 'nativeCacheRows', 'pixels', 'nativeIds'))
        width, height = SIZE
        if (grays.dtype != np.uint8 or grays.shape != (len(views), height, width)
                or offsets.dtype != np.int64 or offsets.shape != (len(views) + 1,)
                or offsets[0] != 0 or rows.dtype != np.int64 or rows.ndim != 1 or offsets[-1] != len(rows)
                or len(rows) > len(views) * MAX_POINTS_PER_VIEW
                or (offsets < 0).any() or (offsets > len(rows)).any()
                or not ((24 <= np.diff(offsets)) & (np.diff(offsets) <= MAX_POINTS_PER_VIEW)).all()
                or pixels.dtype != np.float32 or pixels.shape != (len(rows), 2)
                or ids.dtype != np.uint64 or ids.shape != rows.shape
                or not np.isfinite(pixels).all() or (pixels < 0).any() or (pixels >= [width, height]).any()):
            raise ValueError('Invalid reference midpoint array geometry')
        native_data = native._lease.arrays
        if ((rows < 0).any() or (rows >= len(native_data['xyz'])).any()
                or not np.array_equal(native_data['native_ids'][rows], ids)):
            raise ValueError('Reference midpoint landmarks do not match the native map')
        xy = np.minimum(np.rint(pixels).astype(int), [width - 1, height - 1])
        mask = native_data['mask']
        if (mask[xy[:, 1], xy[:, 0]] == 0).any():
            raise ValueError('Reference midpoint landmark is outside the native image mask')
        indices, times = [], []
        for at, view in enumerate(views):
            first, last = offsets[at:at + 2]
            index, seconds, parents = _validate_view(view, source, native, grays[at], last - first)
            lo, hi = native_data['offsets'][[parents[0], parents[1] + 1]]
            if (indices and (index <= indices[-1] or seconds <= times[-1])
                    or ((rows[first:last] < lo) | (rows[first:last] >= hi)).any()
                    or len(np.unique(ids[first:last])) != last - first
                    or len(np.unique(xy[first:last], axis=0)) != last - first):
                raise ValueError('Reference midpoint has duplicate or unrelated measurements')
            indices.append(index)
            times.append(seconds)
        measured = dict(grays=grays, offsets=offsets, xyz=native_data['xyz'][rows], pixels=pixels)
        for values in measured.values():
            values.setflags(write=False)
        lookup = SimpleNamespace(_cache=SimpleNamespace(arrays=measured), mask=mask)
        return cls(tuple(indices), tuple(times), digest, lookup)

    def candidate(self, seconds):
        index = min(range(len(self.seconds)), key=lambda at: abs(self.seconds[at] - seconds))
        return index if abs(self.seconds[index] - seconds) <= .5 else None

    def measure(self, owner, gray, index):
        """Fit current pixels, including a disjoint image-space holdout."""
        verifier = SimpleNamespace(cv=owner.cv, np=owner.np, K=owner.K, last_diagnostic={},
                                   _record_geometry_rejection=lambda _: None)

        def verify(world, pixels):
            proof = _measure_partition(owner, verifier, world, pixels)
            if proof is None:
                return None
            solved = RouteLocalizer._verify_correspondences(verifier, world, pixels)
            if (solved is None or solved[2] < 24
                    or np.linalg.norm(solved[0] - proof[0][0]) > .75 * trace_step_scale(owner.lengths)
                    or np.trace(solved[1] @ proof[0][1].T) < 1 + 2 * math.cos(math.radians(8))):
                return None
            accepted = owner._verify_correspondences(world, pixels)
            return None if accepted is None else (accepted, proof[1])

        return evaluate_reference(self._image_lookup, gray, index, verify=verify)

    def merge(self, owner, flow, midpoint):
        """Add different 3D points on new image pixels while retaining established support."""
        measured = next(((world, pixels) for pose, world, pixels in owner._verified_current
                         if pose[0] is midpoint[0] and pose[1] is midpoint[1]), None)
        if measured is None:
            return None
        old_world, old_pixels = owner.xyz[flow[4]], flow[5]
        seen_world = set(map(tuple, old_world))
        seen_pixels = set(map(tuple, np.rint(old_pixels).astype(int)))
        new_world, new_pixels = measured
        keep = []
        for index, (world, pixel) in enumerate(zip(new_world, np.rint(new_pixels).astype(int), strict=True)):
            world_key, pixel_key = tuple(world), tuple(pixel)
            if world_key not in seen_world and pixel_key not in seen_pixels:
                seen_world.add(world_key)
                seen_pixels.add(pixel_key)
                keep.append(index)
        if len(keep) < 12:
            return None
        solved = owner._verify_correspondences(np.vstack((old_world, new_world[keep])),
                                                np.vstack((old_pixels, new_pixels[keep])))
        if (solved is None or solved[2] <= flow[2] or solved[4][:len(old_world)].sum() < .75 * len(old_world)
                or solved[4][len(old_world):].sum() < 12):
            return None
        return solved

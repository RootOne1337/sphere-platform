"""Recover a panoramic sweep from measured image rotations; ignore commanded turn amounts."""

import math

import cv2
import numpy as np


def rays(points, focal):
    r = np.column_stack(
        ((points[:, 0] - 320) / focal, (points[:, 1] - 180) / focal, np.ones(len(points)))
    )
    return r / np.linalg.norm(r, axis=1)[:, None]


def rotation(a, b):
    u, _, vt = np.linalg.svd(a.T @ b)
    d = np.linalg.det(u @ vt)
    return (u * np.array([1, 1, d])) @ vt


def pair(a, b, matcher, focal):
    px, desc = a
    qx, qd = b
    if desc is None or qd is None or min(len(desc), len(qd)) < 10:
        return None
    matches = matcher.knnMatch(desc, qd, k=2)
    reverse = {m.queryIdx: m.trainIdx for m in matcher.match(qd, desc)}
    good = [
        m
        for m, n in matches
        if m.distance < 0.8 * n.distance and reverse.get(m.trainIdx) == m.queryIdx
    ]
    if len(good) < 10:
        return None
    aa = rays(px[[m.queryIdx for m in good]], focal)
    bb = rays(qx[[m.trainIdx for m in good]], focal)
    # R maps coordinates in camera b into coordinates in camera a.
    rng = np.random.default_rng(14091)
    best = None
    count = 0
    for _ in range(60):
        ids = rng.choice(len(aa), 3, replace=False)
        R = rotation(aa[ids], bb[ids])
        ok = np.einsum("ij,ij->i", aa, bb @ R.T) > math.cos(0.011)
        if ok.sum() > count:
            count = int(ok.sum())
            best = ok
    if count < 10 or count < len(good) * 0.30:
        return None
    R = rotation(aa[best], bb[best])
    ok = np.einsum("ij,ij->i", aa, bb @ R.T) > math.cos(0.008)
    if (
        ok.sum() < 10
        or np.ptp(px[[m.queryIdx for i, m in enumerate(good) if ok[i]]], axis=0).min() < 25
    ):
        return None
    return rotation(aa[ok], bb[ok]), int(ok.sum())


def canonicalize(frames, focal=201.0):
    images, info, _ = _rectify(frames, focal, partial=False)
    return images, info


def observed_views(frames, focal=201.0, *, reconnect=False):
    """Return only measured pixels and their support for masked map retrieval."""
    return _rectify(frames, focal, partial=True, reconnect=reconnect)


def _rectify(frames, focal, *, partial, reconnect=False):
    if len(frames) < 4:
        raise ValueError("insufficient_sweep")
    if not (math.isfinite(focal) and 80 <= focal <= 1200):
        raise ValueError("invalid_focal")
    if any(
        f.dtype != np.uint8 or f.ndim != 3 or f.shape[2] != 3 or f.shape[0] * 16 != f.shape[1] * 9
        for f in frames
    ):
        raise ValueError("invalid_survey_frame")
    detector = cv2.SIFT_create(nfeatures=900, contrastThreshold=0.015)
    matcher = cv2.BFMatcher(cv2.NORM_L2)
    imgs = [cv2.resize(f, (640, 360), interpolation=cv2.INTER_AREA) for f in frames]
    features = []
    for f in imgs:
        keys, desc = detector.detectAndCompute(cv2.cvtColor(f, cv2.COLOR_RGB2GRAY), None)
        features.append((np.array([k.pt for k in keys], np.float32).reshape(-1, 2), desc))
    local_features = {}
    repaired_pairs = []
    selection_features = {}

    def measured_pair(a, b):
        ordinary = pair(features[a], features[b], matcher, focal)
        if ordinary is not None:
            return ordinary
        # Reproduce the track selector's feature scale before changing photometry.
        # Quantized night video can lose an entire valid edge at the higher threshold.
        selector = cv2.SIFT_create(nfeatures=1050, contrastThreshold=.009)
        for idx in (a, b):
            if idx not in selection_features:
                keys, desc = selector.detectAndCompute(cv2.cvtColor(imgs[idx], cv2.COLOR_RGB2GRAY), None)
                selection_features[idx] = (np.array([k.pt for k in keys]).reshape(-1, 2), desc)
        linked = pair(selection_features[a], selection_features[b], matcher, focal)
        if linked is not None:
            repaired_pairs.append([a, b, linked[1]])
            return linked
        # Apply local contrast only to establish a rotation. All four returned
        # perspective images still sample the original RGB observations.
        detail = cv2.SIFT_create(nfeatures=2200, contrastThreshold=0.007)
        equalize = cv2.createCLAHE(2.5, (8, 8))
        for idx in (a, b):
            if idx not in local_features:
                normalized = equalize.apply(cv2.cvtColor(imgs[idx], cv2.COLOR_RGB2GRAY))
                keys, desc = detail.detectAndCompute(normalized, None)
                pixels = np.asarray([k.pt for k in keys], np.float32).reshape(-1, 2)
                local_features[idx] = (pixels, desc)
        alternative = pair(local_features[a], local_features[b], matcher, focal)
        if alternative is not None:
            repaired_pairs.append([a, b, alternative[1]])
        return alternative
    source_ids = list(range(len(imgs)))
    measured = {}
    def edge(a, b):
        key = (min(a,b), max(a,b))
        if key not in measured:
            measured[key] = measured_pair(*key)
        hit = measured[key]
        if hit is None or a < b:
            return hit
        return hit[0].T, hit[1]

    transforms = {}
    if reconnect:
        # A dropped or textureless view can break a chain even after a full turn.
        # Bridge gaps with measured overlap, retaining only the current view's component.
        graph = [[] for _ in imgs]
        def link(a, b):
            if a == b:
                return
            hit = edge(a, b)
            if hit is not None:
                R, count = hit
                graph[a].append((b, R, count))
                graph[b].append((a, R.T, count))
        def connected():
            end = len(imgs)-1
            transforms.clear()
            transforms[end] = np.eye(3)
            queue = [end]
            for a in queue:
                for b, R, _ in sorted(graph[a], key=lambda v: -v[2]):
                    pred = transforms[a] @ R
                    if b in transforms:
                        if np.linalg.norm(cv2.Rodrigues(transforms[b].T @ pred)[0]) > .055:
                            raise ValueError("inconsistent_sweep_cycle")
                    else:
                        transforms[b] = pred
                        queue.append(b)
        for i in range(len(imgs)-1):
            link(i, i+1)
        link(len(imgs)-1, 0)
        connected()
        if len(transforms) < len(imgs):
            for i in range(len(imgs)-2):
                link(i, i+2)
            connected()
        source_ids = sorted(transforms)
        if len(source_ids) < 4:
            raise ValueError("insufficient_connected_views")
        imgs = [imgs[i] for i in source_ids]
    poses = [np.eye(3)]
    counts = []
    increments = []
    for i in range(1, len(imgs)):
        a, b = source_ids[i-1:i+1]
        delta = edge(a, b)
        if delta is None and reconnect:
            delta = transforms[a].T @ transforms[b], 0
        if delta is None:
            raise ValueError("insufficient_rotation_matches")
        R, n = delta
        vec = cv2.Rodrigues(R)[0].ravel()
        if np.linalg.norm(vec) > 0.045:
            increments.append(poses[-1] @ vec)
        poses.append(poses[-1] @ R)
        counts.append(n)
    if len(increments) < 3:
        raise ValueError("stationary_camera")
    closure = None
    if np.linalg.norm(cv2.Rodrigues(poses[-1])[0]) < math.radians(45):
        closing = edge(source_ids[0], source_ids[-1])
        if closing is None:
            raise ValueError("sweep_closure_unverified")
        residual = cv2.Rodrigues(closing[0] @ poses[-1].T)[0]
        closure = math.degrees(np.linalg.norm(residual))
        if closure > 3.0:
            raise ValueError("inconsistent_sweep_closure")
        poses = [
            cv2.Rodrigues(residual * (i / (len(poses) - 1)))[0] @ R for i, R in enumerate(poses)
        ]
    raw = np.asarray(increments)
    _, _, vt = np.linalg.svd(raw, full_matrices=False)
    axis = vt[0] if vt[0, 1] < 0 else -vt[0]
    if -axis[1] < 0.8 or abs(axis[0]) > 0.13:
        raise ValueError("rotation_axis_unconfirmed")
    # Pitch may oscillate as the camera pans. With a level camera each
    # right-vector remains perpendicular to the same world vertical.
    right = np.array([pose[:, 0] for pose in poses])
    _, singular, normal = np.linalg.svd(right, full_matrices=False)
    vertical = normal[-1]
    if vertical @ axis < 0:
        vertical = -vertical
    if (
        singular[1] > 0.45 * singular[0]
        and np.max(abs(right @ vertical)) < math.sin(math.radians(2))
        and vertical @ axis > math.cos(math.radians(6))
    ):
        axis = vertical
    pitch = math.asin(float(np.clip(axis[2], -1, 1)))
    flat = np.array([0.0, 0.0, 1.0]) - axis * axis[2]
    flat /= np.linalg.norm(flat)
    cross = np.cross(axis, flat)
    headings = np.array([math.atan2(R[:, 2] @ cross, R[:, 2] @ flat) for R in poses])
    circular = np.sort(headings % (2 * math.pi))
    gap = float(np.diff(np.r_[circular, circular[0] + 2 * math.pi]).max())
    if gap > math.radians(99) and not partial:
        raise ValueError("angular_coverage_incomplete")
    if partial and 2 * math.pi - gap < math.radians(55):
        raise ValueError("insufficient_observed_rotation")
    yy, xx = np.indices((360, 640), dtype=np.float32)
    pixels = np.stack(((xx - 320) / focal, (yy - 180) / focal, np.ones_like(xx)), -1)
    output = []
    masks = []
    for yaw in np.arange(4) * math.pi / 2:
        virtual = cv2.Rodrigues(axis * yaw)[0].astype(np.float32)
        canvas = np.zeros((360, 640, 3), np.uint8)
        confidence = np.full((360, 640), -np.inf, np.float32)
        for img, R in zip(imgs, poses):
            dr = pixels @ (virtual.T @ R.astype(np.float32))
            z = dr[:, :, 2]
            sx = 320 + focal * dr[:, :, 0] / np.maximum(z, 0.001)
            sy = 180 + focal * dr[:, :, 1] / np.maximum(z, 0.001)
            weight = np.minimum(np.minimum(sx, 639 - sx), np.minimum(sy, 359 - sy))
            update = (weight > confidence) & (z > 0.2) & (weight >= 0)
            if update.any():
                sampled = cv2.remap(img, sx, sy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
                canvas[update] = sampled[update]
                confidence[update] = weight[update]
        # Temporal exposure and interpolation can leave narrow unsupported borders.
        if not partial and np.isfinite(confidence[32:-32, 50:-50]).mean() < 0.93:
            raise ValueError("incomplete_perspective")
        output.append(canvas)
        if partial:
            masks.append(np.isfinite(confidence))
    return output, dict(
        sourceIds=source_ids,
        matches=counts,
        localContrastPairs=repaired_pairs,
        relativeDeg=np.degrees(headings).tolist(),
        maxGapDeg=math.degrees(gap),
        closureErrorDeg=closure,
        pitch=pitch,
        lastHeading=float(headings[-1]),
    ), masks

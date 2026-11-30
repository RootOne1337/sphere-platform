"""Recognize enclosed views and search dense map stations with comparable visible geometry."""

import math
import cv2
import numpy as np


def enclosure(images, masks):
    # Sky evidence must cover contiguous smooth pixels at the upper border.
    fractions = []
    for img, m in zip(images, masks, strict=True):
        if m[:75].mean() < 0.65:
            continue
        crop = img[:90].astype("f")
        mean = cv2.blur(crop, (11, 11))
        var = np.maximum(0, cv2.blur(crop * crop, (11, 11)) - mean * mean).mean(2)
        smooth = ((var < 7) & m[:90]).astype("uint8")
        n, labels, stats, _ = cv2.connectedComponentsWithStats(smooth)
        border = set(labels[:8].ravel()) - {0}
        fractions.append(max((stats[i, cv2.CC_STAT_AREA] for i in border), default=0) / smooth.size)
    return len(fractions) >= 3 and np.percentile(fractions, 75) < 0.21, fractions


def samples(images, masks, pitch, depths):
    az, el = np.meshgrid(np.arange(72) * math.tau / 72, np.linspace(0.78, -0.90, 12)[1:11])
    rgb = np.zeros((*az.shape, 3), "f")
    inv = np.zeros_like(az, dtype="f")
    keep = np.zeros_like(inv, bool)
    estimates = []
    for i, (im, m) in enumerate(zip(images, masks, strict=True)):
        if m.mean() < 0.08:
            continue
        dep = depths[len(estimates)]
        rel = (az - i * math.pi / 2 + math.pi) % math.tau - math.pi
        fwd = np.cos(el) * np.cos(rel)
        z = fwd * np.cos(pitch) + np.sin(el) * np.sin(pitch)
        x = (320 - 201 * np.cos(el) * np.sin(rel) / np.maximum(0.01, z)).astype("f")
        y = (
            180 + 201 * (fwd * np.sin(pitch) - np.sin(el) * np.cos(pitch)) / np.maximum(0.01, z)
        ).astype("f")
        visible = (abs(rel) < 0.95) & (y > 8) & (y < 352) & (x > 6) & (x < 634)
        visible &= cv2.remap(m.astype("uint8"), x, y, cv2.INTER_NEAREST) > 0
        raw = cv2.remap(dep, ((x + 0.5) / 4 - 0.5), ((y + 0.5) / 4 - 0.5), cv2.INTER_LINEAR)
        chosen = visible & (rel >= -math.pi / 4) & (rel < math.pi / 4)
        ground = visible & (el < -0.24)
        a = raw[ground]
        b = (-np.sin(el) / np.maximum(z, 0.01))[ground]
        if len(a) < 10:
            estimates.append(None)
            continue
        # Fit inverse camera depth to the perspective ground plane, allowing
        # some lower-image rays to land on the facade rather than the pavement.
        rng = np.random.default_rng(311)
        pairs = rng.integers(0, len(a), (240, 2))
        da = a[pairs[:, 0]] - a[pairs[:, 1]]
        possible = abs(da) > 0.05
        pairs = pairs[possible]
        da = da[possible]
        if not len(pairs):
            estimates.append(None)
            continue
        scale = (b[pairs[:, 0]] - b[pairs[:, 1]]) / da
        offset = b[pairs[:, 0]] - scale * a[pairs[:, 0]]
        residual = abs(scale[:, None] * a + offset[:, None] - b)
        quality = (residual < 0.075).sum(1) + (residual < 0.025).sum(1) * 0.3
        quality[scale <= 0.0005] = -1
        idx = int(quality.argmax())
        if quality[idx] < 6:
            estimates.append(None)
            continue
        inlier = residual[idx] < 0.075
        sl, off = np.linalg.lstsq(np.c_[a[inlier], np.ones(inlier.sum())], b[inlier], rcond=None)[0]
        estimates.append([float(sl), float(off)])
        inv[chosen] = np.clip(((sl * raw + off) * z)[chosen], 0, 1.4)
        rgb[chosen] = cv2.remap(cv2.GaussianBlur(im, (0, 0), 3), x, y, cv2.INTER_LINEAR)[chosen]
        keep |= chosen
    return rgb, inv, keep, estimates


def unpack(p):
    return np.stack(((p >> 11) * 8.0, ((p >> 5) & 63) * 4.0, (p & 31) * 8.0), -1).astype("f")


def unit(arr):
    return (arr / np.maximum(0.01, np.linalg.norm(arr, axis=(-2, -1), keepdims=True))).astype("f")


def features(rgb, inv, keep):
    def demean(x):
        m = keep.sum((-2, -1), keepdims=True).clip(1)
        return unit((x - (x * keep).sum((-2, -1), keepdims=True) / m) * keep)

    lum = np.log1p(rgb.mean(-1))
    hue = (rgb[..., 0] - rgb[..., 2]) / np.maximum(25.0, rgb.mean(-1))
    sep = (rgb[..., 1] - (rgb[..., 0] + rgb[..., 2]) * 0.5) / np.maximum(25.0, rgb.mean(-1))
    d = np.log1p(28 * inv)
    return [demean(c) for c in (lum, hue, sep, d)] + [unit((d - d.mean(-1, keepdims=True)) * keep)]


def refine(index, mode, imgs, masks, pitch, raw_depth, limit=20):
    closed, smooth = enclosure(imgs, masks)
    if not closed:
        return [], dict(reason="open_or_insufficient_view", smooth=smooth)
    qrgb, qdep, valid, fits = samples(imgs, masks, pitch, raw_depth)
    if valid.mean() < 0.72:
        return [], dict(reason="insufficient_ground_evidence", smooth=smooth)
    q = features(qrgb, qdep, valid)
    query = [
        np.stack([np.roll(f, k, -1).ravel() for k in range(72)], axis=1).astype("f") for f in q
    ]
    import torch

    gpu = index["device"]
    queries = [torch.as_tensor(a, device=gpu, dtype=torch.float32) for a in query]
    options = index["ids"][mode]
    weights = np.array(
        [
            [0.48, 0.24, 0.18, 0.05, 0.05],
            [0.35, 0.05, 0.03, 0.36, 0.21],
            [0.65, 0.10, 0.04, 0.13, 0.08],
            [0.14, 0.04, 0.02, 0.55, 0.25],
        ],
        dtype="f",
    )
    scores = []
    angles = []
    for j in range(0, len(options), 512):
        ids = options[j : j + 512]
        rgb = unpack(index["rgb"][ids, 1:11])
        depth = index["dep"][ids, 1:11].astype("f")
        d = np.divide(150.0, np.maximum(depth, 100.0), out=np.zeros_like(depth), where=depth > 0)

        def smooth3(x):
            return (2 * x + np.roll(x, 1, 2) + np.roll(x, -1, 2)) * 0.25

        norms = features(smooth3(rgb), smooth3(d), np.ones((1, 10, 72), dtype=bool))
        sims = [
            torch.as_tensor(n.reshape(len(ids), -1), device=gpu) @ a for n, a in zip(norms, queries)
        ]
        sim = torch.stack(sims)
        combined = torch.tensor(weights, device=gpu) @ sim.reshape(5, -1)
        values, heading = combined.reshape(len(weights), len(ids), 72).max(-1)
        scores.append(values.cpu().numpy())
        angles.append(heading.cpu().numpy())
    if not scores:
        return [], dict(reason="no_enclosed_stations", smooth=smooth)
    scores = np.concatenate(scores, axis=1)
    angles = np.concatenate(angles, axis=1)
    lists = []
    for fam, (v, head) in enumerate(zip(scores, angles)):
        rows = []
        for i in np.argsort(-v, kind="stable"):
            pos = index["eyes"][options[i]]
            if any(math.dist(pos, other["eye"]) < 5 for other in rows):
                continue
            rows.append(
                dict(
                    eye=pos.tolist(),
                    heading=float(head[i] * math.tau / 72),
                    pitch=pitch,
                    source="enclosed" + str(fam),
                    score=float(v[i]),
                )
            )
            if len(rows) >= limit:
                break
        lists.append(rows)
    result = []
    for group in zip(*lists):
        for p in group:
            if not any(
                math.dist(p["eye"], k["eye"]) < 2
                and abs(math.remainder(p["heading"] - k["heading"], math.tau)) < 0.13
                for k in result
            ):
                result.append(p)
    return result, dict(
        reason="enclosed",
        smooth=smooth,
        stations=len(options),
        groundFits=fits,
        observedRays=int(valid.sum()),
    )


def load_index(atlas, device):
    from pathlib import Path

    root = Path(atlas)
    dep = np.load(root / "world-depth-cm.npy", mmap_mode="r")
    with np.load(root / "positions.npz") as p:
        modes = p["modes"]
        eyes = p["eyes"]
    ids = []
    for i in range(0, len(dep), 8192):
        sky = (dep[i : i + 8192, 1:6, ::4] == 0).mean((1, 2))
        ids.append(np.flatnonzero(sky <= 0.14) + i)
    ids = np.concatenate(ids)
    return dict(
        eyes=eyes,
        device=device,
        rgb=np.load(root / "world-rgb565.npy", mmap_mode="r"),
        dep=dep,
        ids={m: ids[modes[ids] == m] for m in (1, 2)},
    )

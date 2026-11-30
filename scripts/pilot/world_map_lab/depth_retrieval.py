"""Global RGB-to-map proposals from estimated scene depth and mapped radial distances."""

import math
from pathlib import Path

import cv2
import numpy as np
import torch

AZIMUTHS = 72
ELEVATIONS = np.linspace(0.78, -0.90, 12)[1:11]
ANGLES = np.arange(AZIMUTHS) * math.tau / AZIMUTHS


def query_geometry(images, masks, pitch, estimator):
    """Calibrate relative inverse depth on the observed near ground and distant sky."""
    az, el = np.meshgrid(ANGLES, ELEVATIONS)
    values = np.zeros_like(az, dtype="f")
    support = np.zeros_like(values, dtype=bool)
    for index, (image, mask) in enumerate(zip(images, masks, strict=True)):
        if mask.mean() < 0.08:
            continue
        # Extend only for encoder context. Unsupported projected rays never enter scoring.
        if not mask.all():
            _, labels = cv2.distanceTransformWithLabels(
                (~mask).astype("uint8"), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL
            )
            colors = np.zeros((int(labels.max()) + 1, 3), dtype=image.dtype)
            colors[labels[mask]] = image[mask]
            image = colors[labels]
        depth = estimator(image)
        relative = (az - index * math.pi / 2 + math.pi) % math.tau - math.pi
        forward = np.cos(el) * np.cos(relative)
        z = forward * np.cos(pitch) + np.sin(el) * np.sin(pitch)
        u = (320 - 201 * np.cos(el) * np.sin(relative) / np.maximum(z, 0.001)).astype("f")
        v = (
            180
            + 201 * (forward * np.sin(pitch) - np.sin(el) * np.cos(pitch)) / np.maximum(z, 0.001)
        ).astype("f")
        valid = (
            (relative >= -math.pi / 4)
            & (relative < math.pi / 4)
            & (u > 2)
            & (u < 637)
            & (v > 2)
            & (v < 357)
        )
        valid &= cv2.remap(mask.astype("uint8"), u, v, cv2.INTER_NEAREST).astype(bool)
        if valid.sum() < 12:
            continue
        sampled = cv2.remap(depth, u, v, cv2.INTER_LINEAR)
        zero = np.percentile(depth[mask], 1)
        radial = np.maximum(0, sampled - zero) * np.maximum(z, 0)
        ground = valid & (el < -0.23)
        if ground.sum() < 5:
            continue
        scale = np.median(radial[ground] / (-np.sin(el[ground])))
        if scale < 1e-5:
            continue
        values[valid] = radial[valid] / scale
        support |= valid
    return values, support


class DepthEstimator:
    def __init__(self, directory, device):
        from transformers import AutoModelForDepthEstimation

        self.model = (
            AutoModelForDepthEstimation.from_pretrained(str(directory), local_files_only=True)
            .eval()
            .to(device)
        )
        self.device = device
        self.mean = torch.tensor([0.485, 0.456, 0.406], device=device)[:, None, None]
        self.std = torch.tensor([0.229, 0.224, 0.225], device=device)[:, None, None]

    def __call__(self, image):
        resized = cv2.resize(image, (616, 350), interpolation=cv2.INTER_CUBIC)
        x = torch.from_numpy(resized).to(self.device).permute(2, 0, 1).float() / 255.0
        with torch.inference_mode():
            prediction = self.model(
                pixel_values=((x - self.mean) / self.std)[None]
            ).predicted_depth[0]
        return cv2.resize(
            prediction.float().cpu().numpy(), (640, 360), interpolation=cv2.INTER_CUBIC
        )


def channels(inverse, valid):
    # Subtracting each elevation band's mean suppresses the common ground plane.
    # The second channel retains the breadth of the nearest facades on each side.
    magnitude = np.log1p(32 * inverse)

    def normalized(v):
        den = valid.sum(axis=-1, keepdims=True).clip(1)
        centered = (v - (v * valid).sum(axis=-1, keepdims=True) / den) * valid
        return centered / np.maximum(0.16, np.sqrt((centered**2).sum(axis=-1, keepdims=True) / den))

    detail = normalized(magnitude)
    near = normalized(np.sqrt(inverse.clip(0, 1)))
    return np.stack((detail, near), axis=-3).astype("f")


class DepthIndex:
    """Only one sampled global depth bank in memory. Geometry proposes, never confirms."""

    def __init__(self, atlas, device):
        import json

        self.device = device
        root = Path(atlas)
        directory = root / "feature-v4/rings"
        ids = np.load(directory / "indices.npy", allow_pickle=False)
        self.eyes = np.load(directory / "eyes.npy", allow_pickle=False)
        self.split = json.loads((directory / "index.json").read_bytes())["drive"]
        raw = np.load(root / "world-depth-cm.npy", mmap_mode="r", allow_pickle=False)
        self.bank = torch.empty(
            (len(ids), 2 * len(ELEVATIONS) * AZIMUTHS),
            device=device,
            dtype=torch.float16 if device == "cuda" else torch.float32,
        )
        for start in range(0, len(ids), 1024):
            dep = raw[ids[start : start + 1024], 1:11].astype("f")
            inv = np.divide(150.0, np.maximum(dep, 75.0), out=np.zeros_like(dep), where=dep > 0)
            inv = (2 * inv + np.roll(inv, 1, -1) + np.roll(inv, -1, -1)) * 0.25
            channels0 = channels(inv, np.ones((1, len(ELEVATIONS), AZIMUTHS), dtype=bool))
            self.bank[start : start + len(dep)] = torch.from_numpy(
                channels0.reshape(len(dep), -1)
            ).to(self.bank)

    def find(self, value, valid, mode, pitch, limit=24):
        if valid.sum() < 80 or mode not in (1, 2):
            return []
        q = channels(value, valid)
        start, end = (0, self.split) if mode == 1 else (self.split, len(self.bank))
        query = []
        for elevation_weight in (
            np.ones(len(ELEVATIONS)),
            np.where((ELEVATIONS < 0.36) & (ELEVATIONS > -0.33), 1.0, 0.08),
        ):
            weighted = q * elevation_weight[None, :, None]
            query.append(
                np.stack([np.roll(weighted, k, axis=-1).ravel() for k in range(AZIMUTHS)], axis=1)
            )
        tensor = torch.tensor(
            np.concatenate(query, axis=1), device=self.device, dtype=self.bank.dtype
        )
        scores = []
        headings = []
        for j in range(start, end, 8192):
            sim = (self.bank[j : min(j + 8192, end)] @ tensor).reshape(-1, len(query), AZIMUTHS)
            val, idx = sim.max(2)
            scores.append(val)
            headings.append(idx)
        score = torch.cat(scores)
        head = torch.cat(headings)
        families = []
        for family in range(len(query)):
            vals, ids = score[:, family].topk(min(8000, len(score)))
            yaws = head[ids, family].cpu().tolist()
            family_list = []
            for position, k, v in zip(
                self.eyes[ids.cpu().numpy() + start], yaws, vals.float().cpu().tolist()
            ):
                if any(math.dist(position, prior["eye"]) < 9 for prior in family_list):
                    continue
                family_list.append(
                    dict(
                        eye=position.tolist(),
                        heading=float(ANGLES[k]),
                        pitch=float(pitch),
                        source="depth" + str(family),
                        score=v,
                    )
                )
                if len(family_list) >= limit:
                    break
            families.append(family_list)
        result = []
        for group in zip(*families):
            for p in group:
                if not any(
                    math.dist(p["eye"], a["eye"]) < 3
                    and abs(math.remainder(p["heading"] - a["heading"], math.tau)) < 0.15
                    for a in result
                ):
                    result.append(p)
        return result

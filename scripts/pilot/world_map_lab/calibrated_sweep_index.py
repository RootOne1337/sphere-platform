"""Rank outdoor walking positions using image-registered views and a calibrated RGB-D atlas."""

import hashlib
import json
import math
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np

from .visual_sweep import observed_views


AZIMUTHS = 72
ELEVATIONS = np.linspace(.78, -.90, 12)[1:11]
ANGLES = np.arange(AZIMUTHS) * math.tau / AZIMUTHS
DIMENSIONS = 3 * len(ELEVATIONS) * AZIMUTHS


def file_hash(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def sample_views(frames, masks, pitch, focal):
    theta, delta = np.meshgrid(ANGLES, ELEVATIONS)
    rgb = np.zeros((*theta.shape, 3), np.float32)
    usable = np.zeros(theta.shape, bool)
    for i, image in enumerate(frames):
        relative = (theta - i * math.pi / 2 + math.pi) % math.tau - math.pi
        z = np.cos(delta)*np.cos(relative)*np.cos(pitch) + np.sin(delta)*np.sin(pitch)
        x = (320 - focal*np.cos(delta)*np.sin(relative)/np.maximum(.001, z)).astype("f")
        y = (180 + focal*(np.cos(delta)*np.cos(relative)*np.sin(pitch)
                          - np.sin(delta)*np.cos(pitch))/np.maximum(.001, z)).astype("f")
        valid = (abs(relative) <= math.pi/4 + 1e-6) & (y >= 2) & (y < 358)
        valid &= cv2.remap(masks[i].astype(np.uint8), x, y, cv2.INTER_NEAREST) > 0
        rgb[valid] = cv2.remap(image, x, y, cv2.INTER_LINEAR)[valid]
        usable[valid] = True
    mean = (rgb * usable[:, :, None]).sum(1) / np.maximum(usable.sum(1)[:, None], 1)
    return np.where(usable[:, :, None], rgb, mean[:, None])


def signatures(rgb):
    x = np.sqrt(np.clip(rgb, 0, 255)/255 + .012)
    luminance = .24*x[..., 0] + .55*x[..., 1] + .21*x[..., 2]
    chans = np.stack((luminance, (x[..., 1]-x[..., 0])*1.9, (x[..., 1]-x[..., 2])*1.55), axis=1)
    chans = (2*chans + np.roll(chans, 1, axis=-1) + np.roll(chans, -1, axis=-1))*.25
    local = chans - chans.mean(-1, keepdims=True)
    broad = chans - chans.mean((-2, -1), keepdims=True)

    def normalize(a):
        return a / np.maximum(np.sqrt((a*a).mean((-2, -1), keepdims=True)), .035)

    sig = np.clip(.54*normalize(broad) + .46*normalize(local), -2.8, 2.8)
    return sig / np.maximum(np.sqrt((sig*sig).sum(axis=(1, 2, 3), keepdims=True)), 1e-6)


class CalibratedSweepIndex:
    def __init__(self, ring_folder, bank_folder, revision, focal=201.):
        import torch

        if not torch.cuda.is_available():
            raise RuntimeError("Panorama ranking requires CUDA or ROCm")
        root, bank_root = Path(ring_folder), Path(bank_folder)
        layout = json.loads((root / "index.json").read_bytes())
        meta = json.loads((bank_root / "calibrated-index.json").read_bytes())
        if (meta["version"] != 1 or layout["revision"] != revision or meta["revision"] != revision
                or meta["focal"] != focal or meta["firstStation"] != layout["drive"]
                or file_hash(root / "eyes.npy") != meta["eyeHash"]):
            raise ValueError("Panorama map revision, station order or camera calibration differs")
        self.focal = focal
        self.eyes = np.load(root / "eyes.npy", allow_pickle=False)[layout["drive"]:]
        self.banks = []
        for profile in meta["profiles"]:
            path = bank_root / ("bank-" + profile["name"] + ".npy")
            if file_hash(path) != profile["sha256"]:
                raise ValueError("Panorama bank checksum differs")
            bank = np.load(path, mmap_mode="r", allow_pickle=False)
            if bank.dtype != np.int8 or bank.shape != (len(self.eyes), DIMENSIONS):
                raise ValueError("Panorama feature dimensions differ")
            slabs = [torch.as_tensor(bank[i:i+8192].copy(), device="cuda", dtype=torch.float16)
                     for i in range(0, len(bank), 8192)]
            self.banks.append((profile["name"], slabs))
        if not self.banks:
            raise ValueError("No calibrated panorama bank")
        self.torch = torch

    def rank(self, frames):
        start = perf_counter()
        try:
            rect, info, masks = observed_views(frames, self.focal, reconnect=True)
        except ValueError as exc:
            return dict(reason=str(exc), top=[], time=perf_counter()-start)
        images = [cv2.GaussianBlur(im, (0, 0), 2) for im in rect]
        p = info["pitch"]
        pitches = np.clip([p, p-.06, p+.06], -.5, .5)
        sig = signatures(np.stack([sample_views(images, masks, v, self.focal) for v in pitches]))
        q = np.stack([np.roll(sig, i, axis=-1) for i in range(AZIMUTHS)], axis=1)
        torch = self.torch
        pre = perf_counter()
        query = torch.as_tensor(q.reshape(-1, DIMENSIONS), device="cuda", dtype=torch.float16).T.contiguous()
        values, offsets = [], []
        with torch.inference_mode():
            for _, bank in self.banks:
                pairs = [(slab @ query).max(1) for slab in bank]
                values.append(torch.cat([v.values for v in pairs]).float().cpu().numpy())
                offsets.append(torch.cat([v.indices for v in pairs]).cpu().numpy())
        scores = np.max(values, axis=0)
        winners = np.argmax(values, axis=0)
        top = []
        for i in np.argsort(-scores, kind="stable"):
            eye = self.eyes[i]
            if any(math.dist(eye[:2], s["eye"][:2]) < 16 and abs(eye[2]-s["eye"][2]) < 4 for s in top):
                continue
            profile = winners[i]
            pos = offsets[profile][i]
            top.append(dict(eye=eye.tolist(), pitch=float(pitches[pos // AZIMUTHS]),
                            heading=float(ANGLES[pos % AZIMUTHS]), score=float(scores[i])/1000,
                            profile=self.banks[profile][0]))
            if len(top) == 10:
                break
        return dict(top=top, info=info, search=perf_counter()-pre, time=perf_counter()-start)

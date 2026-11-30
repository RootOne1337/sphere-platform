"""GPU ranking of outdoor atlas stations using rotations measured from images."""

import math
from pathlib import Path

import numpy as np


class OutdoorSweepIndex:
    """Keep the quantized atlas resident between requests. Results are candidates."""

    def __init__(self, path):
        import torch

        if not torch.cuda.is_available():
            raise RuntimeError("The outdoor sweep index requires a CUDA or ROCm device")
        encoded = np.load(Path(path), mmap_mode="r", allow_pickle=False)
        if encoded.dtype != np.int8 or encoded.ndim != 4 or encoded.shape[1:] != (24, 6, 128) or not len(encoded):
            raise ValueError("Expected a non-empty 24-heading outdoor appearance atlas")
        self.torch = torch
        self.gallery = torch.empty(encoded.shape, device="cuda", dtype=torch.int8)
        for offset in range(0, len(encoded), 2048):
            block = np.array(encoded[offset:offset + 2048], copy=True)
            self.gallery[offset:offset + len(block)].copy_(torch.from_numpy(block))

    def score(self, descriptors, relative_headings):
        """Return the best score and yaw bin per station for one connected sweep."""
        features = np.asarray(descriptors, dtype=np.float32)
        angles = np.asarray(relative_headings, dtype=np.float64)
        if features.ndim != 2 or features.shape[1] != 128 or not len(features):
            raise ValueError("Expected one 128-component descriptor per view")
        if angles.shape != (len(features),) or not np.isfinite(angles).all() or not np.isfinite(features).all():
            raise ValueError("Expected finite descriptors and one relative heading in radians per view")
        n = len(angles)
        torch = self.torch
        device = self.gallery.device
        with torch.inference_mode():
            width = 16 * math.ceil(n / 16)
            queries = torch.zeros((128, width), device=device, dtype=torch.float16)
            queries[:, :n] = torch.as_tensor(features, device=device).T
            shifts = torch.as_tensor(np.rint(angles * 24 / math.tau).astype(np.int64), device=device)
            bins = (torch.arange(24, device=device)[:, None] + shifts) % 24
            views = torch.arange(n, device=device)
            keep = min(n, max(2, math.ceil(.75 * n)))
            chunk_size = max(1, min(2048, 24 * 1024**2 // (24 * 6 * width * 2)))
            scores, headings = [], []
            for block in self.gallery.split(chunk_size):
                matches = (block.reshape(-1, 128).half() @ queries)[:, :n]
                by_heading = matches.reshape(-1, 24, 6, n).amax(2)
                aligned = by_heading[:, bins, views].float()
                strong = aligned.topk(keep, dim=-1).values
                score, heading = (.32 * strong[:, :, 0] + .68 * strong.mean(-1)).max(1)
                scores.append(score)
                headings.append(heading)
            return torch.cat(scores).cpu().numpy(), torch.cat(headings).cpu().numpy()

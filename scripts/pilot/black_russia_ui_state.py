"""Recognize two observed LDPlayer UI states offline using operator-supplied reference frames.

No live display capture, game inputs, networking, state changes or image outputs.
This is a HUD observation. It cannot certify server connectivity or map position.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

REGIONS = {
    "tutorial_exit": (1814, 30, 1889, 106),
    "objective": (1484, 269, 1720, 344),
    "run": (1732, 899, 1854, 1008),
    "server": (90, 1000, 229, 1054),
    "disconnect_banner": (360, 201, 736, 226),
}


def frame(path: Path) -> np.ndarray:
    if path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("Frame exceeds the local diagnostic size limit")
    image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_GRAYSCALE)
    if image is None or image.shape not in ((1080, 1920), (720, 1280)):
        raise ValueError("Use a full 1920x1080 or 1280x720 game frame without window borders")
    return cv2.resize(image, (1920, 1080), interpolation=cv2.INTER_LINEAR)


def score(reference: np.ndarray, sample: np.ndarray, region: str) -> float:
    x, y, right, bottom = REGIONS[region]
    patch = reference[y:bottom, x:right]
    area = sample[y - 6 : bottom + 6, x - 6 : right + 6]
    if patch.std() < 5 or area.std() < 5:
        return 0.0
    return float(cv2.matchTemplate(area, patch, cv2.TM_CCOEFF_NORMED).max())


def inspect(tutorial: np.ndarray, disconnected: np.ndarray, sample: np.ndarray) -> dict:
    scores = {
        name: score(disconnected if name == "disconnect_banner" else tutorial, sample, name)
        for name in REGIONS
    }
    state = "unknown"
    if scores["disconnect_banner"] >= 0.78:
        state = "disconnected_banner"
    elif all(scores[k] >= 0.75 for k in ("tutorial_exit", "objective", "run", "server")):
        state = "tutorial_visible"
    return {"state": state, "scores": {k: round(v, 3) for k, v in scores.items()}}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tutorial", required=True, type=Path)
    parser.add_argument("--disconnected", required=True, type=Path)
    parser.add_argument("sample", type=Path)
    args = parser.parse_args()
    tutorial, disconnected = frame(args.tutorial), frame(args.disconnected)
    if (
        inspect(tutorial, disconnected, tutorial)["state"] != "tutorial_visible"
        or inspect(tutorial, disconnected, disconnected)["state"] != "disconnected_banner"
    ):
        parser.error("Reference frames are ambiguous or missing required UI regions")
    print(json.dumps(inspect(tutorial, disconnected, frame(args.sample))))


if __name__ == "__main__":
    main()

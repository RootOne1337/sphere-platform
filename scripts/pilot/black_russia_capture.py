"""Sample a local, stationary 1920 x 1080 camera sweep in one pass.

Calibrated for a rightward scene shift, a near-level camera and build 1641.
No app, device access, screenshot polling, input, video storage or background job.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from zipfile import BadZipFile

import cv2
import numpy as np

from .black_russia_views import Ring, describe_frame, identify


@dataclass(frozen=True)
class Scan:
    ring: Ring
    views: int
    span: float
    seconds: float


def bearing(points):
    return np.arctan2(
        points[:, 0] - 319.6, (points[:, 1] - 170.5) * np.sin(-0.06) + np.cos(-0.06) * 203.5
    )


def turn(previous, current):
    a, d = previous
    b, e = current
    links = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(d, e, k=2)
    pairs = [
        (m.queryIdx, m.trainIdx)
        for m, z in links
        if m.distance < 0.79 * z.distance and m.distance < 64
    ]
    if len(pairs) < 10:
        return None
    ids = np.asarray(pairs)
    yaw = np.degrees(bearing(b[ids[:, 1]]) - bearing(a[ids[:, 0]]))
    offset = np.median(yaw)
    good = np.abs(yaw - offset) < 1.9
    if good.sum() < 10:
        return None
    return float(np.median(yaw[good]))


def select(frames):
    begin = time.monotonic()
    tracker = cv2.ORB_create(880, scaleFactor=1.17, nlevels=7, edgeThreshold=18, fastThreshold=9)
    detail = cv2.ORB_create(1000, edgeThreshold=24, fastThreshold=12)
    prev = None
    count = 0
    angle = 0.0
    records = []
    for i, frame in enumerate(frames):
        if i >= 144:
            break
        if frame.shape != (1080, 1920, 3) or frame.dtype != np.uint8:
            raise ValueError("wrong_resolution")
        small = cv2.resize(frame, (640, 360), interpolation=cv2.INTER_AREA)
        keys, d = tracker.detectAndCompute(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), None)
        if d is None or len(keys) < 16:
            continue
        obs = np.asarray([pt.pt for pt in keys]), d
        if prev is not None:
            move = turn(prev, obs)
            if move is None or not 18 <= move <= 50:
                continue
            angle += move
        if count % 2 == 0:
            kept = describe_frame(
                detail, cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), count // 2, angle
            )
            if kept is not None:
                records.append(kept)
        prev = obs
        count += 1
        if count >= 18 or angle > 340:
            break
    if len(records) < 6 or not 260 <= angle <= 390:
        raise ValueError("incomplete_sweep")
    descriptors, rays = zip(*records)
    return Scan(
        Ring(np.vstack(descriptors), np.vstack(rays)),
        len(records),
        round(angle, 2),
        round(time.monotonic() - begin, 3),
    )


def extract(path: Path):
    if path.suffix.lower() != ".mp4" or not path.is_file():
        raise ValueError("missing_local_clip")
    cap = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG, [cv2.CAP_PROP_N_THREADS, 3])

    def frames():
        # A maximum of 12 seconds at 60 fps. Decode at most every fifth frame.
        for i in range(720):
            if not cap.grab():
                break
            if i % 5:
                continue
            ok, bgr = cap.retrieve()
            if not ok:
                raise ValueError("decode_error")
            yield bgr

    try:
        if not cap.isOpened():
            raise ValueError("decode_error")
        return select(frames())
    finally:
        cap.release()


def references(folder: Path):
    entries = sorted(folder.glob("*.npz"))
    if not 1 <= len(entries) <= 12 or not all(
        re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,40}", p.stem) for p in entries
    ):
        raise ValueError("invalid_reference_bank")
    return {p.stem: Ring.load(p) for p in entries}


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("recording", type=Path)
    target = cli.add_mutually_exclusive_group(required=True)
    target.add_argument("--save", type=Path, help="New local .npz reference, never overwrite")
    target.add_argument("--compare", type=Path, help="Folder of independent local references")
    args = cli.parse_args(argv)
    if args.save and (
        args.save.suffix != ".npz" or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,40}", args.save.stem)
    ):
        raise ValueError("invalid_reference_name")
    start = time.monotonic()
    result = extract(args.recording)
    meta = dict(views=result.views, span=result.span, features=len(result.ring.rays))
    if args.save:
        result.ring.save(args.save)
        meta["saved"] = True
    else:
        meta.update(asdict(identify(result.ring, references(args.compare))))
    return dict(meta, seconds=round(time.monotonic() - start, 3))


if __name__ == "__main__":
    cv2.setNumThreads(3)
    try:
        outcome = main()
    except (ValueError, KeyError, OSError, BadZipFile, cv2.error) as error:
        print(
            json.dumps(
                {
                    "place": None,
                    "reason": str(error)
                    if isinstance(error, ValueError) and re.fullmatch(r"[a-z_]{1,48}", str(error))
                    else "invalid_input",
                }
            )
        )
        raise SystemExit(2)
    print(json.dumps(outcome))
    if not outcome.get("saved") and not outcome.get("place"):
        raise SystemExit(2)

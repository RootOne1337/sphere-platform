"""Replay archived camera frames against the source map, without a start or destination."""
import argparse
import hashlib
import json
import time
import zipfile
from pathlib import Path

import cv2
import numpy as np

from scripts.pilot.world_map_lab.source_block_locator import SourceBlockLocator
from scripts.pilot.world_map_lab.walk_frame_archive import write_walk_references


def replay(archive_path, locator, meta, export):
    rows, views, history = [], [], {}
    with zipfile.ZipFile(archive_path) as archive:
        manifest = json.loads(archive.read("frames.json"))
        if manifest["mapRevision"] != meta["revision"]:
            raise ValueError("map revision differs from the archived session")
        for frame in manifest["frames"]:
            raw = archive.read(frame["file"])
            original = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_GRAYSCALE)
            gray = cv2.resize(original, (640, 360), interpolation=cv2.INTER_AREA)
            query = cv2.resize(original, (960, 540), interpolation=cv2.INTER_AREA) if original.shape[1] > 960 else original
            started = time.perf_counter()
            points = {}
            pose = locator.locate(query, points, history=history)
            rows.append(dict(frame=frame["file"], sha256=hashlib.sha256(raw).hexdigest(),
                             ms=round((time.perf_counter()-started)*1000), pose=pose))
            if pose and len(points["pixels"]) >= 36:
                views.append((gray, pose, points))
    written = export and write_walk_references(archive_path.with_suffix(f".{locator.signature}.anchors.npz"),
                                              views, meta["revision"], meta["focal"])
    return dict(session=archive_path.stem, frames=rows, verifiedReferenceSaved=bool(written))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path)
    parser.add_argument("archives", nargs="+", type=Path)
    parser.add_argument("--export", action="store_true")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    cv2.setNumThreads(2)
    meta = json.loads((args.index/"index.json").read_bytes())
    locator = SourceBlockLocator(args.index, meta["revision"], meta["focal"])
    report = [replay(archive, locator, meta, args.export) for archive in args.archives]
    args.report.write_text(json.dumps(report, indent=2), encoding="utf8")

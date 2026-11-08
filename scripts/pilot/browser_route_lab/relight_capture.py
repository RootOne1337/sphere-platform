"""Create a screen-space lighting fixture from a recorded browser pass."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from fractions import Fraction
from pathlib import Path

LOCAL_PILOT = Path(__file__).resolve().parents[3] / '.local-pilot'

from motor_worker.teach_capture import nal_types
from scripts.pilot.browser_route_lab.limits import (
    MAX_CAPTURE_FRAMES, MAX_CAPTURE_SECONDS, MAX_RECEIPT_BYTES, MAX_VIDEO_BYTES,
)
from scripts.pilot.reconstruct_route import initialize_reconstruction_tools
from scripts.pilot.route_replay_lighting import LIGHTING_POLICY, LIGHTING_PROFILES, apply_lighting

TIME_BASE = Fraction(1, 1_000_000)


def read_receipt(directory):
    sidecar = directory / "capture.json"
    if sidecar.stat().st_size > MAX_RECEIPT_BYTES:
        raise ValueError("Capture receipt exceeds the size limit")
    raw = sidecar.read_bytes()
    receipt = json.loads(raw)
    if (
        receipt.get("schema") != "sphere-public-browser-world-capture-v1"
        or receipt.get("scope") != "samp-directory-solo-world"
        or receipt.get("lightingDerivation") is not None
        or (receipt["width"], receipt["height"]) != (960, 540)
        or type(receipt["fps"]) is not int
        or not 1 <= receipt["fps"] <= 60
    ):
        raise ValueError("Expected an original 960×540 public-browser capture")
    frames = receipt["frames"]
    if not 2 <= len(frames) <= MAX_CAPTURE_FRAMES or not frames[0]["key"]:
        raise ValueError("Invalid frame count or missing initial keyframe")
    last_pts = -1
    for row in frames:
        pts, observed, size = row["timestampUs"], row["observedMs"], row["bytes"]
        if (
            type(pts) is not int or pts <= last_pts or pts > MAX_CAPTURE_SECONDS * 1_000_000
            or type(observed) not in (int, float) or not math.isfinite(observed)
            or type(size) is not int or not 0 < size <= MAX_VIDEO_BYTES
            or type(row["key"]) is not bool
        ):
            raise ValueError("Invalid source frame index")
        last_pts = pts
    return receipt, hashlib.sha256(raw).hexdigest()


def read_frames(av, video_path, rows, expected_sha):
    size = video_path.stat().st_size
    if size > MAX_VIDEO_BYTES or size != sum(row["bytes"] for row in rows):
        raise ValueError("Source video extent disagrees with the frame index or exceeds the size limit")
    decoder = av.CodecContext.create("h264", "r")
    decoder.thread_count = 1
    digest = hashlib.sha256()
    with video_path.open("rb") as stream:
        for row in rows:
            payload = stream.read(row["bytes"])
            if len(payload) != row["bytes"] or (5 in nal_types(payload)) != row["key"]:
                raise ValueError("Source packet disagrees with the frame index")
            digest.update(payload)
            packet = av.Packet(payload)
            packet.pts = packet.dts = row["timestampUs"]
            packet.time_base = TIME_BASE
            yield from decoder.decode(packet)
        if stream.read(1) or digest.hexdigest() != expected_sha:
            raise ValueError("Source video disagrees with the capture receipt")
    yield from decoder.decode(None)


def relight(source, output, profile, seed):
    initialize_reconstruction_tools()
    import av

    receipt, receipt_sha = read_receipt(source)
    rows = receipt["frames"]
    encoder = av.CodecContext.create("libx264", "w")
    encoder.width, encoder.height = receipt["width"], receipt["height"]
    encoder.pix_fmt = "yuv420p"
    encoder.time_base = TIME_BASE
    encoder.framerate = Fraction(receipt["fps"])
    encoder.thread_count = 2
    encoder.max_b_frames = 0
    encoder.gop_size = 10000
    encoder.options = {
        "preset": "veryfast", "crf": "17", "tune": "zerolatency",
        "x264-params": "annexb=1:repeat-headers=1:scenecut=0",
    }
    encoder.open()
    output.mkdir(parents=True, exist_ok=False)
    output_rows = []
    video_digest = hashlib.sha256()
    with (output / "video.h264").open("xb") as stream:
        def write_packet(packet):
            source_row = rows[len(output_rows)]
            payload = bytes(packet)
            if packet.pts != source_row["timestampUs"] or packet.time_base != TIME_BASE:
                raise ValueError("Relighting changed a frame timestamp")
            if stream.tell() + len(payload) > MAX_VIDEO_BYTES:
                raise ValueError("Relit video exceeds the size limit")
            kinds = set(nal_types(payload))
            if not output_rows and not {5, 7, 8}.issubset(kinds):
                raise ValueError("Relit video has no independently decodable initial packet")
            stream.write(payload)
            video_digest.update(payload)
            output_rows.append(dict(source_row, bytes=len(payload), key=5 in kinds))

        frames = read_frames(av, source / "video.h264", rows, receipt["videoSha256"])
        for original, row in zip(frames, rows, strict=True):
            if (original.width, original.height) != (encoder.width, encoder.height) or original.pts != row["timestampUs"]:
                raise ValueError("Decoded frame disagrees with the original geometry or timestamp")
            rgb = apply_lighting(original.to_ndarray(format="rgb24"), profile, seed=seed)
            modified = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            modified.pts = row["timestampUs"]
            modified.time_base = TIME_BASE
            if row["key"]:
                modified.pict_type = av.video.frame.PictureType.I
            for packet in encoder.encode(modified):
                write_packet(packet)
        for packet in encoder.encode(None):
            write_packet(packet)

    if len(output_rows) != len(rows):
        raise ValueError("Relighting changed the frame count")
    receipt.update(
        frames=output_rows,
        videoSha256=video_digest.hexdigest(),
        lightingDerivation={
            "policy": LIGHTING_POLICY,
            "profile": profile,
            "seed": seed,
            "sourceCaptureReceiptSha256": receipt_sha,
            "sourceVideoSha256": receipt["videoSha256"],
            "captureIndependentOfSource": False,
            "cameraGeometryChanged": False,
        },
    )
    (output / "capture.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"{profile}: {len(output_rows)} frames, {receipt['videoSha256']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--profile", choices=LIGHTING_PROFILES, required=True)
    parser.add_argument("--seed", type=int, default=308)
    args = parser.parse_args()
    source, output = args.source.resolve(), args.output.resolve()
    if not output.is_relative_to(LOCAL_PILOT) or output.is_relative_to(source):
        parser.error("Output must be a separate directory inside the local pilot")
    if not 0 <= args.seed < 2**32:
        parser.error("Seed must be an unsigned 32-bit integer")
    relight(source, output, args.profile, args.seed)


if __name__ == "__main__":
    main()

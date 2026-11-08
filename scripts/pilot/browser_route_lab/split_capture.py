"""Partition an original browser capture at seekable H.264 keyframes."""

from __future__ import annotations

import argparse
import hashlib
from bisect import bisect_right
from itertools import accumulate
from pathlib import Path

from motor_worker.teach_capture import nal_types
from scripts.pilot.atomic_json import write_json
from scripts.pilot.browser_route_lab.limits import MAX_VIDEO_BYTES
from scripts.pilot.browser_route_lab.relight_capture import read_receipt

LOCAL_PILOT = Path(__file__).resolve().parents[3] / '.local-pilot'


def plan_windows(frames, seekable, window_seconds, overlap_seconds):
    if not 5 <= overlap_seconds <= 20 or not 2 * overlap_seconds <= window_seconds <= 90:
        raise ValueError('Use windows up to 90 seconds with 5–20 seconds of overlap')
    timestamps = [row['timestampUs'] for row in frames]
    if not seekable or seekable[0] != 0:
        raise ValueError('The source must start at a seekable H.264 keyframe')
    key_times = [timestamps[index] for index in seekable]
    start = 0
    windows = []
    while True:
        end = bisect_right(timestamps, timestamps[start] + window_seconds * 1_000_000)
        if end - start < 24:
            raise ValueError('A capture window has fewer than 24 frames')
        windows.append((start, end))
        if end == len(frames):
            return windows
        next_key = bisect_right(key_times, timestamps[end - 1] - overlap_seconds * 1_000_000) - 1
        if next_key < 0 or seekable[next_key] <= start:
            raise ValueError('A capture window has no seekable overlap')
        start = seekable[next_key]


def inspect_video(source, frames, expected_sha):
    offsets = list(accumulate((row['bytes'] for row in frames), initial=0))
    if offsets[-1] != source.stat().st_size or offsets[-1] > MAX_VIDEO_BYTES:
        raise ValueError('Source video extent disagrees with its capture receipt')
    digest = hashlib.sha256()
    seekable = []
    with source.open('rb') as stream:
        for index, row in enumerate(frames):
            packet = stream.read(row['bytes'])
            types = set(nal_types(packet))
            if len(packet) != row['bytes'] or (5 in types) != row['key']:
                raise ValueError(f'Invalid source packet at frame {index}')
            if {5, 7, 8}.issubset(types):
                seekable.append(index)
            digest.update(packet)
    if digest.hexdigest() != expected_sha:
        raise ValueError('Source video hash differs from its capture receipt')
    return offsets, seekable


def write_window(source, target, receipt, source_receipt_sha, offsets, start, end):
    frames = receipt['frames'][start:end]
    first = frames[0]
    last = frames[-1]
    digest = hashlib.sha256()
    target.mkdir()
    with source.open('rb') as stream, (target / 'video.h264').open('xb') as output:
        stream.seek(offsets[start])
        remaining = offsets[end] - offsets[start]
        while remaining:
            block = stream.read(min(remaining, 1024**2))
            if not block:
                raise ValueError('Source video ended during partition')
            output.write(block)
            digest.update(block)
            remaining -= len(block)
    provenance = dict(sourceVideoSha256=receipt['videoSha256'], sourceCaptureReceiptSha256=source_receipt_sha,
                      firstFrameIndex=start, lastFrameIndex=end - 1, firstTimestampUs=first['timestampUs'],
                      lastTimestampUs=last['timestampUs'])
    slice_receipt = {key: receipt[key] for key in (
        'schema', 'scope', 'width', 'height', 'fps', 'view', 'vehicleModel', 'sourceUrl', 'conditions',
    ) if key in receipt}
    write_json(target / 'capture.json', dict(
        slice_receipt, captureSlice=provenance, videoSha256=digest.hexdigest(),
        frames=[dict(row, timestampUs=row['timestampUs'] - first['timestampUs'],
                     observedMs=row['observedMs'] - first['observedMs']) for row in frames],
    ))
    return dict(provenance, directory=target.name, videoSha256=digest.hexdigest(), frames=len(frames))


def split_capture(record, output, *, window_seconds=70, overlap_seconds=10):
    source = record / 'video.h264'
    receipt, receipt_sha = read_receipt(record)
    offsets, seekable = inspect_video(source, receipt['frames'], receipt['videoSha256'])
    windows = plan_windows(receipt['frames'], seekable, window_seconds, overlap_seconds)
    output.mkdir(parents=True, exist_ok=False)
    results = [write_window(source, output / f'segment-{index:02}', receipt, receipt_sha, offsets, start, end)
               for index, (start, end) in enumerate(windows, 1)]
    with source.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != receipt['videoSha256']:
            raise ValueError('Source video changed during partition')
    if hashlib.sha256((record / 'capture.json').read_bytes()).hexdigest() != receipt_sha:
        raise ValueError('Source receipt changed during partition')
    write_json(output / 'segments.json', dict(schema='sphere-browser-route-segments-v1',
               sourceVideoSha256=receipt['videoSha256'], sourceCaptureReceiptSha256=receipt_sha,
               windowSeconds=window_seconds, minimumOverlapSeconds=overlap_seconds, segments=results))
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--record', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--window-seconds', type=int, default=70)
    parser.add_argument('--overlap-seconds', type=int, default=10)
    args = parser.parse_args()
    record, output = args.record.resolve(), args.output.resolve()
    if (not record.is_relative_to(LOCAL_PILOT) or not output.is_relative_to(LOCAL_PILOT)
            or output.is_relative_to(record)):
        parser.error('Use separate local pilot input and output directories')
    results = split_capture(record, output, window_seconds=args.window_seconds, overlap_seconds=args.overlap_seconds)
    print(f'{len(results)} capture segments saved to {output}')


if __name__ == '__main__':
    main()

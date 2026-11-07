"""Remux a validated browser capture for isolated Chromium playback."""
from __future__ import annotations

import argparse
import json
import shutil
from contextlib import closing
from fractions import Fraction
from pathlib import Path

from scripts.pilot.check_route_full_replay import file_sha


def export(source, output):
    import av
    from motor_worker.browser_teach import browser_units, decoded_browser, validate_browser
    from scripts.pilot.resource_guard import windows_memory

    pilot = Path.cwd().resolve() / '.local-pilot'
    jobs = pilot / 'reconstruction-jobs'
    source = Path(source).resolve(strict=True)
    output = Path(output).resolve()
    if (source.name != 'input' or source.parent.parent != jobs or output.exists()
            or not output.is_relative_to(pilot) or output == pilot or output.is_relative_to(jobs)
            or windows_memory()['availableRamBytes'] < 4.75 * 1024**3):
        raise ValueError('route_replay_mp4_scope_or_resources')
    video = source / 'video.h264'
    video_size = video.stat().st_size
    if (not 0 < video_size <= 250 * 1024**2
            or shutil.disk_usage(pilot).free < 2 * 1024**3 + 2 * video_size):
        raise ValueError('route_replay_mp4_quota')

    capture = validate_browser(source)
    originals = {p: file_sha(p) for p in (video, source / 'frames.jsonl', source / 'manifest.json')}
    output.mkdir(parents=True)
    media = output / 'capture.mp4'
    time_base = Fraction(1, 90000)
    timestamps = [row['relative_ticks_90k'] for row in capture.frames]
    if len(timestamps) < 2:
        raise ValueError('route_replay_mp4_timestamps')
    with av.open(str(video), format='h264') as source_stream, av.open(
            str(media), 'w', format='mp4', options={'movflags': '+faststart'}) as target:
        stream = target.add_stream_from_template(source_stream.streams.video[0])
        stream.time_base = time_base
        with closing(browser_units(capture)) as units:
            for index, (row, data) in enumerate(units):
                packet = av.Packet(data)
                packet.pts = packet.dts = row['relative_ticks_90k']
                packet.time_base = time_base
                previous = min(index, len(timestamps) - 2)
                packet.duration = timestamps[previous + 1] - timestamps[previous]
                packet.stream = stream
                target.mux(packet)

    with av.open(str(media)) as packaged, closing(decoded_browser(capture)) as original:
        verified = 0
        for (row, src), dst in zip(original, packaged.decode(video=0), strict=True):
            if dst.pts * dst.time_base != row['relative_ticks_90k'] * time_base:
                raise ValueError('route_replay_mp4_pts_changed')
            if src.to_ndarray(format='rgb24').tobytes() != dst.to_ndarray(format='rgb24').tobytes():
                raise ValueError('route_replay_mp4_pixels_changed')
            verified += 1
    if verified != len(timestamps) or any(file_sha(p) != sha for p, sha in originals.items()):
        raise ValueError('route_replay_mp4_source_changed')
    receipt = dict(schema='sphere-lossless-mp4-export-v1', frames=verified, pixels_identical=True,
                   original_timestamps_preserved=True, source_video_sha256=originals[video],
                   source_manifest_sha256=originals[source / 'manifest.json'],
                   source_frames_sha256=originals[source / 'frames.jsonl'],
                   mp4_sha256=file_sha(media), bytes=media.stat().st_size, reencoded=False, original_modified=False)
    with (output / 'input-verified.json').open('x', encoding='utf-8') as file:
        json.dump(receipt, file, indent=2)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(export(args.capture, args.output)))


if __name__ == '__main__':
    main()

"""Use real browser camera video in Sphere's reconstruction and HTTP replay."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path
from uuid import uuid4

from scripts.pilot.atomic_json import write_json
from scripts.pilot.browser_route_lab.limits import MAX_CAPTURE_FRAMES, MAX_RECEIPT_BYTES, MAX_VIDEO_BYTES
from scripts.pilot.check_route_full_replay import (
    MAX_REPLAY_SECONDS,
    parse_drop_window,
    run as run_http,
    validate_drop_windows,
)
from scripts.pilot.reconstruct_route import initialize_reconstruction_tools

REPO = Path(__file__).resolve().parents[3]
SOURCES = (
    'motor_worker/route_localization.py',
    'motor_worker/route_tracking.py',
    'motor_worker/walk_route.py',
    'motor_worker/route_reference_view.py',
    'scripts/pilot/route_workspace.py',
    'scripts/pilot/check_route_full_replay.py',
    'scripts/pilot/browser_route_lab/limits.py',
    'scripts/pilot/browser_route_lab/conditions.py',
)


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def journal(rows):
    return b''.join(encode(row) + b'\n' for row in rows)


def file_sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def parsed_packets(parser, source):
    with source.open('rb') as stream:
        while block := stream.read(1024**2):
            yield from parser.parse(block)
    yield from parser.parse(None)


def capture_geometry(receipt):
    width, height = receipt.get('width'), receipt.get('height')
    framing = receipt.get('canvasFraming')
    if framing in ('full', 'fit'):
        sw, sh = receipt.get('sourceWidth'), receipt.get('sourceHeight')
        if (type(sw) is not int or type(sh) is not int or not 320 <= sw <= 1920
                or not 240 <= sh <= 1080):
            raise ValueError('Uncropped canvas geometry is outside the bounded source')
        if framing == 'full':
            if (sw % 2 == sh % 2 == 0 and (width, height) == (sw, sh)
                    and ((sw + 15) // 16) * ((sh + 15) // 16) <= 3600):
                return width, height
            raise ValueError('Full-canvas geometry differs from the bounded source')
    if framing not in (None, 'fit') or (width, height) != (960, 540):
        raise ValueError('Expected a 960×540 crop or a verified full canvas')
    return 960, 540


def make_capture(record, directory):
    import av
    from motor_worker.browser_teach import decoded_browser, validate_browser
    from motor_worker.teach_capture import nal_types

    source = record / 'video.h264'
    sidecar = record / 'capture.json'
    if sidecar.stat().st_size > MAX_RECEIPT_BYTES:
        raise ValueError('Browser lab capture receipt exceeds its size limit')
    receipt = json.loads(sidecar.read_bytes())
    if (receipt.get('schema') != 'sphere-public-browser-world-capture-v1'
            or receipt.get('scope') != 'samp-directory-solo-world'):
        raise ValueError('Expected a browser lab capture receipt')
    width, height = capture_geometry(receipt)
    video_size = source.stat().st_size
    if video_size > MAX_VIDEO_BYTES or not 24 <= len(receipt['frames']) <= MAX_CAPTURE_FRAMES:
        raise ValueError('Browser lab capture exceeds its fixture limits')
    video_sha = file_sha(source)
    if video_sha != receipt['videoSha256']:
        raise ValueError('Browser video does not match capture receipt')
    parser = av.CodecContext.create('h264', 'r')
    parsed_sha = hashlib.sha256()
    offset = 0
    rows = []
    first_clock = receipt['frames'][0]['timestampUs']
    for index, (unit, frame) in enumerate(zip(parsed_packets(parser, source), receipt['frames'], strict=True)):
        packet = bytes(unit)
        parsed_sha.update(packet)
        types = set(nal_types(packet))
        key = 5 in types
        if len(packet) != frame['bytes'] or key != frame['key']:
            raise ValueError(f'Encoded packet does not bind capture frame {index}')
        ticks = round((frame['timestampUs'] - first_clock) * 90 / 1000)
        rows.append(dict(index=index, offset=offset, bytes=len(packet), rtp_timestamp=ticks,
                         relative_ticks_90k=ticks, worker_observed_at_ms=frame['observedMs'],
                         key=key, seekable={5, 7, 8}.issubset(types),
                         sha256=hashlib.sha256(packet).hexdigest()))
        offset += len(packet)
    if offset != video_size or parsed_sha.hexdigest() != video_sha:
        raise ValueError('H.264 parsing did not preserve the recording')
    end = max(receipt['frames'][-1]['observedMs'], rows[-1]['relative_ticks_90k'] / 90) + 100
    closure = dict(stage='closed', at_ms=end, sequence=0, gesture=0, action=3,
                   pointer_id=-1, outcome='closed', cancelled_pointers=[])
    files = {'frames.jsonl': journal(rows), 'inputs.jsonl': journal([closure])}
    capture_id = uuid4().hex
    manifest = dict(
        schema='sphere-browser-teaching-v2', id=capture_id, complete=True, release_confirmed=True,
        failure=None, started_at_ms=0, finalized_at_ms=end,
        config=dict(id=capture_id, source='direct_webrtc_h264', width=width, height=height,
                    device_id=str(uuid4()), capture_epoch=str(uuid4()), input_capture='external_unobserved'),
        frames=len(rows), events=1, media_duration_ticks_90k=rows[-1]['relative_ticks_90k'],
        files={'video.h264': dict(bytes=video_size, sha256=video_sha),
               **{name: dict(bytes=len(data), sha256=hashlib.sha256(data).hexdigest()) for name, data in files.items()}},
        diagnosticSource=dict(kind='public-solo-map-browser-canvas', transportAdapter='fixture',
                              captureReceiptSha256=file_sha(sidecar), inputJournal='idle-closure-only',
                              captureView=receipt.get('view', 'flight'),
                              captureConditions=receipt.get('conditions'),
                              lightingDerivation=receipt.get('lightingDerivation'),
                              captureSlice=receipt.get('captureSlice')),
    )
    files['manifest.json'] = encode(manifest)
    files['COMPLETE'] = encode(dict(manifest_sha256=hashlib.sha256(files['manifest.json']).hexdigest()))
    directory.mkdir(parents=True)
    shutil.copyfile(source, directory / 'video.h264')
    for name, data in files.items():
        (directory / name).write_bytes(data)
    checked = validate_browser(directory)
    if sum(1 for _ in decoded_browser(checked)) != len(rows):
        raise ValueError('Browser recording decode count mismatch')
    return checked


def invoke(module, args, log):
    with log.open('xb') as stream:
        result = subprocess.run([sys.executable, '-m', module, *map(str, args)], cwd=REPO,
                                stdout=stream, stderr=subprocess.STDOUT, check=False)
    if result.returncode:
        state_path = log.with_name('state.json')
        status = json.loads(state_path.read_bytes()) if state_path.exists() else {}
        raise RuntimeError(f'{module}: {status.get("error") or "worker_failed"} (log: {log})')


def prepare(job):
    if any((job / name).exists() for name in (
            'control.json', 'reconstruction.log', 'state.json', 'prepared', 'navigation')):
        raise ValueError('Use a fresh job for route preparation')
    write_json(job / 'control.json', dict(mask='none', steps=5000, route_only=True,
                                         scope='isolated-browser-reconstruction', physicalActions=0))
    invoke('scripts.pilot.reconstruct_route', ('--job', job, '--mask', 'none', '--steps', 5000, '--route-only'),
           job / 'reconstruction.log')
    return prepare_navigation(job)


def prepare_navigation(job):
    """Build a runtime map from a sealed sparse result."""
    attempt = uuid4().hex
    navigation = job / 'navigation'
    directory = navigation / attempt
    directory.mkdir(parents=True)
    write_json(directory / 'intent.json', dict(id=attempt, scope='READ_ONLY_ROUTE_ASSETS', physicalActions=0))
    write_json(navigation / 'active.json', dict(id=attempt))
    invoke('scripts.pilot.prepare_route_workspace', ('--job', job, '--attempt', attempt),
           job / 'preparation.log')
    status = json.loads((directory / 'state.json').read_bytes())
    if status['phase'] != 'ready':
        raise ValueError(f'Route map gate rejected the candidate: {status}')
    return directory


def summarize(result):
    rows = result['samples']
    fresh = [row for row in rows if row['pose'] == 'localized'
             and not row['queryExpired'] and not row['sourceExpired']]
    pose_times = [0., *(row['seconds'] for row in fresh), rows[-1]['seconds']]
    gap = max(after - before for before, after in zip(pose_times, pose_times[1:]))
    terminal = next((row for row in rows if row['phase'] in ('arrived', 'stopped')), None)
    return {**{key: result[key] for key in ('counts', 'observations', 'skippedLate', 'expiredQueries',
            'referenceFramesExcluded', 'queryAgeMs', 'sourceAgeMs', 'expiredSourceFrames', 'dropWindows',
            'droppedSourceFrames', 'planReasons', 'physicalActions', 'sourceUnchanged')},
            'poseReasons': dict(Counter(row['poseReason'] for row in rows)),
            'firstTerminal': ({key: terminal[key] for key in ('seconds', 'reason', 'pose', 'inliers')}
                              if terminal is not None else None),
            'freshnessBasis': 'both_query_and_original_source_clock_under_250ms',
            'freshLocalized': len(fresh), 'firstFreshSeconds': fresh[0]['seconds'] if fresh else None,
            'maxFreshPoseGapSeconds': round(gap, 3),
            'lastFreshSeconds': fresh[-1]['seconds'] if fresh else None}


def run_case(job, target, report_path, report, label, query, outages=(), *, max_seconds):
    result = run_http(job, target, query=query, max_seconds=max_seconds, drop_windows=outages)
    manifest = json.loads((query / 'manifest.json').read_bytes())
    report['cases'][label] = dict(result=str(target / 'result.json'), query=result['query'],
                                 lightingDerivation=manifest['diagnosticSource'].get('lightingDerivation'),
                                 **summarize(result))
    write_json(report_path, report)
    print(label, json.dumps(report['cases'][label]), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--record', required=True, type=Path)
    parser.add_argument('--query', action='append', type=Path, default=[])
    parser.add_argument('--drop-window', action='append', type=parse_drop_window, default=[],
                        metavar='START:END', help='add one replay with these input outages')
    parser.add_argument('--resume', action='store_true', help='append cases to an existing prepared lab run')
    parser.add_argument('--max-seconds', type=float, default=MAX_REPLAY_SECONDS)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if not 5 <= args.max_seconds <= MAX_REPLAY_SECONDS:
        parser.error(f'--max-seconds must be between 5 and {MAX_REPLAY_SECONDS}')
    validate_drop_windows(args.drop_window, args.max_seconds)
    output = args.output.resolve()
    if not output.is_relative_to(REPO / '.local-pilot'):
        parser.error('Output must stay inside the local pilot directory')
    if args.resume and not (args.query or args.drop_window):
        parser.error('--resume requires a new query or outage')
    initialize_reconstruction_tools()
    pilot = output / '.local-pilot'
    job = pilot / 'reconstruction-jobs' / 'browser-recording'
    report_path = output / 'verification.json'
    if args.resume:
        from motor_worker.browser_teach import validate_browser

        source = validate_browser(job / 'input')
        binding = source.manifest.get('diagnosticSource', {}).get('captureReceiptSha256')
        if (binding != file_sha(args.record / 'capture.json')
                or file_sha(source.root / 'video.h264') != file_sha(args.record / 'video.h264')):
            parser.error('Resume input differs from the prepared source')
        for name in SOURCES:
            if file_sha(REPO / name) != file_sha(output / name):
                parser.error(f'Replay recipe changed since preparation: {name}')
        report = json.loads(report_path.read_bytes())
        cases = []
    else:
        output.mkdir(parents=True)
        for name in SOURCES:
            destination = output / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO / name, destination)
        source = make_capture(args.record.resolve(), job / 'input')
        try:
            attempt = prepare(job)
        except (OSError, RuntimeError, ValueError) as error:
            status_path = job / 'state.json'
            write_json(report_path, dict(phase='preparation_failed', error=str(error),
                                         workerState=str(status_path) if status_path.is_file() else None,
                                         cases={}))
            raise
        receipt = json.loads((attempt / 'receipt.json').read_bytes())
        report = dict(geometry=str(job / 'geometry.json'), quality=str(job / 'quality.json'),
                      cameras=receipt['cameras'], landmarks=receipt['landmarks'], cases={})
        cases = [('held-out', None)]
    first_index = 1 + sum(path.is_dir() for path in pilot.glob('query-*'))
    cases.extend((f'query-{index:02d}-{query.name}', query.resolve())
                 for index, query in enumerate(args.query, start=first_index))
    original_dir = Path.cwd()
    os.chdir(output)
    try:
        query = source.root
        for label, capture in cases:
            query = source.root if capture is None else make_capture(capture, pilot / label / 'input').root
            run_case(job, pilot / f'result-{label}', report_path, report, label, query,
                     max_seconds=args.max_seconds)
        if args.drop_window:
            number = 1 + sum(path.is_dir() for path in pilot.glob('result-input-outage-*'))
            label = f'input-outage-{number:02d}'
            run_case(job, pilot / f'result-{label}', report_path, report, label, query, args.drop_window,
                     max_seconds=args.max_seconds)
    finally:
        os.chdir(original_dir)


if __name__ == '__main__':
    main()

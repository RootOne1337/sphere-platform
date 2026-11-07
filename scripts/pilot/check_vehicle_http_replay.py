"""Recorded frames through an isolated vehicle or observer HTTP session.

This is open-loop diagnostic evidence, not an Android/browser transport test
or proof that a vehicle can follow the route. Only the report is retained.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import secrets
import shutil
import threading
import time
from collections import Counter
from contextlib import closing, nullcontext
from functools import partial
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from scripts.pilot.check_route_full_replay import file_sha, observation_timing, query_provenance
from scripts.pilot.route_cpu_runtime import initialize_route_cpu_runtime
from scripts.pilot.route_reactivity import summarize_vehicle_replay_continuity


def copy_checked(source, target, root, hashes):
    """Copy regular files only; never follow links or silently change a source."""
    for path in (source, *source.parents):
        if path.is_symlink() or getattr(path, 'is_junction', lambda: False)():
            raise ValueError('fixture_link')
        if path == root:
            break
    if not source.is_file() or not source.resolve().is_relative_to(root):
        raise ValueError('fixture_source')
    before = file_sha(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open('rb') as src, target.open('xb') as dst:
        shutil.copyfileobj(src, dst, length=1024 * 1024)
    if file_sha(target) != before or file_sha(source) != before:
        raise ValueError('fixture_source_changed')
    hashes[str(source.relative_to(root))] = before


def browser_tape_frames(directory, remux_receipt, capture, source_video_sha):
    """Use the displayed-frame JPEG bytes, bound to validated source timestamps."""
    report_path = directory / 'result.json'
    if report_path.is_symlink() or remux_receipt.is_symlink():
        raise ValueError('vehicle_replay_browser_tape_scope')
    if report_path.stat().st_size > 512 * 1024 or remux_receipt.stat().st_size > 64 * 1024:
        raise ValueError('vehicle_replay_browser_tape_quota')
    tape = json.loads(report_path.read_bytes())
    receipt = json.loads(remux_receipt.read_bytes())
    if not isinstance(tape, dict) or not isinstance(receipt, dict):
        raise ValueError('vehicle_replay_browser_tape_binding')
    rows = tape.get('rows')
    if (tape.get('schema') != 'sphere-recorded-browser-jpeg-tape-v1' or tape.get('physicalActions') != 0
            or tape.get('capture') != 'playback_video_frame_callback' or tape.get('realWebRTC') is not False
            or tape.get('geometry') != list(capture.geometry) or not isinstance(rows, list) or not 1 <= len(rows) < 300
            or receipt.get('schema') != 'sphere-lossless-mp4-export-v1' or receipt.get('reencoded') is not False
            or receipt.get('source_video_sha256') != source_video_sha or receipt.get('frames') != len(capture.frames)
            or receipt.get('source_manifest_sha256') != hashlib.sha256(capture.originals['manifest.json']).hexdigest()
            or receipt.get('source_frames_sha256') != hashlib.sha256(capture.originals['frames.jsonl']).hexdigest()
            or receipt.get('pixels_identical') is not True or receipt.get('original_timestamps_preserved') is not True
            or not isinstance(tape.get('mp4Sha256'), str) or len(tape['mp4Sha256']) != 64
            or tape['mp4Sha256'] != receipt.get('mp4_sha256')):
        raise ValueError('vehicle_replay_browser_tape_binding')
    by_ticks = {frame['relative_ticks_90k']: frame for frame in capture.frames}
    items = []
    last = -1
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('vehicle_replay_browser_tape_timestamp_or_size')
        ticks = row.get('ticks90k')
        if (type(ticks) is not int or ticks <= last or ticks not in by_ticks
                or type(row.get('bytes')) is not int or not 4 <= row['bytes'] <= 384 * 1024):
            raise ValueError('vehicle_replay_browser_tape_timestamp_or_size')
        path = directory / f'{ticks}.jpg'
        if path.is_symlink() or not path.is_file() or path.stat().st_size != row['bytes']:
            raise ValueError('vehicle_replay_browser_tape_frame')
        with path.open('rb') as file:
            raw = file.read(384 * 1024 + 1)
        if len(raw) != row['bytes'] or raw[:2] != b'\xff\xd8' or hashlib.sha256(raw).hexdigest() != row.get('sha256'):
            raise ValueError('vehicle_replay_browser_tape_frame')
        items.append((by_ticks[ticks], raw))
        last = ticks
    return (item for item in items)


def browser_segment_frames(directories, remux_receipt, capture, source_video_sha):
    """Validate ordered windows of one source before opening one HTTP session."""
    if not 2 <= len(directories) <= 8:
        raise ValueError('vehicle_replay_browser_segment_quota')
    items, total_bytes, last = [], 0, -1
    for directory in directories:
        for row, raw in browser_tape_frames(directory, remux_receipt, capture, source_video_sha):
            ticks = row['relative_ticks_90k']
            if ticks <= last:
                raise ValueError('vehicle_replay_browser_segment_order')
            total_bytes += len(raw)
            if total_bytes > 160 * 1024**2 or len(items) >= 1600:
                raise ValueError('vehicle_replay_browser_segment_quota')
            items.append((row, raw))
            last = ticks
    return (item for item in items)


def run(job, output, *, diagnostic=None, holdout=None, from_seconds=0, max_seconds=15,
        start_mode='beginning', speed_mode='visual_tempo_live_hud', max_speed_kmh=5,
        observer=None, cadence_hz=10, browser_tape=None, tape_opencv_control=False, browser_segments=(),
        causal_shortlist=False, latest_frame=False):
    initialize_route_cpu_runtime()
    from motor_worker.browser_teach import validate_browser, decoded_browser
    from motor_worker.route_reference_lk import ReferenceLKRoute
    from scripts.pilot.resource_guard import windows_memory
    from scripts.pilot.route_diagnostic_video import validate_diagnostic_video, decoded_diagnostic_video
    from scripts.pilot.route_descriptor_attachment import REVIEW, DESCRIPTORS
    from scripts.pilot.route_preparation_source import attempt_cancelled, attempt_source, public_source

    root = Path.cwd().resolve()
    pilot = root / '.local-pilot'
    job, output = Path(job).resolve(strict=True), Path(output).resolve()
    if (job.parent != pilot / 'reconstruction-jobs' or output.exists()
            or not output.is_relative_to(pilot) or output == pilot
            or output.is_relative_to(pilot / 'reconstruction-jobs')
            or output.is_relative_to(job) or job.is_relative_to(output)
            or not math.isfinite(from_seconds) or not math.isfinite(max_seconds)
            or not 0 <= from_seconds <= max_seconds - 1 or max_seconds > 55
            or (diagnostic is not None and holdout is not None)
            or browser_tape is not None and holdout is None
            or (tape_opencv_control or browser_segments) and browser_tape is None
            or len(browser_segments) > 7
            or start_mode not in ('beginning', 'recognized_route')
            or speed_mode not in ('visual_tempo_live_hud', 'recorded_hud')
            or type(max_speed_kmh) is not int or not 1 <= max_speed_kmh <= 50
            or speed_mode == 'visual_tempo_live_hud' and max_speed_kmh != 5
            or observer not in (None, 'baseline', 'attached')
            or observer is not None and (speed_mode != 'visual_tempo_live_hud' or start_mode != 'beginning')
            or type(causal_shortlist) is not bool or causal_shortlist and observer is not None
            or type(latest_frame) is not bool
            or latest_frame and (observer is not None or browser_tape is None or tape_opencv_control)
            or type(cadence_hz) is not int or cadence_hz not in (5, 10, 15)
            or windows_memory()['availableRamBytes'] < 4.75 * 1024**3):
        raise ValueError('vehicle_replay_scope_or_resources')
    active = json.loads((job / 'navigation/active.json').read_bytes())['id']
    nav = job / 'navigation' / active
    selected = attempt_source(job, nav)
    if (selected['binding'] is None or selected['binding']['kind'] != 'alternative'
            or selected['binding']['runtime_family'] != 'reference_lk' or attempt_cancelled(job, nav)):
        raise ValueError('vehicle_replay_requires_active_reference_lk')
    expected = public_source(selected)
    reference = validate_browser(job / 'input')
    query_hashes = {}
    if diagnostic:
        paths = tuple(Path(p).resolve(strict=True) for p in diagnostic)
        if any(not p.is_relative_to(pilot) for p in paths):
            raise ValueError('vehicle_replay_diagnostic_scope')
        capture = validate_diagnostic_video(*paths)
        query_hashes = {path: file_sha(path) for path in paths}
        frames = decoded_diagnostic_video(capture, max_seconds=max_seconds)
        query = dict(kind='diagnostic_video', videoSha256=capture.video_sha256,
                     metadataSha256=capture.metadata_sha256, indexSha256=capture.metadata['indexSha256'],
                     declaredJob=capture.metadata['job'],
                     declaredGeometrySha256=capture.metadata.get('geometrySha256'),
                     independentGameplayUnverified=True)
        excluded = set()
    else:
        query_path = Path(holdout).resolve(strict=True) if holdout else job / 'input'
        if not query_path.is_relative_to(pilot):
            raise ValueError('vehicle_replay_holdout_scope')
        capture = validate_browser(query_path) if holdout else reference
        frames = decoded_browser(capture)
        receipt = json.loads((nav / 'receipt.json').read_bytes())
        with closing(ReferenceLKRoute.load(nav / 'route.json', sha256=receipt['sha256'])) as route:
            query, excluded = query_provenance(reference, capture, route.source_frame_indices)
        query_hashes = {path: file_sha(path) for path in (query_path / 'video.h264', query_path / 'frames.jsonl',
                                                          query_path / 'manifest.json')}
        if browser_tape is not None:
            directory, remux_receipt = (Path(p).resolve(strict=True) for p in browser_tape)
            directories = (directory, *(Path(p).resolve(strict=True) for p in browser_segments))
            if any(not p.is_relative_to(pilot) for p in (*directories, remux_receipt)):
                raise ValueError('vehicle_replay_browser_tape_scope')
            metadata = [p / 'result.json' for p in directories]
            query_hashes.update({p: file_sha(p) for p in (*metadata, remux_receipt)})
            if browser_segments:
                exact = browser_segment_frames(directories, remux_receipt, capture, query['queryVideoSha256'])
                query['browserTapeSegmentsSha256'] = [query_hashes[p] for p in metadata]
            else:
                exact = browser_tape_frames(directory, remux_receipt, capture, query['queryVideoSha256'])
                query['browserTapeSha256'] = query_hashes[metadata[0]]
            if tape_opencv_control:
                indices = {row['index'] for row, _ in exact}
                frames = filter_replay_frames(frames, indices)
            else:
                frames.close()
                frames = exact
            query['jpegOrigin'] = 'opencv_same_tape_indices' if tape_opencv_control else 'chromium_recorded_playback'
    if capture.geometry[0] * reference.geometry[1] != capture.geometry[1] * reference.geometry[0]:
        raise ValueError('vehicle_replay_aspect_mismatch')
    alternative = selected['binding']['alternative_id']
    # Explicit finite source trees; large reconstruction databases are excluded.
    sources = [job / 'control.json', job / 'state.json', job / 'navigation/active.json',
               job / 'prepared/reconstruction-input.json']
    if speed_mode == 'recorded_hud':
        sources.extend(job / 'vehicle-speed-reference' / name for name in ('COMPLETE', 'receipt.json', 'profile.json'))
    attachment = {nav / REVIEW, nav / DESCRIPTORS}
    for directory in (job / 'input', nav, job / 'alternatives' / alternative):
        for path in directory.rglob('*'):
            if path.is_symlink() or getattr(path, 'is_junction', lambda: False)():
                raise ValueError('fixture_link')
            if path.is_file() and not (observer == 'baseline' and path in attachment):
                sources.append(path)
    if observer == 'attached' and not attachment.issubset(sources):
        raise ValueError('vehicle_replay_observer_attachment_required')
    if len(sources) > 1000 or sum(p.stat().st_size for p in sources) > 1024**3:
        raise ValueError('fixture_copy_quota')
    output.mkdir(parents=True)
    if shutil.disk_usage(output).free < 2 * 1024**3:
        raise ValueError('vehicle_replay_disk_reserve')
    hashes = {}
    tracker_override = nullcontext()
    if causal_shortlist:
        from motor_worker import route_confirmation
        from scripts.pilot import route_causal_retrieval

        tracker = route_causal_retrieval.MeasuredArcReferenceLocalizer
        implementation = Path(route_causal_retrieval.__file__)
        query_hashes[implementation] = file_sha(implementation)
        tracker_override = patch.object(route_confirmation, 'ReferenceLKConfirmationLocalizer',
                                        partial(tracker, start_mode=start_mode))
    with TemporaryDirectory(prefix='fixture-', dir=output) as fixture, closing(frames):
        identity, key = secrets.token_hex(16), secrets.token_hex(32)
        target = Path(fixture) / identity
        for source in sources:
            copy_checked(source, target / source.relative_to(job), job, hashes)
        with tracker_override:
            rows, skipped, recovery_policy = replay_http(target, key, active, expected, capture.geometry,
                frames, excluded, from_seconds, max_seconds, start_mode, speed_mode, max_speed_kmh,
                observer, cadence_hz, **({'latest_frame': True} if latest_frame else {}))
    if any(file_sha(job / name) != sha for name, sha in hashes.items()):
        raise RuntimeError('vehicle_replay_source_changed')
    if any(file_sha(path) != sha for path, sha in query_hashes.items()):
        raise RuntimeError('vehicle_replay_query_changed')
    if causal_shortlist:
        if any(row['verificationPolicy'] != tracker.verification_policy for row in rows):
            raise RuntimeError('vehicle_replay_causal_shortlist_not_exercised')
        query['referenceSearchSha256'] = query_hashes[implementation]
    schema = 'sphere-vehicle-http-replay-v1' if observer is None else 'sphere-observer-http-replay-v1'
    report = dict(schema=schema, physicalActions=0, openLoop=True,
                  browserTransportTested=False, liveServiceUsed=False, arrivalProven=False,
                  motionFeedback=False, source=expected, sourceUnchanged=True, sourceHashes=hashes,
                  query=query, windowSeconds=[from_seconds, max_seconds], excludedReferenceFrames=len(excluded),
                  replayMode='vehicle' if observer is None else f'observer_{observer}',
                  dispatchPolicy='latest_presentation' if latest_frame else 'ordered_source',
                  cadenceHz=cadence_hz, descriptorRecoveryPolicy=recovery_policy,
                  observations=len(rows), skippedLate=skipped,
                  timelyLocalized=sum(row['pose']['state'] == 'localized' and not row['queryExpired'] for row in rows),
                  sourceTimelyLocalized=sum(row['pose']['state'] == 'localized' and not row['sourceExpired']
                                            for row in rows),
                  sourceExpiredObservations=sum(row['sourceExpired'] for row in rows),
                  methodCounts=dict(Counter(row['method'] for row in rows)),
                  poseCounts=dict(Counter(row['pose']['state'] for row in rows)),
                  poseReasons=dict(Counter(row['pose']['reason'] for row in rows)), samples=rows)
    if observer is None:
        first_terminal = next((dict(seconds=row['seconds'], phase=row['vehicle']['phase'],
            reason=row['vehicle']['reason'], progressFraction=row['vehicle']['progressFraction'])
            for row in rows if row['vehicle']['phase'] in ('arrived', 'stopped')), None)
        report.update(speedMode=speed_mode, maxSpeedKmh=max_speed_kmh, firstTerminalPlan=first_terminal,
            speedCounts=dict(Counter(row['speedObservation']['status'] for row in rows)),
            planReasons=dict(Counter(row['vehicle']['reason'] for row in rows)),
            continuity=summarize_vehicle_replay_continuity(rows, from_seconds, max_seconds))
    (output / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return report


def filter_replay_frames(frames, indices):
    with closing(frames):
        for row, frame in frames:
            if row['index'] in indices:
                yield row, frame


def replay_http(target, key, active, expected, geometry, frames, excluded, from_seconds, max_seconds,
                start_mode, speed_mode, max_speed_kmh, observer, cadence_hz, *, latest_frame=False):
    import cv2 as cv
    from motor_worker.route_descriptor_recovery import DESCRIPTOR_RECOVERY_POLICY
    from scripts.pilot.reconstruction_service import BoundedServer, Jobs, handler

    control_path = target / 'control.json'
    control = json.loads(control_path.read_bytes())
    control['key_sha256'] = hashlib.sha256(key.encode()).hexdigest()
    control_path.write_text(json.dumps(control), encoding='utf-8')
    # The original cancellation fence is inode-bound. The new fixture has no
    # parent CANCEL and receives its own equivalent baseline, never a hardlink.
    intent_path = target / 'navigation' / active / 'intent.json'
    intent = json.loads(intent_path.read_bytes())
    intent['cancellationPolicy']['parentCancelAtIntent'] = None
    intent_path.write_text(json.dumps(intent), encoding='utf-8')
    # The fixture only calls navigation endpoints. Its worker executable is deliberately absent.
    jobs = Jobs(target.parent, target.parent / 'worker-disabled.exe')
    server = BoundedServer(('127.0.0.1', 0), BaseHTTPRequestHandler)
    server.RequestHandlerClass = handler(jobs, 'http://127.0.0.1:3015', server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    sid, epoch = secrets.token_hex(16), secrets.token_hex(16)

    def request(action, body=None, raw=None, sequence=None):
        headers = {'Origin': 'http://127.0.0.1:3015', 'X-Sphere-Reconstruction': '1', 'X-Job-Key': key}
        if raw is None:
            raw = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
        else:
            headers.update({'Content-Type': 'image/jpeg', 'X-Route-Session': sid,
                            'X-Capture-Epoch': epoch, 'X-Frame-Sequence': str(sequence), 'X-Walk-Motion': '0'})
        http_request = Request(f'http://127.0.0.1:{server.server_address[1]}/jobs/{target.name}/navigation/{action}',
                               data=raw, headers=headers)
        try:
            with urlopen(http_request, timeout=15) as response:
                return json.load(response)
        except HTTPError as error:
            with error:
                payload = error.read(512)
            try:
                reason = json.loads(payload).get('error', '')
            except (ValueError, AttributeError):
                reason = ''
            if (not isinstance(reason, str) or len(reason) > 80 or not reason.isascii()
                    or not reason.replace('_', '').isalnum()):
                reason = 'unknown'
            raise RuntimeError(f'vehicle_replay_http_{error.code}:{action}:{sequence}:{reason}') from None

    rows, skipped, opened = [], 0, False
    try:
        body = dict(id=sid, captureEpoch=epoch, width=geometry[0], height=geometry[1],
                    sceneConfirmed=True, expectedSource=expected)
        if observer is None:
            body.update(vehicleCameraAssumptionConfirmed=True, cameraFollowsBodyConfirmed=True,
                hudProfile='black_russia_scooter_v1', maxSpeedKmh=max_speed_kmh, cameraTracking=True,
                cameraControl='continuous_drag_v1', clientVersion='vehicle_live_v1', startMode=start_mode,
                speedMode=speed_mode)
        start = request('vehicle-start' if observer is None else 'start', body)
        opened = True
        recovery_policy = start.get('descriptorRecoveryPolicy')
        expected_policy = DESCRIPTOR_RECOVERY_POLICY if observer == 'attached' else None
        if (start['physicalActions'] != 0 or start['phase'] != 'observing'
                or start['id'] != sid or start['job'] != target.name or recovery_policy != expected_policy
                or observer is None and (start['speedMode'] != speed_mode or start['maxSpeedKmh'] != max_speed_kmh)):
            raise RuntimeError('vehicle_replay_scope')
        if latest_frame:
            from itertools import dropwhile, takewhile

            from scripts.pilot.check_vehicle_async_replay import VehicleReplayClient, run_schedule

            source_window = takewhile(lambda item: item[0]['relative_ticks_90k'] / 90000 <= max_seconds,
                                      dropwhile(lambda item: item[0]['relative_ticks_90k'] / 90000 < from_seconds,
                                                frames))
            client = VehicleReplayClient(server.server_address[1], target.name, key, sid, epoch,
                                         expected['geometry_sha256'])
            scheduled = run_schedule(source_window, primary=client.primary, from_seconds=from_seconds,
                                     max_seconds=max_seconds, cadence_hz=cadence_hz, excluded=excluded)
            rows, skipped = scheduled['samples'], scheduled['skippedLate']
            frames = ()
        wall, first, last = None, None, -1.0
        for row, image in frames:
            seconds = row['relative_ticks_90k'] / 90000
            if seconds > max_seconds:
                break
            if seconds < from_seconds or row['index'] in excluded or seconds - last < 1/cadence_hz - .005:
                continue
            if first is None:
                first, wall = seconds, time.perf_counter()
            due = wall + seconds - first
            delay = due - time.perf_counter()
            if delay < -.1:
                skipped += 1
                continue
            if delay > 0:
                time.sleep(delay)
            last = seconds
            presented = time.perf_counter()
            if isinstance(image, bytes):
                raw = image
            else:
                rgb = cv.resize(image.to_ndarray(format='rgb24'), (960, 540), interpolation=cv.INTER_AREA)
                ok, encoded = cv.imencode('.jpg', cv.cvtColor(rgb, cv.COLOR_RGB2BGR), [cv.IMWRITE_JPEG_QUALITY, 92])
                if not ok or len(encoded) > 384 * 1024:
                    raise ValueError('vehicle_replay_jpeg')
                raw = encoded.tobytes()
            sequence = len(rows) + 1
            sent = time.perf_counter()
            result = request('observe-jpeg', raw=raw, sequence=sequence)
            timing = observation_timing(presented, sent, time.perf_counter(), scheduled_at=due)
            if (result['physicalActions'] != 0 or result['jpegSha256'] != hashlib.sha256(raw).hexdigest()
                    or result['id'] != sid or result['captureEpoch'] != epoch or result['sequence'] != sequence
                    or result['geometrySha256'] != expected['geometry_sha256']):
                raise RuntimeError('vehicle_replay_scope_or_hash')
            sample = dict(index=row['index'], seconds=seconds, sourceTicks90k=row['relative_ticks_90k'],
                          sequence=sequence, jpegSha256=result['jpegSha256'], pose=result['pose'],
                          method=result['method'], verificationPolicy=result['verificationPolicy'],
                          computeMs=result['computeMs'], localizationDiagnostic=result['localizationDiagnostic'], **timing)
            if observer is None:
                sample.update(vehicle=result['vehicle'], speedObservation=result['speedObservation'])
            elif 'vehicle' in result or 'walk' in result:
                raise RuntimeError('vehicle_replay_observer_received_plan')
            rows.append(sample)
    finally:
        try:
            if opened:
                stopped = request('stop', dict(id=sid))
                if (stopped['phase'] != 'closed' or stopped['physicalActions'] != 0
                        or jobs.navigation.live_status()['phase'] != 'idle'):
                    raise RuntimeError('vehicle_replay_stop_unconfirmed')
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)
    if not rows or thread.is_alive():
        raise RuntimeError('vehicle_replay_incomplete')
    return rows, skipped, recovery_policy


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--job', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--diagnostic', nargs=3, type=Path, metavar=('VIDEO', 'INDEX', 'METADATA'))
    source.add_argument('--holdout', type=Path, help='directory of a validated browser-teach capture')
    parser.add_argument('--from-seconds', type=float, default=0, help='first source timestamp to observe')
    parser.add_argument('--max-seconds', type=float, default=15, help='last source timestamp to observe')
    parser.add_argument('--start-mode', choices=('beginning', 'recognized_route'), default='beginning')
    parser.add_argument('--speed-mode', choices=('visual_tempo_live_hud', 'recorded_hud'),
                        default='visual_tempo_live_hud')
    parser.add_argument('--max-speed-kmh', type=int, default=5)
    parser.add_argument('--observer', choices=('baseline', 'attached'),
                        help='Use the observer endpoint, with or without the existing reviewed attachment')
    parser.add_argument('--cadence-hz', choices=(5, 10, 15), type=int, default=10)
    parser.add_argument('--browser-tape', nargs=2, type=Path, metavar=('DIRECTORY', 'REMUX_RECEIPT'),
                        help='Replay exact Chromium playback JPEGs for the validated holdout capture')
    parser.add_argument('--browser-tape-segment', dest='browser_segments', action='append', type=Path, default=[],
                        help='Append a non-overlapping Chromium window bound to the same remux receipt')
    parser.add_argument('--tape-opencv-control', action='store_true',
                        help='Re-encode the same validated tape indices from the original capture with OpenCV')
    parser.add_argument('--causal-shortlist', action='store_true',
                        help='Evaluate measured arc-based reference selection in the isolated vehicle fixture')
    parser.add_argument('--latest-frame', action='store_true',
                        help='Send only the newest exact tape JPEG with one request in flight')
    args = parser.parse_args()
    result = run(args.job, args.output, diagnostic=args.diagnostic, holdout=args.holdout,
                 from_seconds=args.from_seconds, max_seconds=args.max_seconds, start_mode=args.start_mode,
                 speed_mode=args.speed_mode, max_speed_kmh=args.max_speed_kmh,
                 observer=args.observer, cadence_hz=args.cadence_hz, browser_tape=args.browser_tape,
                 tape_opencv_control=args.tape_opencv_control, browser_segments=args.browser_segments,
                 causal_shortlist=args.causal_shortlist, latest_frame=args.latest_frame)
    print(json.dumps({key: value for key, value in result.items() if key not in ('samples', 'sourceHashes')}))


if __name__ == '__main__':
    main()

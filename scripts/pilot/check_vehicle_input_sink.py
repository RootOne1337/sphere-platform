"""Exercise real vehicle HTTP and contact protocol against an in-memory sink."""
from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import shutil
import subprocess
import threading
from contextlib import closing
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Callable
from unittest.mock import patch

from scripts.pilot.check_route_full_replay import file_sha, query_provenance
from scripts.pilot.check_vehicle_http_replay import copy_checked
from scripts.pilot.route_cpu_runtime import initialize_route_cpu_runtime


@dataclass(frozen=True)
class MeasuredHoldout:
    input_path: Path
    route_sha256: str
    geometry_sha256: str
    provider_factory: Callable


def prepare_frames(capture, excluded, directory, *, cadence_hz=10):
    import cv2 as cv
    from motor_worker.browser_teach import decoded_browser

    directory.mkdir()
    frames, last = [], -1.
    with closing(decoded_browser(capture)) as decoded:
        for row, image in decoded:
            seconds = row['relative_ticks_90k'] / 90000
            if seconds > 6:
                break
            if row['index'] in excluded or seconds - last < 1 / cadence_hz - .005:
                continue
            rgb = cv.resize(image.to_ndarray(format='rgb24'), (960, 540), interpolation=cv.INTER_AREA)
            ok, encoded = cv.imencode('.jpg', cv.cvtColor(rgb, cv.COLOR_RGB2BGR), [cv.IMWRITE_JPEG_QUALITY, 92])
            if not ok or not 100 <= len(encoded) <= 384 * 1024:
                raise ValueError('vehicle_sink_frame_quota')
            path = directory / f"{row['index']}.jpg"
            path.write_bytes(encoded.tobytes())
            frames.append(dict(index=row['index'], seconds=seconds, path=str(path)))
            last = seconds
    if not 20 <= len(frames) <= 65:
        raise ValueError('vehicle_sink_frame_count')
    return frames


def exercise(fixture, active, key, expected, capture, frames, *, experimental=False):
    from scripts.pilot.reconstruction_service import BoundedServer, Jobs, handler

    control_path = fixture / 'control.json'
    control = json.loads(control_path.read_bytes())
    control['key_sha256'] = hashlib.sha256(key.encode()).hexdigest()
    control_path.write_text(json.dumps(control), encoding='utf-8')
    intent_path = fixture / 'navigation' / active / 'intent.json'
    intent = json.loads(intent_path.read_bytes())
    # Copy the cancellation baseline to the new directory's identity.
    intent['cancellationPolicy']['parentCancelAtIntent'] = None
    intent_path.write_text(json.dumps(intent), encoding='utf-8')
    jobs = Jobs(fixture.parent, fixture.parent / 'worker-disabled.exe')
    script = Path(__file__).with_suffix('.cjs')
    with BoundedServer(('127.0.0.1', 0), BaseHTTPRequestHandler) as server:
        port = server.server_address[1]
        origin = 'http://127.0.0.1:3015'
        server.RequestHandlerClass = handler(jobs, origin, port)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            inputs = dict(port=port, origin=origin, job=fixture.name, key=key, source=expected,
                          width=capture.geometry[0], height=capture.geometry[1], frames=frames,
                          experimental=experimental)
            result = subprocess.run(['node', str(script)], input=json.dumps(inputs), text=True,
                                    capture_output=True, timeout=45)
            if result.returncode != 0:
                raise RuntimeError(f'vehicle_sink_failed: {result.stderr.strip()}')
            if jobs.navigation.live_status()['phase'] != 'idle':
                raise RuntimeError('vehicle_sink_http_close_unconfirmed')
            return json.loads(result.stdout)
        finally:
            server.shutdown()
            thread.join(5)
            # Also release memory-mapped fixture files if the driver failed
            # before its HTTP stop or was terminated by the timeout.
            live = jobs.navigation.live_status()
            if live['phase'] == 'observing':
                jobs.navigation.stop_live(fixture, {'id': live['id']})


def run(job, output, *, measured_holdout=None):
    initialize_route_cpu_runtime()
    from motor_worker.browser_teach import validate_browser
    from motor_worker.route_reference_lk import ReferenceLKRoute
    from scripts.pilot.resource_guard import windows_memory
    from scripts.pilot.route_preparation_source import attempt_cancelled, attempt_source, public_source

    pilot = Path.cwd().resolve() / '.local-pilot'
    job, output = Path(job).resolve(strict=True), Path(output).resolve()
    if (job.parent != pilot / 'reconstruction-jobs' or output.exists() or output == pilot
            or not output.is_relative_to(pilot) or output.is_relative_to(job.parent)
            or job.is_relative_to(output) or shutil.disk_usage(pilot).free < 2 * 1024**3
            or windows_memory()['availableRamBytes'] < 4.75 * 1024**3):
        raise ValueError('vehicle_sink_scope_or_resources')
    active_path = job / 'navigation/active.json'
    active = json.loads(active_path.read_bytes())['id']
    nav = active_path.parent / active
    selected = attempt_source(job, nav)
    if (selected['binding'] is None or selected['binding']['kind'] != 'alternative'
            or selected['binding']['runtime_family'] != 'reference_lk' or attempt_cancelled(job, nav)):
        raise ValueError('vehicle_sink_requires_active_reference_lk')
    expected = public_source(selected)
    capture = validate_browser(job / 'input')
    receipt = json.loads((nav / 'receipt.json').read_bytes())
    experimental = measured_holdout is not None
    query_hashes = {}
    query_capture = capture
    if experimental:
        holdout = Path(measured_holdout.input_path).resolve(strict=True)
        if (holdout.name != 'input' or holdout.parent.parent != job.parent
                or receipt['sha256'] != measured_holdout.route_sha256
                or expected['geometry_sha256'] != measured_holdout.geometry_sha256):
            raise ValueError('vehicle_sink_experimental_binding')
        query_capture = validate_browser(holdout)
        query_hashes = {holdout / name: file_sha(holdout / name)
                        for name in (*query_capture.originals, 'video.h264')}
    with closing(ReferenceLKRoute.load(nav / 'route.json', sha256=receipt['sha256'])) as route:
        query, excluded = query_provenance(capture, query_capture, route.source_frame_indices)
    if experimental and not query['distinctCaptureFiles']:
        raise ValueError('vehicle_sink_experimental_requires_distinct_capture')
    alternative = job / 'alternatives' / expected['alternativeId']
    sources = [job / 'control.json', job / 'state.json', active_path, job / 'prepared/reconstruction-input.json']
    directories = [job / 'input', nav, alternative]
    if not experimental:
        directories.append(job / 'vehicle-speed-reference')
    for directory in directories:
        for path in directory.rglob('*'):
            if path.is_symlink() or getattr(path, 'is_junction', lambda: False)():
                raise ValueError('vehicle_sink_fixture_link')
            if path.is_file():
                sources.append(path)
    if len(sources) > 1000 or sum(path.stat().st_size for path in sources) > 1024**3:
        raise ValueError('vehicle_sink_fixture_quota')

    hashes = {}
    try:
        with TemporaryDirectory(prefix='vehicle-sink-', dir=pilot) as directory:
            directory = Path(directory)
            fixture = directory / 'jobs' / secrets.token_hex(16)
            for source in sources:
                copy_checked(source, fixture / source.relative_to(job), job, hashes)
            if experimental:
                from motor_worker import route_confirmation
                from scripts.pilot.check_vehicle_measured_provider import experiment_tracker

                invocations = []
                tracker = experiment_tracker(measured_holdout.provider_factory, cache_sha=receipt['cache_sha256'],
                                             geometry_sha=expected['geometry_sha256'], invocations=invocations)
                frames = prepare_frames(query_capture, excluded, directory / 'jpeg', cadence_hz=5)
                with patch.object(route_confirmation, 'ReferenceLKConfirmationLocalizer', tracker):
                    checks = exercise(fixture, active, secrets.token_hex(32), expected, query_capture, frames,
                                      experimental=True)
                observed = {row['sequence']: row for row in checks['observations']}
                if not invocations or any(observed[call['sequence']]['rgbSha256'] != call['rgbSha256']
                                          for call in invocations):
                    raise RuntimeError('vehicle_sink_experimental_observation_binding')
                checks['providerInvocations'] = len(invocations)
            else:
                fixture_capture = validate_browser(fixture / 'input')
                frames = prepare_frames(fixture_capture, excluded, directory / 'jpeg')
                checks = exercise(fixture, active, secrets.token_hex(32), expected, fixture_capture, frames)
    finally:
        if any(file_sha(job / name) != sha for name, sha in hashes.items()):
            raise RuntimeError('vehicle_sink_source_changed')
        if any(file_sha(path) != sha for path, sha in query_hashes.items()):
            raise RuntimeError('vehicle_sink_query_changed')
    result = dict(schema='sphere-vehicle-http-input-sink-v1', source=expected, routeSha256=receipt['sha256'],
                  query=query, referenceFramesExcluded=len(excluded), sourceUnchanged=True,
                  physicalActions=0, simulatedContactAcknowledgements=True, browserComponentUsed=False,
                  experimentalMeasuredProvider=experimental, precomputedPosesUsed=False,
                  recordedFramesScheduledAtMediaCadence=experimental,
                  feedbackFromAcknowledgedContacts=True, motionChangesImages=False, closedLoopDriving=False,
                  browserTransportTested=False, arrivalProven=False, liveServiceUsed=False, **checks)
    output.mkdir(parents=True)
    (output / 'result.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--job', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    report = run(args.job, args.output)
    print(json.dumps({key: value for key, value in report.items() if key != 'observations'}))

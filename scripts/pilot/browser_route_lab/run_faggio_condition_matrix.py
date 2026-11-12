"""Run a condition plan against one frozen Faggio recording and controller."""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from scripts.pilot.atomic_json import write_json
from scripts.pilot.resource_guard import GIB, windows_memory

REPO = Path(__file__).resolve().parents[3]
START_INTERVAL = 8
POLL_INTERVAL = 2
TERMINAL_SUCCESS = 'vehicle_camera_trace_end_confirmed'
RENDERER_NOT_DELIVERED = 'ValueError: Expected one delivery of the pinned renderer, observed 0'
RESERVED_OPTIONS = ('--output', '--live-hour', '--live-weather', '--help')
PATH_OPTIONS = frozenset(('--job', '--record', '--renderer', '--parent-record', '--next-job', '--renderer-fallback'))


def load_plan(path):
    scenarios = json.loads(path.read_text(encoding='utf-8-sig'))['scenarios']
    if not isinstance(scenarios, list) or not scenarios:
        raise ValueError('A plan requires a nonempty scenarios list')
    ordered = {}
    for item in scenarios:
        hour, weather = item['hour'], item['weatherId']
        if (type(hour) not in (int, float) or not math.isfinite(hour) or not 0 <= hour < 24
                or type(weather) is not int or not 0 <= weather < 100 or item['headlights'] is not False):
            raise ValueError('Use an hour in [0, 24), a two-digit weather ID and headlights=false')
        minute = round(hour * 60)
        if not math.isclose(hour * 60, minute, abs_tol=1e-7):
            raise ValueError('Scenario times must use whole minutes')
        key = f't{minute // 60:02d}{minute % 60:02d}-w{weather:02d}'
        if item['id'] != key or key in ordered or minute >= 24 * 60:
            raise ValueError(f'Invalid or duplicate scenario ID: {item["id"]}')
        ordered[key] = item
    return ordered


def read_progress(path):
    try:
        return json.loads((path / 'progress.json').read_bytes())
    except (FileNotFoundError, PermissionError, json.JSONDecodeError):
        return {}


def comparable_arguments(arguments):
    """Keep option order and values while normalizing path spellings on resume."""
    normalized = []
    pending_path = False
    for value in arguments:
        if pending_path:
            path = Path(value)
            normalized.append(str((REPO / path).resolve()))
            pending_path = False
            continue
        option, equals, operand = value.partition('=')
        if option in PATH_OPTIONS:
            normalized.append(option)
            if equals:
                normalized.append(str((REPO / Path(operand)).resolve()))
            else:
                pending_path = True
        else:
            normalized.append(value)
    return normalized


def outcome(progress, return_code):
    phase = progress.get('phase')
    if return_code not in (0, None) or not progress.get('completeEvidence') or phase in ('error', 'running', 'setup', None):
        return 'execution_error'
    return 'finished' if phase == TERMINAL_SUCCESS else 'route_stopped'


def final_observation(progress):
    rows = progress.get('observations') or []
    if not rows:
        return {}
    return dict(seconds=rows[-1].get('seconds'), observations=len(rows), progress=max(
        (row['referenceProgressFraction'] for row in rows if row.get('referenceProgressFraction') is not None),
        default=None))


def process_exists(pid):
    if os.name == 'nt':
        kernel = ctypes.WinDLL('kernel32.dll', use_last_error=True)
        kernel.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        kernel.WaitForSingleObject.restype = ctypes.c_uint32
        kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
        handle = kernel.OpenProcess(0x00100000, False, pid)
        if not handle:
            return ctypes.get_last_error() != 87
        try:
            return kernel.WaitForSingleObject(handle, 0) != 0
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def available_to_start(path, *, active_workers=0):
    if shutil.disk_usage(path).free < 2 * GIB:
        return 'workspace disk has less than 2 GiB free'
    if os.name != 'nt':
        return None
    try:
        memory = windows_memory()
    except OSError as error:
        return str(error)
    used, limit = memory['committedBytes'], memory['commitLimitBytes']
    # A second renderer can allocate several GiB after its page first reports
    # ready. Keep that reserve when other matrix workers are already running.
    reserve_gib = 5 if active_workers else 1
    if not limit or used + reserve_gib * GIB >= .90 * limit:
        return f'Windows commit has less than {reserve_gib} GiB before the 90% limit'
    if memory['availableRamBytes'] < 4 * GIB:
        return 'Windows physical memory has less than 4 GiB available'
    return None


@contextmanager
def exclusive_launcher(path):
    with path.open('a+b') as lock:
        lock.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ValueError('A launcher already owns this matrix directory') from error
        yield


def launch(runs, scenarios, follow_args, *, parallelism, retry_errors=False):
    launcher = runs / '_launcher'
    launcher.mkdir(parents=True, exist_ok=True)
    with exclusive_launcher(launcher / 'launcher.lock'):
        return _run(runs, launcher, scenarios, follow_args, parallelism=parallelism, retry_errors=retry_errors)


def _run(runs, launcher, scenarios, follow_args, *, parallelism, retry_errors):
    pending, active, results = [], {}, {}
    state_path = launcher / 'state.json'
    previous = json.loads(state_path.read_bytes()) if state_path.is_file() else {}
    if comparable_arguments(previous.get('followArgs', follow_args)) != comparable_arguments(follow_args):
        raise ValueError('Frozen Faggio arguments differ. Use a separate matrix directory.')
    previous_cases = previous.get('scenarios', {})

    def publish():
        write_json(state_path, dict(scenarios=previous_cases | results, parallelism=parallelism,
                                    followArgs=follow_args))

    for key, scenario in scenarios.items():
        destination = runs / key
        previous_case = previous_cases.get(key, {})
        prior_pid = previous_case.get('pid') if previous_case.get('status') == 'running' else None
        if type(prior_pid) is int and prior_pid > 0 and process_exists(prior_pid):
            results[key] = previous_case
            continue
        if destination.exists():
            receipt = read_progress(destination)
            state = outcome(receipt, previous_case.get('exitCode'))
            if receipt.get('phase') in ('setup', 'running') and not previous_case:
                results[key] = dict(status='running', phase=receipt['phase'], existing=True)
                continue
            if state == 'execution_error' and retry_errors:
                archive = launcher / 'archive'
                archive.mkdir(exist_ok=True)
                destination.rename(archive / f'{key}-{uuid4().hex[:10]}')
            else:
                results[key] = dict(previous_case, status=state, phase=receipt.get('phase'), existing=True,
                                    **final_observation(receipt))
                continue
        results[key] = dict(status='queued')
        pending.append((key, scenario))
    publish()
    earliest_start, last_status = 0., 0.
    renderer_unavailable = False
    while pending or active:
        for key, process in list(active.items()):
            if (code := process.poll()) is None:
                continue
            del active[key]
            receipt = read_progress(runs / key)
            state = outcome(receipt, code)
            results[key].update(status=state, phase=receipt.get('phase'), exitCode=code,
                                **final_observation(receipt))
            renderer_unavailable |= (
                state == 'execution_error' and receipt.get('failure') == RENDERER_NOT_DELIVERED
                and (receipt.get('conditions') or {}).get('startupStage') == 'conditions'
            )
            print(f'{key}: {state} ({receipt.get("phase")}, exit {code})', flush=True)
            publish()

        if renderer_unavailable and pending:
            reason = 'The expected renderer was not delivered. Inspect the deployed renderer before resuming.'
            for key, _ in pending:
                results[key].update(status='deferred', reason=reason)
            print(f'{len(pending)} scenarios deferred: {reason}', flush=True)
            pending.clear()
            publish()

        now = time.monotonic()
        if pending and len(active) < parallelism and now >= earliest_start:
            blocked = available_to_start(runs, active_workers=len(active))
            if blocked and not active:
                for key, _ in pending:
                    results[key].update(status='deferred', reason=blocked)
                print(f'{len(pending)} scenarios deferred: {blocked}. Rerun to resume.', flush=True)
                pending.clear()
                publish()
            elif not blocked:
                key, item = pending.pop(0)
                log = launcher / f'{key}-{uuid4().hex[:10]}.log'
                command = [sys.executable, '-u', '-m', 'scripts.pilot.browser_route_lab.follow_faggio', *follow_args,
                           '--output', str(runs / key), '--live-hour', str(item['hour']),
                           '--live-weather', str(item['weatherId'])]
                with log.open('xb') as stream:
                    try:
                        process = subprocess.Popen(command, cwd=REPO, stdout=stream, stderr=subprocess.STDOUT,
                                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                    except OSError as error:
                        results[key].update(status='execution_error', log=log.name, reason=str(error))
                        print(f'{key}: launch error: {error}', flush=True)
                    else:
                        active[key] = process
                        results[key].update(status='running', pid=process.pid, log=log.name,
                                            activeWorkersAtStart=len(active))
                        print(f'{key}: started (pid {process.pid})', flush=True)
                earliest_start = now + START_INTERVAL
                publish()

        if active and now - last_status >= 30:
            for key in active:
                progress = read_progress(runs / key)
                latest = progress.get('latest') or {}
                results[key].update(phase=progress.get('phase'), seconds=latest.get('seconds'),
                                    progress=latest.get('referenceProgressFraction'))
            last_status = now
            publish()
        if pending or active:
            time.sleep(POLL_INTERVAL)
    print(json.dumps({key: result['status'] for key, result in results.items()}), flush=True)
    return int(any(result['status'] in ('deferred', 'execution_error', 'running') for result in results.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--runs', type=Path, required=True)
    parser.add_argument('--parallelism', type=int, choices=range(1, 5), default=2)
    parser.add_argument('--only', action='append', help='Run only this scenario ID, repeat to select several')
    parser.add_argument('--retry-errors', action='store_true', help='Archive an existing incomplete/error attempt first')
    parser.add_argument('follow_args', nargs=argparse.REMAINDER, help='Frozen follow_faggio arguments after --')
    args = parser.parse_args()
    runs = args.runs.resolve()
    if not runs.is_relative_to(REPO / '.local-pilot') or runs == REPO / '.local-pilot':
        parser.error('Use a dedicated local-pilot matrix directory')
    follow_args = args.follow_args[1:] if args.follow_args[:1] == ['--'] else args.follow_args
    if not follow_args or any(option.startswith('--') and any(reserved.startswith(option.split('=', 1)[0])
                             for reserved in RESERVED_OPTIONS) or option == '-h' for option in follow_args):
        parser.error('Supply frozen arguments after -- without output or live condition options')
    try:
        plan = load_plan(args.plan)
        if args.only:
            plan = {key: plan[key] for key in args.only}
        return launch(runs, plan, follow_args, parallelism=args.parallelism, retry_errors=args.retry_errors)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    raise SystemExit(main())

"""Verify one recorded multi-contact gesture against independent Android View readback.

The native JSON has schema sphere-touch-canary-native-v1, the launch nonce,
commands (sequence, gesture, action, pointer_id), and receipts (original parsed
shared_input_status messages, one APPLIED per command and a final CLOSED).
The View JSON is the receiver's latest-multitouch.json from the same launch.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

from motor_worker.protocol import integer, message

NATIVE_SCHEMA = 'sphere-touch-canary-native-v1'
MAX_JSON_BYTES = 32 * 1024
MAX_EVENTS = 32
MAX_UPTIME = 2**53 - 1
MAX_WINDOW_MS = 30_000
MAX_EVENT_DELAY_MS = 250
DOWN, UP, MOVE, CANCEL, POINTER_DOWN, POINTER_UP = 0, 1, 2, 3, 5, 6
COMMAND_FIELDS = {'sequence', 'gesture', 'action', 'pointer_id'}
BINDING_FIELDS = ('session_id', 'owner', 'capture_epoch')
RECEIPT_FIELDS = COMMAND_FIELDS | set(BINDING_FIELDS) | {
    'type', 'contact_protocol', 'max_pointers', 'outcome', 'device_uptime_ms',
}
VIEW_FIELDS = {
    'nonce', 'startedUptimeMs', 'activeIds', 'peakPointerCount', 'totalEvents', 'invalidEvents', 'droppedEvents', 'events',
}
EVENT_FIELDS = {
    'ordinal', 'action', 'actionIndex', 'pointerCount', 'pointers', 'downTimeUptimeMs',
    'eventTimeUptimeMs', 'receivedUptimeMs', 'valid',
}


def _shape(value, fields):
    return type(value) is dict and value.keys() == fields


def _token(value, pattern):
    return type(value) is str and re.fullmatch(pattern, value) is not None


def _native_evidence(native, started):
    commands, receipts = native['commands'], native['receipts']
    if (type(commands) is not list or not 5 <= len(commands) <= MAX_EVENTS
            or type(receipts) is not list or len(receipts) != len(commands) + 1):
        raise ValueError('touch_canary_native_quota')
    if any(not _shape(row, RECEIPT_FIELDS) for row in receipts):
        raise ValueError('touch_canary_native_receipt')
    binding = tuple(receipts[0][key] for key in BINDING_FIELDS)
    if not all(_token(value, pattern) for value, pattern in zip(
            binding, (r'[A-Za-z0-9_-]{1,128}', r'[a-f0-9]{32}', r'[a-f0-9-]{32,36}'))):
        raise ValueError('touch_canary_native_binding')
    at = started
    for row in receipts:
        if (tuple(row[key] for key in BINDING_FIELDS) != binding or row['type'] != 'shared_input_status'
                or not integer(row['contact_protocol'], 1, 1) or not integer(row['max_pointers'], 3, 3)):
            raise ValueError('touch_canary_native_binding')
        if (not integer(row['sequence'], 0, 2**31 - 1) or not integer(row['gesture'], 0, 2**31 - 1)
                or not integer(row['action'], DOWN, CANCEL) or not integer(row['pointer_id'], -1, 2)
                or not integer(row['device_uptime_ms'], at, started + MAX_WINDOW_MS)):
            raise ValueError('touch_canary_native_receipt')
        at = row['device_uptime_ms']
    close = receipts[-1]
    if (close['outcome'], close['sequence'], close['gesture'], close['action'], close['pointer_id']) != (
            'closed', 0, 0, CANCEL, -1):
        raise ValueError('touch_canary_native_close')

    active = set()
    edges, moves = [], [[]]
    peak = sequence = 0
    gesture = commands[0].get('gesture') if type(commands[0]) is dict else None
    moved_together = False
    for index, (command, receipt) in enumerate(zip(commands, receipts)):
        if (not _shape(command, COMMAND_FIELDS) or not integer(command['sequence'], sequence + 1, 2**31 - 1)
                or not integer(command['gesture'], 1, 2**31 - 1) or command['gesture'] != gesture
                or not integer(command['action'], DOWN, MOVE) or not integer(command['pointer_id'], 0, 2)):
            raise ValueError('touch_canary_native_command')
        if receipt['outcome'] != 'applied' or any(receipt[key] != command[key] for key in COMMAND_FIELDS):
            raise ValueError('touch_canary_native_receipt')
        sequence = command['sequence']
        action, pointer, at = command['action'], command['pointer_id'], receipt['device_uptime_ms']
        if action == DOWN:
            if pointer in active or not active and index != 0:
                raise ValueError('touch_canary_native_edges')
            masked = POINTER_DOWN if active else DOWN
            active.add(pointer)
            peak = max(peak, len(active))
        else:
            if pointer not in active:
                raise ValueError('touch_canary_native_edges')
            if action == MOVE:
                moves[-1].append(at)
                moved_together |= len(active) >= 2
                continue
            masked = POINTER_UP if len(active) > 1 else UP
        edges.append((masked, pointer, frozenset(active), at))
        moves.append([])
        if action == UP:
            active.remove(pointer)
    if active or peak < 2 or not moved_together:
        raise ValueError('touch_canary_native_edges')
    return edges, moves, peak


def _verify_view(snapshot, edges, moves, peak):
    events, started = snapshot['events'], snapshot['startedUptimeMs']
    if (type(events) is not list or not 5 <= len(events) <= MAX_EVENTS
            or not integer(snapshot['totalEvents'], len(events), len(events))
            or not integer(snapshot['invalidEvents'], 0, 0) or not integer(snapshot['droppedEvents'], 0, 0)
            or snapshot['activeIds'] != [] or not integer(snapshot['peakPointerCount'], peak, peak)):
        raise ValueError('touch_canary_view_summary')

    active, seen_moves = set(), set()
    edge_index = move_count = 0
    event_at = received_at = started
    down_at = None
    for ordinal, row in enumerate(events, 1):
        if (not _shape(row, EVENT_FIELDS) or row['valid'] is not True or not integer(row['ordinal'], ordinal, ordinal)
                or type(row['pointers']) is not list or not integer(row['pointerCount'], 1, 3)
                or len(row['pointers']) != row['pointerCount']
                or not integer(row['actionIndex'], 0, row['pointerCount'] - 1)
                or not integer(row['action'], DOWN, POINTER_UP)):
            raise ValueError('touch_canary_view_event')
        if any(not _shape(point, {'id', 'x', 'y'}) or not integer(point['id'], 0, 2)
               or any(type(point[axis]) not in (int, float) or not -8192 <= point[axis] <= 8192 for axis in ('x', 'y'))
               for point in row['pointers']):
            raise ValueError('touch_canary_view_pointers')
        ids = [point['id'] for point in row['pointers']]
        if len(ids) != len(set(ids)):
            raise ValueError('touch_canary_view_pointers')
        action, event_time, received = row['action'], row['eventTimeUptimeMs'], row['receivedUptimeMs']
        if (not integer(event_time, event_at, started + MAX_WINDOW_MS)
                or not integer(received, max(event_time, received_at), event_time + MAX_EVENT_DELAY_MS)):
            raise ValueError('touch_canary_view_time')
        if ordinal == 1:
            down_at = event_time
        if not integer(row['downTimeUptimeMs'], down_at, down_at):
            raise ValueError('touch_canary_view_time')
        event_at, received_at = event_time, received
        if action == MOVE:
            # Only require one observable MOVE per commanded interval. Android can batch samples.
            if (set(ids) != active or row['actionIndex'] != 0 or not any(
                    0 <= applied_at - event_time <= MAX_EVENT_DELAY_MS for applied_at in moves[edge_index])):
                raise ValueError('touch_canary_view_move')
            seen_moves.add(edge_index)
            move_count += 1
            continue
        if edge_index == len(edges):
            raise ValueError('touch_canary_view_edges')
        masked, pointer, expected_ids, applied_at = edges[edge_index]
        if action != masked or ids[row['actionIndex']] != pointer or set(ids) != expected_ids:
            raise ValueError('touch_canary_view_edges')
        if not 0 <= applied_at - event_time <= MAX_EVENT_DELAY_MS:
            raise ValueError('touch_canary_view_time')
        edge_index += 1
        active = set(ids)
        if action in (UP, POINTER_UP):
            active.remove(pointer)
    if active or edge_index != len(edges) or seen_moves != {index for index, rows in enumerate(moves) if rows}:
        raise ValueError('touch_canary_view_incomplete')
    return move_count


def verify_delivery(snapshot, native, *, expected_nonce):
    """Return bounded counts if the receipts and the independent View agree."""
    if (not _shape(snapshot, VIEW_FIELDS) or not _shape(native, {'schema', 'nonce', 'commands', 'receipts'})
            or native['schema'] != NATIVE_SCHEMA):
        raise ValueError('touch_canary_schema')
    if (not _token(expected_nonce, r'[a-f0-9]{32}') or snapshot['nonce'] != expected_nonce
            or native['nonce'] != expected_nonce):
        raise ValueError('touch_canary_nonce')
    if not integer(snapshot['startedUptimeMs'], 0, MAX_UPTIME - MAX_WINDOW_MS - MAX_EVENT_DELAY_MS):
        raise ValueError('touch_canary_view_time')
    edges, moves, peak = _native_evidence(native, snapshot['startedUptimeMs'])
    view_moves = _verify_view(snapshot, edges, moves, peak)
    return dict(schema='sphere-touch-canary-delivery-v1', verified=True, nativeApplied=len(native['commands']),
                nativeClosed=True, viewEdges=len(edges), viewMoves=view_moves, peakPointerCount=peak)


def _read(path):
    with path.open('rb') as source:
        data = source.read(MAX_JSON_BYTES + 1)
    if len(data) > MAX_JSON_BYTES:
        raise ValueError('touch_canary_file_quota')
    return message(data.decode('utf-8'), MAX_JSON_BYTES, strict_numbers=True), hashlib.sha256(data).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True)
    parser.add_argument('--native', type=Path, required=True)
    parser.add_argument('--nonce', required=True)
    args = parser.parse_args()
    try:
        snapshot, snapshot_sha = _read(args.snapshot)
        native, native_sha = _read(args.native)
        report = verify_delivery(snapshot, native, expected_nonce=args.nonce)
    except OSError:
        parser.error('touch_canary_file_unavailable')
    except UnicodeError:
        parser.error('touch_canary_file_encoding')
    except ValueError as failure:
        parser.error(str(failure))
    print(json.dumps(dict(report, viewSha256=snapshot_sha, nativeSha256=native_sha)))


if __name__ == '__main__':
    main()

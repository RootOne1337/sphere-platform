import hashlib
import json
import sys

import pytest

from scripts.pilot.check_touch_canary_delivery import MAX_JSON_BYTES, main, verify_delivery

NONCE = 'a' * 32


@pytest.fixture
def artifacts():
    commands = [dict(sequence=sequence, gesture=7, action=action, pointer_id=pointer)
                for sequence, action, pointer in ((1, 0, 0), (3, 0, 1), (5, 2, 0), (6, 2, 1),
                                                  (9, 1, 0), (11, 2, 1), (12, 1, 1))]
    binding = dict(type='shared_input_status', session_id='test-session', owner='b' * 32,
                   capture_epoch='c' * 32, contact_protocol=1, max_pointers=3)
    receipts = [dict(binding, **command, outcome='applied', device_uptime_ms=at)
                for command, at in zip(commands, (1021, 1041, 1055, 1066, 1081, 1091, 1101), strict=True)]
    receipts.append(dict(binding, sequence=0, gesture=0, action=3, pointer_id=-1,
                         outcome='closed', device_uptime_ms=1110))
    native = dict(schema='sphere-touch-canary-native-v1', nonce=NONCE, commands=commands, receipts=receipts)
    observed = [
        (0, 0, [0], 1020), (5, 1, [0, 1], 1040), (2, 0, [1, 0], 1064),
        (6, 1, [1, 0], 1080), (2, 0, [1], 1090), (1, 0, [1], 1100),
    ]
    events = [dict(ordinal=ordinal, action=action, actionIndex=index, pointerCount=len(ids),
                   pointers=[dict(id=pointer, x=40.5 + pointer, y=100) for pointer in ids],
                   downTimeUptimeMs=1020, eventTimeUptimeMs=at, receivedUptimeMs=at + 2, valid=True)
              for ordinal, (action, index, ids, at) in enumerate(observed, 1)]
    snapshot = dict(nonce=NONCE, startedUptimeMs=1000, activeIds=[], peakPointerCount=2,
                    totalEvents=len(events), invalidEvents=0, droppedEvents=0, events=events)
    return snapshot, native


def test_view_edges_match_native_and_coalesced_moves(artifacts):
    assert verify_delivery(*artifacts, expected_nonce=NONCE) == dict(
        schema='sphere-touch-canary-delivery-v1', verified=True, nativeApplied=7, nativeClosed=True,
        viewEdges=4, viewMoves=2, peakPointerCount=2,
    )


@pytest.mark.parametrize(('source', 'path', 'value', 'reason'), [
    (0, ('nonce',), 'd' * 32, 'nonce'),
    (1, ('nonce',), 'd' * 32, 'nonce'),
    (1, ('receipts', 1, 'owner'), 'd' * 32, 'native_binding'),
    (1, ('receipts', 1, 'sequence'), 1, 'native_receipt'),
    (1, ('receipts', 1, 'gesture'), 8, 'native_receipt'),
    (1, ('receipts', 1, 'pointer_id'), 0, 'native_receipt'),
    (1, ('receipts', 1, 'outcome'), 'unknown', 'native_receipt'),
    (1, ('receipts', 2, 'device_uptime_ms'), 1039, 'native_receipt'),
    (1, ('commands', 1, 'sequence'), 1, 'native_command'),
    (1, ('receipts', -1, 'sequence'), 12, 'native_close'),
    (1, ('receipts', -1, 'outcome'), 'unknown', 'native_close'),
    (0, ('events', 3, 'actionIndex'), 0, 'view_edges'),
    (0, ('events', 3, 'action'), 3, 'view_edges'),
    (0, ('events', 3, 'pointerCount'), 1, 'view_event'),
    (0, ('events', 3, 'pointers', 1, 'id'), 1, 'view_pointers'),
    (0, ('events', 3, 'eventTimeUptimeMs'), 1063, 'view_time'),
    (0, ('events', 3, 'eventTimeUptimeMs'), 1082, 'view_time'),
    (0, ('events', 3, 'downTimeUptimeMs'), 1040, 'view_time'),
    (0, ('events', 3, 'receivedUptimeMs'), 1400, 'view_time'),
    (0, ('activeIds',), [1], 'view_summary'),
    (0, ('droppedEvents',), 1, 'view_summary'),
])
def test_incomplete_or_mismatched_evidence_fails_closed(artifacts, source, path, value, reason):
    row = artifacts[source]
    for step in path[:-1]:
        row = row[step]
    row[path[-1]] = value
    with pytest.raises(ValueError, match=f'touch_canary_{reason}'):
        verify_delivery(*artifacts, expected_nonce=NONCE)


def test_missing_view_move_interval_fails(artifacts):
    snapshot, _ = artifacts
    del snapshot['events'][2]
    for ordinal, row in enumerate(snapshot['events'], 1):
        row['ordinal'] = ordinal
    snapshot['totalEvents'] -= 1
    with pytest.raises(ValueError, match='touch_canary_view_incomplete'):
        verify_delivery(*artifacts, expected_nonce=NONCE)


def test_cli_hashes_inputs_and_rejects_oversized_json(artifacts, tmp_path, monkeypatch, capsys):
    view, native = tmp_path / 'view.json', tmp_path / 'native.json'
    view.write_text(json.dumps(artifacts[0]), encoding='utf-8')
    native.write_text(json.dumps(artifacts[1]), encoding='utf-8')
    monkeypatch.setattr(sys, 'argv', ['verify', '--snapshot', str(view), '--native', str(native), '--nonce', NONCE])
    main()
    report = json.loads(capsys.readouterr().out)
    assert report['viewSha256'] == hashlib.sha256(view.read_bytes()).hexdigest()
    assert report['nativeSha256'] == hashlib.sha256(native.read_bytes()).hexdigest()
    native.write_bytes(b' ' * (MAX_JSON_BYTES + 1))
    with pytest.raises(SystemExit) as failure:
        main()
    assert failure.value.code == 2
    assert 'touch_canary_file_quota' in capsys.readouterr().err

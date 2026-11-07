import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from scripts.pilot.check_vehicle_async_replay import VehicleReplayClient, run_schedule


def test_assist_http_ack_arrives_during_primary_without_lending_authority():
    assisted = threading.Event()
    first_primary_seen = threading.Event()
    job, key, session, epoch, geometry = 'a' * 32, 'b' * 64, 'c' * 32, 'd' * 32, 'e' * 64

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            raw = self.rfile.read(int(self.headers['Content-Length']))
            digest = hashlib.sha256(raw).hexdigest()
            sequence = int(self.headers['X-Frame-Sequence'])
            value = dict(id=session, captureEpoch=epoch, sequence=sequence, jpegSha256=digest, geometrySha256=geometry)
            assert self.headers['X-Job-Key'] == key
            assert self.headers['X-Route-Session'] == session and self.headers['X-Capture-Epoch'] == epoch
            if self.path.endswith('/assist-jpeg'):
                assert self.headers['X-Frame-Sha256'] == digest and self.headers['X-Geometry-Sha256'] == geometry
                assert 'X-Walk-Motion' not in self.headers
            else:
                assert self.path == f'/jobs/{job}/navigation/observe-jpeg'
                assert self.headers['X-Walk-Motion'] == '0'
                if not first_primary_seen.is_set():
                    first_primary_seen.set()
                    assert assisted.wait(1), 'the side lane must run while this response is held'
                    time.sleep(.01)
                value.update(pose={'state': 'unknown'}, method='not_attempted', verificationPolicy='fixture',
                             computeMs=0, localizationDiagnostic={}, vehicle={'reason': 'fixture_waiting'},
                             speedObservation={}, physicalActions=0, executionQualified=False, groundRoute=False)
            encoded = json.dumps(value).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    frames = [({'index': i, 'relative_ticks_90k': i * 3000}, bytes((255, 216, i)) + bytes(120))
              for i in range(24)]
    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            client = VehicleReplayClient(server.server_address[1], job, key, session, epoch, geometry)

            def assist(item, deadline):
                ack = client.assist(item, deadline)
                assisted.set()
                return ack

            report = run_schedule(frames, primary=client.primary, assist=assist, max_seconds=.77)
        finally:
            server.shutdown()
            worker.join(3)
    assert report['assistAcknowledgedDuringPrimary'] >= 1
    assert report['scheduling']['assistSubmittedWhilePrimaryPending'] >= 1
    assert all('pose' not in sample and 'vehicle' not in sample for sample in report['assistSamples'])
    assert all(sample['sequence'] == sample['index'] + 1 and not sample['sourceExpired']
               for sample in report['samples'])
    observed = [sample['sequence'] for sample in report['samples']]
    assert observed == sorted(set(observed))


def _fixed_frames():
    return [({'index': i, 'relative_ticks_90k': i * 4500}, bytes((255, 216, i)) + bytes(120))
            for i in range(10)]


def _pose_receipt():
    return dict(pose={'state': 'localized'}, method='fixture', verificationPolicy='fixture',
                computeMs=0, localizationDiagnostic={}, vehicle={'reason': 'fixture_waiting'}, speedObservation={})


def test_fixed_primary_preserves_exact_sequences_and_timing_in_both_arms():
    frames = _fixed_frames()
    plan = (1, 4, 8, 10)
    reports = []
    for assist in (None, lambda item, deadline: None):
        sent = []

        def primary(item, deadline):
            assert .215 <= deadline - time.perf_counter() <= .25
            sent.append((item.sequence, item.raw))
            return _pose_receipt()

        report = run_schedule(frames, primary=primary, assist=assist, max_seconds=.45,
                              fixed_primary_sequences=plan)
        assert sent == [(sequence, frames[sequence - 1][1]) for sequence in plan]
        assert [row['sourceTicks90k'] for row in report['samples']] == [(seq - 1) * 4500 for seq in plan]
        assert all((seq - 1) * 50 <= row['dispatchedAtMs'] <= (seq - 1) * 50 + 34.0001
                   for seq, row in zip(plan, report['samples']))
        assert not report['fixedPrimaryDrops'] and report['sourceTimelyLocalized'] == len(plan)
        assert {row['sequence'] for row in report['assistSamples']}.isdisjoint(plan)
        reports.append(report)
    assert reports[0]['fixedPrimaryPlanned'] == reports[1]['fixedPrimaryPlanned']
    assert reports[1]['assistCounts']['acknowledged'] > 0


def test_fixed_primary_reports_blocked_sequence_without_replacement():
    frames = _fixed_frames()
    sent = []

    def primary(item, deadline):
        sent.append(item.sequence)
        if item.sequence == 1:
            time.sleep(.27)
        return _pose_receipt()

    report = run_schedule(frames, primary=primary, assist=lambda item, deadline: None,
                          max_seconds=.45, fixed_primary_sequences=(1, 3, 9))
    assert sent == [1, 9]
    assert [row['sequence'] for row in report['samples']] == sent
    [dropped] = report['fixedPrimaryDrops']
    assert dropped['sequence'] == 3 and dropped['reason'] == 'primary_lane_busy'
    assert dropped['jpegSha256'] == hashlib.sha256(frames[2][1]).hexdigest()
    assert report['skippedLate'] == 1
    assert report['samples'][0]['sourceExpired'] and report['sourceTimelyLocalized'] == 1
    assert {row['sequence'] for row in report['assistSamples']}.isdisjoint({1, 3, 9})


@pytest.mark.parametrize('plan, options', [([], {}), ([True], {}), ([1, 1], {}), ([3, 1], {}), ([11], {}),
                                           ([2], {'excluded': [1]}), ([1], {'phase_seconds': .01})])
def test_fixed_primary_rejects_unbound_or_retimed_plan(plan, options):
    with pytest.raises(ValueError, match='async_fixture_fixed_primary_plan'):
        run_schedule(_fixed_frames(), primary=None, max_seconds=.45, fixed_primary_sequences=plan, **options)

import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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

import hashlib
import http.client
import json
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from scripts.pilot import image_route_workspace, reconstruction_service
from scripts.pilot.image_route_review import read_image_route_review
from scripts.pilot.reconstruction_service import Jobs, handler


def sha(data):
    return hashlib.sha256(data).hexdigest()


def fixture(job):
    source = job / "input"
    source.mkdir(parents=True)
    # Structurally sealed upload with synthetic access units. Lifecycle tests
    # inject the child; the browser importer tests cover the actual codec.
    units = [b"\x00\x00\x00\x01\x65", *([b"\x00\x00\x00\x01\x41"] * 3)]
    frames = b"".join(
        (json.dumps(dict(index=index, offset=sum(map(len, units[:index])), bytes=len(unit),
                         relative_ticks_90k=index * 3000, rtp_timestamp=index * 3000,
                         worker_observed_at_ms=1100 + index * 34, key=index == 0,
                         sha256=sha(unit))) + "\n").encode()
        for index, unit in enumerate(units)
    )
    inputs = (json.dumps(dict(stage="closed", at_ms=1300, sequence=0, gesture=0, action=3,
                              pointer_id=-1, outcome="closed", cancelled_pointers=[])) + "\n").encode()
    media = {"video.h264": b"".join(units), "frames.jsonl": frames, "inputs.jsonl": inputs}
    for name, content in media.items():
        (source / name).write_bytes(content)
    capture = "a" * 32
    epoch = "b68b9cf7-eefd-4572-80af-16a40b2d6c83"
    manifest = json.dumps(dict(
        schema="sphere-browser-teaching-v2", id=capture,
        config=dict(id=capture, device_id=epoch, capture_epoch=epoch,
                    width=64, height=48, source="direct_webrtc_h264"),
        started_at_ms=1000, finalized_at_ms=1400, complete=True, release_confirmed=True,
        failure=None, frames=len(units), events=1,
        files={name: dict(bytes=len(content), sha256=sha(content)) for name, content in media.items()},
    )).encode()
    (source / "manifest.json").write_bytes(manifest)
    (source / "COMPLETE").write_text(json.dumps({"manifest_sha256": sha(manifest)}), encoding="utf8")
    folder = job / "image-route-review"
    data = dict(
        schema="sphere-image-route-review-v1",
        scope="OFFLINE_SAME_RECORDING",
        source_manifest_sha256=sha(manifest),
        position_confirmed=False,
        arrival_confirmed=False,
        execution_qualified=False,
        reference_ticks_90k=[0, 9000],
        samples=[
            dict(
                source_index=1,
                ticks_90k=3000,
                raw_reference_ticks_90k=0,
                raw_score=0.8,
                sequence_reference_ticks_90k=0,
                sequence_status="reference_selected",
                sequence_score=0.7,
            ),
            dict(
                source_index=2,
                ticks_90k=6000,
                raw_reference_ticks_90k=9000,
                raw_score=0.5,
                sequence_reference_ticks_90k=None,
                sequence_status="ambiguous",
            ),
        ],
    )

    def publish(value, **receipt_overrides):
        folder.mkdir(exist_ok=True)
        body = json.dumps(value).encode()
        (folder / "review.json").write_bytes(body)
        receipt = dict(
            schema="sphere-image-route-review-receipt-v1",
            scope="DIAGNOSTIC_ONLY",
            execution_qualified=False,
            source_manifest_sha256=sha(manifest),
            review_sha256=sha(body),
            frames_sha256=sha(frames),
        )
        receipt.update(receipt_overrides)
        (folder / "receipt.json").write_text(json.dumps(receipt), encoding="utf8")
        return body

    return data, publish


def test_valid_review_has_exact_source_binding(tmp_path):
    data, publish = fixture(tmp_path)
    body = publish(data)
    assert read_image_route_review(tmp_path) == body


@pytest.mark.parametrize(
    "case",
    [
        "manifest",
        "frames",
        "tick",
        "index",
        "duplicate",
        "outside_ref",
        "nonfinite",
        "qualified",
        "extra",
        "bad_status",
        "score",
        "receipt",
        "cross_job",
    ],
)
def test_invalid_review_never_returned(tmp_path, case):
    job = tmp_path / "a"
    data, publish = fixture(job)
    if case == "tick":
        data["samples"][0]["ticks_90k"] = 3001
    if case == "index":
        data["samples"][0]["source_index"] = 4
    if case == "duplicate":
        data["samples"].append(dict(data["samples"][0]))
    if case == "outside_ref":
        data["reference_ticks_90k"] = [0, 9999]
    if case == "nonfinite":
        data["samples"][0]["raw_score"] = float("nan")
    if case == "qualified":
        data["execution_qualified"] = True
    if case == "extra":
        data["samples"][0]["html"] = "<script>bad</script>"
    if case == "bad_status":
        data["samples"][0]["sequence_status"] = "ambiguous"
    if case == "score":
        data["samples"][0]["raw_score"] = True
    publish(data, **({"execution_qualified": True} if case == "receipt" else {}))
    if case == "manifest":
        (job / "input/manifest.json").write_bytes(b"{}")
    if case == "frames":
        (job / "input/frames.jsonl").write_bytes(b"{}\n")
    if case == "cross_job":
        other = tmp_path / "b"
        fixture(other)
        (other / "input/manifest.json").write_bytes(
            (other / "input/manifest.json").read_bytes() + b" "
        )
        import shutil

        shutil.copytree(
            job / "image-route-review", other / "image-route-review", dirs_exist_ok=True
        )
        job = other
    with pytest.raises(ValueError):
        read_image_route_review(job)


def test_oversized_and_symlink_artifacts_fail_closed(tmp_path):
    data, publish = fixture(tmp_path)
    publish(data)
    path = tmp_path / "image-route-review/review.json"
    path.write_bytes(b"x" * (256 * 1024 + 1))
    with pytest.raises(ValueError, match="quota"):
        read_image_route_review(tmp_path)
    path.unlink()
    external = tmp_path / "external.json"
    external.write_bytes(b"{}")
    try:
        path.symlink_to(external)
    except OSError:
        pytest.skip("symlink unavailable")
    with pytest.raises(ValueError, match="path"):
        read_image_route_review(tmp_path)


def test_http_capability_and_missing_vs_partial(tmp_path):
    identity, key = "a" * 32, "b" * 64
    root = tmp_path / "jobs"
    root.mkdir()
    job = root / identity
    data, publish = fixture(job)
    body = publish(data)
    (job / "control.json").write_text(
        json.dumps({"key_sha256": sha(key.encode())}), encoding="utf8"
    )
    jobs = Jobs(root, tmp_path / "python.exe")
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler(jobs, "http://127.0.0.1:3015", 0))
    port = server.server_address[1]
    server.RequestHandlerClass = handler(jobs, "http://127.0.0.1:3015", port)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def get(capability):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        c.request(
            "GET",
            f"/jobs/{identity}/image-route-review",
            headers={"X-Sphere-Reconstruction": "1", "X-Job-Key": capability},
        )
        r = c.getresponse()
        out = (r.status, r.read())
        c.close()
        return out

    def health():
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        c.request("GET", "/health", headers={"X-Sphere-Reconstruction": "1"})
        r = c.getresponse()
        out = (r.status, json.loads(r.read()))
        c.close()
        return out

    try:
        status, state = health()
        assert status == 200 and state["live_session_active"] is False
        assert state["image_route_review_contract"] == "source_bound_offline_v1"
        jobs.navigation.clock = lambda: 10.0
        active = {"deadline": 11.0, "id": "private-session"}
        jobs.navigation.live = active
        state = health()[1]
        assert state["live_session_active"] is True and "id" not in state
        jobs.navigation.clock = lambda: 12.0
        assert health()[1]["live_session_active"] is False
        assert jobs.navigation.live is active  # health must not expire or archive it
        jobs.navigation.live = None
        assert get("wrong")[0] == 403
        assert get(key) == (200, body)
        (job / "image-route-review/receipt.json").unlink()
        assert get(key)[0] == 409
        (job / "image-route-review/review.json").unlink()
        (job / "image-route-review").rmdir()
        status, response = get(key)
        assert status == 404 and json.loads(response)["error"] == "image_route_review_not_found"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)


@pytest.fixture
def image_review_http(tmp_path, monkeypatch):
    jobs = Jobs(tmp_path / "jobs", tmp_path / "python.exe")
    children = []

    class Child:
        pid = 42
        ownership = {"policy": "test_owned"}

        def __init__(self):
            self.exited = threading.Event()
            self.returncode = None
            self.stopped = False

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            if not self.exited.wait(timeout):
                raise subprocess.TimeoutExpired("image-route-review", timeout)
            return self.returncode

        def finish(self, code):
            self.returncode = code
            self.exited.set()

        def stop(self, timeout=10):
            self.stopped = True
            self.finish(1)

        def close(self):
            pass

    def spawn(command, **kwargs):
        assert command[1:3] == ["-m", "scripts.pilot.image_route_builder"]
        assert "--detached" in command
        child = Child()
        children.append(child)
        return child

    monkeypatch.setattr(image_route_workspace, "spawn_owned", spawn)
    monkeypatch.setattr(image_route_workspace, "detached_admitted", lambda _: True)
    monkeypatch.setattr(image_route_workspace, "PYTHON", Path(__file__).resolve())
    monkeypatch.setattr(reconstruction_service, "collect", lambda _: {})
    monkeypatch.setattr(reconstruction_service, "evaluate", lambda *args, **kwargs: [])
    origin = "http://127.0.0.1:3015"
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler(jobs, origin, 0))
    port = server.server_address[1]
    server.RequestHandlerClass = handler(jobs, origin, port)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def request(method, path, key="b" * 64, body=None):
        headers = {"X-Sphere-Reconstruction": "1", "X-Job-Key": key, "Origin": origin}
        if method == "POST":
            headers["Content-Type"] = "application/json"
            body = json.dumps({} if body is None else body).encode()
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    try:
        yield jobs, request, children
    finally:
        for child in children:
            if child.poll() is None:
                child.finish(1)
        server.shutdown()
        server.server_close()
        thread.join(3)


def archived_job(jobs, identity="a" * 32):
    job = jobs.path(identity)
    data, publish = fixture(job)
    (job / "state.json").write_bytes(b'{"phase":"failed","error":"camera_geometry_degenerate"}')
    (job / "control.json").write_text(json.dumps(dict(
        key_sha256=sha(("b" * 64).encode()), mask="none", steps=3000, route_only=True,
    )), encoding="utf8")
    return job, data, publish


def wait_archive_phase(request, job, phase):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        status, body = request("GET", f"/jobs/{job.name}")
        assert status == 200
        archive = json.loads(body).get("image_route_review", {})
        if archive.get("phase") == phase:
            return archive
        time.sleep(0.01)
    pytest.fail(f"archive never reported {phase}")


def test_archive_post_is_explicit_source_bound_and_idempotent(image_review_http, monkeypatch):
    jobs, request, children = image_review_http
    job, data, publish = archived_job(jobs)
    path = f"/jobs/{job.name}/image-route-review"
    complete = job / "input/COMPLETE"
    seal = complete.read_bytes()
    original_state = (job / "state.json").read_bytes()
    assert request("GET", path)[0] == 404
    assert request("POST", path, key="c" * 64)[0] == 403
    complete.write_bytes(b'{"manifest_sha256":"mismatched"}')
    status, body = request("POST", path)
    assert (status, json.loads(body)["error"]) == (409, "image_route_source_incomplete")
    assert not children and not (job / "image-route-workspace").exists()
    complete.write_bytes(seal)
    monkeypatch.setattr(image_route_workspace, "detached_admitted", lambda _: False)
    status, body = request("POST", path)
    assert (status, json.loads(body)["error"]) == (503, "image_route_resources")
    assert not children and not (job / "image-route-workspace").exists()
    monkeypatch.setattr(image_route_workspace, "detached_admitted", lambda _: True)

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda _: request("POST", path), range(2)))
    assert all(status == 200 and json.loads(body)["phase"] in {"pending", "running"}
               for status, body in replies)
    assert len(children) == 1
    assert request("GET", path)[0] == 404
    published = publish(data)
    children[0].finish(0)
    assert wait_archive_phase(request, job, "ready")["execution_qualified"] is False
    assert request("GET", path) == (200, published)
    status, body = request("POST", path)
    assert status == 200 and json.loads(body)["phase"] == "ready"
    assert len(children) == 1 and (job / "state.json").read_bytes() == original_state
    assert not (job / "CANCEL").exists()


def test_foreground_job_preempts_only_owned_archive_worker(image_review_http):
    jobs, request, children = image_review_http
    job, _, _ = archived_job(jobs)
    other, _, _ = archived_job(jobs, "c" * 32)
    path = f"/jobs/{job.name}/image-route-review"
    other_path = f"/jobs/{other.name}/image-route-review"
    original_state = (job / "state.json").read_bytes()
    original_input = {file.name: file.read_bytes() for file in (job / "input").iterdir()}
    assert request("POST", path)[0] == 200
    wait_archive_phase(request, job, "running")
    workspace = job / "image-route-workspace"
    staging = workspace / ".image-route-review-building-detached"
    staging.mkdir()
    (staging / "partial.npz").write_bytes(b"owned staging")
    (workspace / "builder.lock").mkdir()
    unrelated = job / ".image-route-review-building-legacy"
    unrelated.mkdir()
    status, body = request("POST", other_path)
    assert (status, json.loads(body)["error"]) == (409, "image_route_busy")
    assert len(children) == 1 and children[0].poll() is None

    request_body = dict(id="d" * 32, key="e" * 64, steps=3000, mask="none")
    status, body = request("POST", "/jobs", body=request_body)
    assert status == 200 and json.loads(body)["phase"] == "uploading"
    assert wait_archive_phase(request, job, "cancelled")["execution_qualified"] is False
    assert children[0].stopped and children[0].poll() is not None
    assert not staging.exists() and not (workspace / "builder.lock").exists()
    assert unrelated.is_dir()
    assert (job / "image-route-workspace/CANCEL").is_file()
    assert not (job / "CANCEL").exists()
    assert (job / "state.json").read_bytes() == original_state
    assert {file.name: file.read_bytes() for file in (job / "input").iterdir()} == original_input
    status, body = request("POST", other_path)
    assert (status, json.loads(body)["error"]) == (409, "image_route_busy")
    assert len(children) == 1


def test_detached_archive_restart_keeps_terminal_route_state(tmp_path):
    root = tmp_path / "jobs"
    jobs = Jobs(root, tmp_path / "python.exe")
    job, _, _ = archived_job(jobs)
    main = job / "state.json"
    main.write_bytes(b'{"phase":"sparse_complete"}')
    workspace = job / "image-route-workspace"
    workspace.mkdir()
    (workspace / "DETACHED").touch()
    (workspace / "state.json").write_bytes(b'{"phase":"running"}')

    restarted = Jobs(root, tmp_path / "python.exe")
    assert restarted.status(job)["image_route_review"] == {
        "phase": "failed",
        "error": "image_route_service_restarted",
        "execution_qualified": False,
    }
    assert (workspace / "CANCEL").is_file()
    assert main.read_bytes() == b'{"phase":"sparse_complete"}'
    assert not (job / "CANCEL").exists()

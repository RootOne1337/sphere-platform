"""One owned CPU child for optional, source-bound image-route diagnostics.

This workspace never starts Android input or grants navigation authority. It is
serial with reconstruction so that feature extraction cannot race dense work.
An interrupted intent is reported, never silently retried by status/restart.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

from scripts.pilot.atomic_json import write_json
from scripts.pilot.route_owned_process import spawn_owned

ROOT = Path(__file__).resolve().parents[2]
PYTHON = ROOT / ".local-pilot/motor-worker-venv/Scripts/python.exe"
TERMINAL = {"ready", "failed", "cancelled", "unavailable"}
MAX_SECONDS = 185
MAX_LOG_BYTES = 4 * 1024**2


def _read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 4096:
        raise ValueError("image_route_workspace_state_invalid")
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError("image_route_workspace_state_invalid")
    return value


def read_status(job):
    folder = Path(job) / "image-route-workspace"
    if not os.path.lexists(folder):
        return None
    try:
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError("image_route_workspace_invalid")
        value = _read(folder / "state.json")
        phase = value.get("phase")
        if phase not in TERMINAL | {"running", "pending"}:
            raise ValueError("image_route_workspace_state_invalid")
        return {
            "phase": phase,
            "execution_qualified": False,
            **({"error": str(value["error"])[:80]} if value.get("error") else {}),
        }
    except (OSError, ValueError, TypeError):
        return {
            "phase": "failed",
            "error": "image_route_workspace_invalid",
            "execution_qualified": False,
        }


def settle_interrupted(job):
    """Called only at service startup; never restarts a previous worker."""
    status = read_status(job)
    if status and status["phase"] in {"pending", "running"}:
        # A child of the previous service can outlive its HTTP parent. Signal
        # its existing cooperative checkpoint before reporting interruption.
        folder = Path(job) / "image-route-workspace"
        (folder / "CANCEL").touch(exist_ok=True)
        if not (folder / "DETACHED").is_file():
            (Path(job) / "CANCEL").touch(exist_ok=True)
        write_json(
            Path(job) / "image-route-workspace/state.json",
            {"phase": "failed", "error": "image_route_service_restarted"},
        )


def _stop_owned(process, folder):
    (folder / "CANCEL").touch(exist_ok=True)
    for action, delay in ((None, 3), ("terminate", 2), ("kill", 2)):
        if process.poll() is not None:
            return
        try:
            if action:
                getattr(process, action)()
            process.wait(timeout=delay)
            return
        except subprocess.TimeoutExpired:
            continue


def existing_review(job):
    from scripts.pilot.image_route_review import read_image_route_review

    if os.path.lexists(job / "image-route-review"):
        try:
            read_image_route_review(job)
            return {"phase": "ready", "reused": True, "execution_qualified": False}
        except (OSError, ValueError, TypeError):
            return {
                "phase": "failed",
                "error": "image_route_existing_review_invalid",
                "execution_qualified": False,
            }
    return read_status(job)


def _claim(job, mask, check, *, detached=False):
    if job.is_symlink() or job.resolve(strict=True) != job.absolute():
        raise ValueError("image_route_workspace_path")
    if mask not in {"none", "avatar", "game"}:
        raise ValueError("image_route_workspace_mask")
    folder = job / "image-route-workspace"
    folder.mkdir()
    if detached:
        (folder / "DETACHED").touch(exist_ok=False)
    source = job / "input/manifest.json"
    if source.is_symlink() or not source.is_file() or not 0 < source.stat().st_size <= 65536:
        write_json(
            folder / "state.json", {"phase": "failed", "error": "image_route_source_invalid"}
        )
        return None
    manifest_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    check()
    with (folder / "intent.json").open("x", encoding="utf-8") as file:
        json.dump(
            {
                "schema": "sphere-image-route-intent-v1",
                "source_manifest_sha256": manifest_sha,
                "mask": mask,
                "maximum_seconds": MAX_SECONDS,
                "execution_qualified": False,
            },
            file,
        )
    write_json(folder / "state.json", {"phase": "pending"})
    return folder


def _command(interpreter, job, mask):
    return [str(interpreter), "-m", "scripts.pilot.image_route_builder", "--job", str(job), "--mask", mask]


def run_optional(job, mask, *, check=lambda: None, python=None, clock=time.monotonic):
    """Prepare diagnostics once before dense SfM using the caller's checkpoint."""
    from scripts.pilot.image_route_review import read_image_route_review

    job = Path(job)
    existing = existing_review(job)
    if existing is not None:
        return existing
    folder = _claim(job, mask, check)
    if folder is None:
        return read_status(job)
    interpreter = Path(python) if python is not None else PYTHON
    if interpreter.is_symlink() or not interpreter.is_file():
        write_json(
            folder / "state.json",
            {"phase": "unavailable", "error": "image_route_cpu_runtime_unavailable"},
        )
        return read_status(job)
    process = None
    caller_check_failed = False

    def caller_check():
        nonlocal caller_check_failed
        try:
            check()
        except BaseException:
            caller_check_failed = True
            raise

    began = clock()
    try:
        with (folder / "worker.log").open("xb") as log:
            process = subprocess.Popen(
                _command(interpreter, job, mask),
                cwd=ROOT,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        write_json(folder / "state.json", {"phase": "running"})
        while process.poll() is None:
            caller_check()
            reason = (
                "cancelled"
                if (job / "CANCEL").exists() or (folder / "CANCEL").exists()
                else "image_route_worker_timeout"
                if clock() - began >= MAX_SECONDS
                else "image_route_log_quota"
                if (folder / "worker.log").stat().st_size > MAX_LOG_BYTES
                else None
            )
            if reason:
                _stop_owned(process, folder)
                write_json(
                    folder / "state.json",
                    {"phase": "cancelled" if reason == "cancelled" else "failed", "error": reason},
                )
                return read_status(job)
            try:
                process.wait(timeout=0.25)
            except subprocess.TimeoutExpired:
                pass
        caller_check()
        if (job / "CANCEL").exists() or (folder / "CANCEL").exists():
            write_json(
                folder / "state.json",
                {"phase": "cancelled", "error": "image_route_preparation_cancelled"},
            )
        elif (folder / "worker.log").stat().st_size > MAX_LOG_BYTES:
            write_json(folder / "state.json", {"phase": "failed", "error": "image_route_log_quota"})
        elif process.returncode != 0:
            write_json(
                folder / "state.json", {"phase": "failed", "error": "image_route_worker_failed"}
            )
        else:
            read_image_route_review(job)
            write_json(folder / "state.json", {"phase": "ready"})
        return read_status(job)
    except BaseException as error:
        if process is not None:
            _stop_owned(process, folder)
        write_json(
            folder / "state.json",
            {
                "phase": "cancelled" if str(error) == "cancelled" else "failed",
                "error": "image_route_preparation_interrupted",
            },
        )
        if caller_check_failed or not isinstance(error, Exception):
            raise
        return read_status(job)


def detached_admitted(job):
    from scripts.pilot.image_route_builder import _measure, resource_findings

    try:
        return not resource_findings(_measure(job), admission=True)
    except (OSError, ValueError):
        return False


class DetachedImageReview:
    """Single archive worker owned by the HTTP service, outside the route job."""

    def __init__(self, job, folder, process):
        self.job, self.folder, self.process = job, folder, process
        self.deadline = time.monotonic() + MAX_SECONDS
        self.stop_reason = None

    @classmethod
    def launch(cls, job, mask):
        folder = _claim(job, mask, lambda: None, detached=True)
        if folder is None:
            return None
        if PYTHON.is_symlink() or not PYTHON.is_file():
            write_json(folder / "state.json", {"phase": "unavailable", "error": "image_route_cpu_runtime_unavailable"})
            return None
        process = None
        try:
            with (folder / "worker.log").open("xb") as log:
                write_json(folder / "state.json", {"phase": "running"})
                process = spawn_owned(
                    [*_command(PYTHON, job, mask), "--detached"], cwd=ROOT, stdin=subprocess.DEVNULL,
                    stdout=log, stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
                )
        except Exception:
            if process is None:
                write_json(folder / "state.json", {"phase": "failed", "error": "image_route_worker_start_failed"})
                return None
            # A failure closing the parent's log handle cannot orphan the
            # child. The service still adopts and watches the exact process.
        return cls(job, folder, process)

    def stop(self, reason):
        if self.stop_reason is None:
            self.stop_reason = reason
            try:
                (self.folder / "CANCEL").touch(exist_ok=True)
            except OSError:
                pass  # The owned process handle remains the stop authority.
        if self.process.poll() is None:
            try:
                self.process.wait(timeout=0.25)
            except subprocess.TimeoutExpired:
                self.process.stop(timeout=2)

    def poll(self):
        """Return true once the process is reaped and its status is published."""
        from scripts.pilot.image_route_builder import cleanup_detached
        from scripts.pilot.image_route_review import read_image_route_review

        if self.process.poll() is None:
            if self.stop_reason:
                self.stop(self.stop_reason)
            elif time.monotonic() >= self.deadline:
                self.stop("image_route_worker_timeout")
            elif (self.folder / "worker.log").stat().st_size > MAX_LOG_BYTES:
                self.stop("image_route_log_quota")
            else:
                return False
        self.process.close()
        try:
            cleanup_detached(self.job)
        except (OSError, ValueError):
            pass  # Keep the terminal outcome even if an external handle holds staging.
        result = {"phase": "failed", "error": self.stop_reason or "image_route_worker_failed"}
        if self.stop_reason in {"image_route_preempted", "image_route_preparation_cancelled"}:
            result["phase"] = "cancelled"
        if ((self.stop_reason is None and self.process.returncode == 0)
                or (self.job / "image-route-review").is_dir()):
            try:
                read_image_route_review(self.job)
                result = {"phase": "ready"}
            except (OSError, ValueError, TypeError):
                result["error"] = "image_route_worker_result_invalid"
        # A restart can fence the workspace independently of an old watcher.
        if (read_status(self.job) or {}).get("error") != "image_route_service_restarted":
            write_json(self.folder / "state.json", result)
        return True

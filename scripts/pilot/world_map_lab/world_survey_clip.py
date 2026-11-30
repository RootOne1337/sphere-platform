"""A bounded browser survey proposes a local map. Only a new image can return a fix."""
import subprocess
import sys
import time
import tempfile
import threading
from pathlib import Path

import cv2
import numpy as np

from scripts.pilot.world_map_lab.live_destination_atlas import Locator, WalkingReferenceTrack


def retire_camera_directory(temp):
    try:
        temp.cleanup()
    except PermissionError:
        # Windows can still be closing a decoder's file handle after its process exits.
        # Detach the directory from this trip before accepting another camera clip.
        def retry():
            for delay in (0.15, 0.5, 1.0, 3.0, 8.0):
                time.sleep(delay)
                try:
                    temp.cleanup()
                    return
                except PermissionError:
                    continue
            print(f"Camera workspace remains in use: {temp.name}", flush=True)
        threading.Thread(target=retry, name="camera-workspace-cleanup", daemon=True).start()


class PositionSurvey:
    def __init__(self, survey_map, log):
        self.survey_map = survey_map
        self.log = log
        self.last_use = time.monotonic()
        self.last_survey_log = float("-inf")
        self.paused_at = None
        self.stop_index = 0
        self.reference_track = WalkingReferenceTrack()

    def reset_visual_continuity(self):
        if hasattr(self, "recovery_search"):
            self.recovery_search.reset()
        self.reference_track.clear()


class SurveyMap:
    def __init__(self, worker, directory, revision, focal):
        self.started = time.monotonic()
        self.attempts = 0
        self.retry_number = 0
        self.retry_requested_at = None
        self.finished = None
        self.worker = worker
        self.directory = directory
        self.revision = revision
        self.focal = focal
        self.temp = self.job = self.bank = None
        self.detector = cv2.SIFT_create(nfeatures=1400, contrastThreshold=.012)

        self.waiting_for_clip = False
        if self.worker is not None:
            self.prepare()

    def prepare(self):
        self.temp = tempfile.TemporaryDirectory(dir=self.directory, prefix="camera-")
        folder = Path(self.temp.name)
        try:
            with folder.with_suffix(".log").open("ab") as log:
                self.job = subprocess.Popen(
                    [sys.executable, "-u", str(self.worker), str(folder), self.revision, str(self.focal)],
                    stdout=log, stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
        except BaseException:
            self.close()
            raise
        self.waiting_for_clip = True

    def start(self, clip):
        self.poll()
        if self.attempts >= 3 or (self.job and not self.waiting_for_clip):
            return False
        if self.job is None:
            self.prepare()
        folder = Path(self.temp.name)
        pending = folder / "incoming.part"
        pending.write_bytes(clip)
        pending.replace(folder / "survey.webm")
        self.waiting_for_clip = False
        self.attempts += 1
        return True

    def close(self):
        if self.job and self.job.poll() is None:
            if sys.platform == "win32":
                try:
                    subprocess.run(
                        ["taskkill.exe", "/PID", str(self.job.pid), "/T", "/F"],
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL, timeout=4,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                    )
                except (OSError, subprocess.TimeoutExpired):
                    pass
            if self.job.poll() is None:
                self.job.kill()
            self.job.wait()
        self.job = None
        if self.temp:
            retire_camera_directory(self.temp)
            self.temp = None
        self.bank = None

    def awaiting_map(self):
        return self.job is not None and (not self.waiting_for_clip or time.monotonic()-self.started < 21)

    def retry_request(self):
        if self.job is not None or self.attempts >= 3 or self.finished is None:
            return 0
        now = time.monotonic()
        if now - self.finished < 5:
            return 0
        if self.retry_number < 2 and (self.retry_requested_at is None or now - self.retry_requested_at > 25):
            self.retry_number += 1
            self.retry_requested_at = now
        return self.retry_number

    def poll(self):
        if not self.job or self.job.poll() is None:
            return
        code = self.job.returncode
        self.finished = time.monotonic()
        folder = Path(self.temp.name)
        self.job = None
        try:
            if code == 0:
                with np.load(folder / "landmarks.npz", allow_pickle=False) as data:
                    if str(data["revision"]) != self.revision or float(data["focal"]) != self.focal:
                        raise ValueError("survey calibration changed")
                    origin, xyz, desc = data["origin"], data["world"], data["descriptors"]
                local = Locator.__new__(Locator)
                local.origin = origin
                local.trace = np.array([origin])
                local.meta = dict(source="source-map-grid", independentScenery=True, coverageRadius=18.)
                index = cv2.FlannBasedMatcher(dict(algorithm=1, trees=5), dict(checks=80))
                index.add([desc]); index.train()
                self.bank = local, index, xyz
        except (OSError, ValueError, KeyError, cv2.error) as exc:
            print(f"Survey landmarks unavailable: {type(exc).__name__}: {exc}", flush=True)
        finally:
            retire_camera_directory(self.temp)
            self.temp = None

    def locate(self, gray, points):
        self.poll()
        if self.bank is None:
            return None
        bank, index, xyz = self.bank
        keys, descriptors = self.detector.detectAndCompute(gray, None)
        if descriptors is None:
            return None
        pairs = index.knnMatch(descriptors, k=6)
        ids = np.array([[m.trainIdx for m in row] for row in pairs])
        distinct = np.sum((xyz[ids] - xyz[ids[:, :1]]) ** 2, axis=2) > .85**2
        chosen = {}
        for row, different in zip(pairs, distinct):
            if not different.any():
                continue
            m = row[0]
            if m.distance >= .79 * row[different.argmax()].distance:
                continue
            token = tuple(np.rint(xyz[m.trainIdx] * 4).astype(int))
            if token not in chosen or chosen[token].distance > m.distance:
                chosen[token] = m
        if len(chosen) < 24:
            return None
        obj = np.float32([xyz[m.trainIdx] - bank.origin for m in chosen.values()])
        pixels = np.float32([keys[m.queryIdx].pt for m in chosen.values()])
        h, w = gray.shape
        camera = np.array([[self.focal, 0, (w-1)/2], [0, self.focal, (h-1)/2], [0, 0, 1.]])
        pose = bank.solve_with_camera(camera, obj, pixels, None, inliers=points)
        if pose and bank.covers([[*pose["eye"][:2], pose["eye"][2]-1.45]]):
            points["bank"] = bank
            return pose
        return None

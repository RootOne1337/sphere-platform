"""Measure image rotation for a walking camera with calibrated intrinsics."""
import math
from functools import lru_cache

import cv2
import numpy as np


class CylindricalYaw:
    def __init__(self, focal):
        width, height = 192, 80
        extent = min(0.82, math.atan(313 / focal))
        slope = np.tan(np.linspace(-extent, extent, width, dtype=np.float32))
        vertical = min(0.32, 171 / (focal * math.sqrt(1 + float(slope[-1]) ** 2)))
        rows = np.linspace(-vertical, vertical, height, dtype=np.float32)
        self.x = np.broadcast_to(319.5 + focal * slope, (height, width)).copy()
        self.y = (179.5 + focal * rows[:, None] * np.sqrt(1 + slope[None, :] ** 2)).astype(
            np.float32
        )
        self.window = cv2.createHanningWindow((width, height), cv2.CV_32F)
        self.step = 2 * extent / (width - 1)

    def strip(self, gray):
        return cv2.remap(gray, self.x, self.y, cv2.INTER_LINEAR).astype(np.float32)

    def delta(self, previous, current):
        (dx, dy), score = cv2.phaseCorrelate(previous, current, self.window)
        yaw = dx * self.step
        return yaw if score >= .32 and abs(dy) <= 5 and abs(yaw) <= .48 else None


@lru_cache(maxsize=8)
def yaw_projection(focal):
    return CylindricalYaw(focal)


class WalkingYawHint:
    """Predict a nearby reference angle using RGB from temporally contiguous frames."""
    def __init__(self, focal):
        self.projection = yaw_projection(focal)
        self.reset()

    def reset(self):
        self.previous = self.heading = None
        self.timestamp = self.confirmed_at = -math.inf

    def confirm(self, heading, now):
        self.heading, self.confirmed_at = heading, now

    def observe(self, gray, now, verified_heading=None):
        strip = self.projection.strip(gray)
        if verified_heading is not None:
            self.confirm(verified_heading, now)
        elif (
            self.heading is not None
            and self.previous is not None
            and 0 < now - self.timestamp <= 0.45
            and now - self.confirmed_at <= 2.5
        ):
            yaw = self.projection.delta(self.previous, strip)
            self.heading = math.remainder(self.heading + yaw, math.tau) if yaw is not None else None
        else:
            self.heading = None
        self.previous, self.timestamp = strip, now


def projected_turn(pixels, camera, yaw):
    c, s = math.cos(yaw), math.sin(yaw)
    rotation = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
    return cv2.perspectiveTransform(
        pixels.reshape(-1, 1, 2), camera @ rotation @ np.linalg.inv(camera)
    ).reshape(-1, 2)


class RouteCameraTurn:
    """Finish a stationary turn using observed image rotation between absolute fixes."""
    def __init__(self, gray, pose, error, now):
        self.target = math.remainder(pose["heading"] + error, math.tau)
        self.hint = WalkingYawHint(pose["focalAt640"])
        self.hint.observe(gray, now, verified_heading=pose["heading"])

    def remaining(self, gray, now):
        self.hint.observe(gray, now)
        if self.hint.heading is None:
            return None
        return math.remainder(self.target - self.hint.heading, math.tau)

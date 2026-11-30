"""Confirm independent map fixes across short stationary sweeps using pixel rotation."""
import math

import cv2
import numpy as np

from scripts.pilot.world_map_lab.visual_sweep import pair


def agrees(previous, current, old_gray, new_gray, focal):
    offset = math.dist(previous["eye"], current["eye"])
    delta = math.remainder(current["heading"] - previous["heading"], math.tau)
    if offset > 1.2 or not .035 < abs(delta) < .95:
        return False
    detector = cv2.SIFT_create(nfeatures=1000, contrastThreshold=.012)
    views = []
    for image in (old_gray, new_gray):
        normalized = cv2.resize(image, (640, 360), interpolation=cv2.INTER_AREA)
        keys, desc = detector.detectAndCompute(normalized, None)
        views.append((np.float32([k.pt for k in keys]), desc))
    measured = pair(*views, cv2.BFMatcher(cv2.NORM_L2), focal)
    if measured is None:
        return False
    rotation, count = measured
    # Forward axis of camera B, expressed in camera A (x right, y down).
    x, y, z = rotation[:, 2]
    cp, sp = math.cos(previous["pitch"]), math.sin(previous["pitch"])
    angle = math.atan2(x, z * cp + y * sp)
    return count >= 16 and abs(math.remainder(angle + delta, math.tau)) < .08

"""One neutral observation on featureless straight roads, never a new map fix.

Recover only the lateral position when the two adjacent radar images agree
across the road but cannot measure distance along it. A fresh unconstrained
fit must corroborate motion before normal controls resume.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from numbers import Real

import cv2
import numpy as np

from .black_russia_field import Pose, offset, winter_signal
from .black_russia_localizer import ORIGIN, PXM, signal0
from .black_russia_radar import Uncertain, mini_angle, wrap


@dataclass(frozen=True)
class AxisHold(Pose):
    """No confidence along the road. Only the next sensor frame may replace this."""


def _numeric(v, lo, hi):
    return isinstance(v, Real) and not isinstance(v, bool) and lo <= v <= hi


def _unit(degrees):
    a = math.radians(degrees)
    return np.array([math.cos(a), math.sin(a)])


def _strong(p):
    return (
        type(p) is Pose
        and p.broad is False
        and _numeric(p.detail, 0.79, 1.001)
        and _numeric(p.luma, 0.80, 1.001)
        and _numeric(p.arrow, -180, 180)
        and _numeric(p.yaw, -180, 180)
        and len(p.xy) == 2
        and all(_numeric(z, -3400, 3400) for z in p.xy)
    )


def _profile(roi, raster, xy, yaw, axis, signal):
    """Measure loss in normalized similarity at four fixed 1.6 m offsets."""
    a, w = signal(roi)
    x, y = np.asarray(xy) - offset(yaw)
    u = ORIGIN + x * PXM
    v = ORIGIN - y * PXM
    if not (90 <= u < raster.shape[1] - 90 and 90 <= v < raster.shape[0] - 90):
        raise Uncertain("edge_of_atlas")
    mat = cv2.getRotationMatrix2D((float(u), float(v)), 90 - yaw, 2.0)
    mat[:, 2] += [116 - u, 116 - v]
    total = w.sum()
    norm = np.linalg.norm(a)

    def corr(dr):
        m = mat.copy()
        m[:, 2] -= mat[:, :2] @ (dr * np.array([PXM, -PXM]))
        pred = (cv2.warpAffine(raster, m, (234, 234)).astype("f") - 65) * w
        pred -= w * (pred.sum() / total)
        return float((a.ravel() @ pred.ravel()) / max(1.0, norm * np.linalg.norm(pred)))

    b = axis * 1.6
    side = np.array([-b[1], b[0]])
    score = corr(np.zeros(2))
    return (score, score - corr(b), score - corr(-b), score - corr(side), score - corr(-side))


def _check(roi, raster, xy, pose, axis):
    if (
        not isinstance(roi, np.ndarray)
        or roi.shape != (234, 234, 3)
        or roi.dtype != np.uint8
        or abs(wrap(mini_angle(roi) + pose.yaw - 180 - pose.arrow)) > 0.2
    ):
        raise Uncertain("axis_radar")
    for signal in (signal0, winter_signal):
        score, ahead, back, left, right = _profile(roi, raster, xy, pose.yaw, axis, signal)
        if not (
            score > 0.80
            and abs(ahead) < 0.001
            and abs(back) < 0.001
            and left > 0.018
            and right > 0.018
            and abs(left - right) < 0.016
        ):
            raise Uncertain("axis_support")


def estimate(previous_roi, roi, raster, prior, rejected, *, seconds, previous, speed):
    """Only a forward alias after an ordinary fit with coasting controls."""
    if not (
        _strong(prior)
        and _strong(rejected)
        and _numeric(seconds, 0.070, 0.250)
        and _numeric(speed, 12, 32)
        and previous.get("source") == "fit"
        and previous.get("meter") == "ocr"
        and previous.get("road") == "watch"
        and previous.get("steer") == 0
        and previous.get("power") == 0
        and not previous.get("objects")
        and not previous.get("detection_gap")
        and not previous.get("wind_down")
        and not previous.get("facade")
        and _numeric(previous.get("turn"), -6, 6)
        and _numeric(previous.get("off"), 0, 1.10)
        and _numeric(previous.get("v"), 12, 32)
        and abs(speed - previous["v"]) <= 4
    ):
        raise Uncertain("axis_history")
    heading = prior.arrow + 90
    axis = _unit(heading)
    side = np.array([-axis[1], axis[0]])
    delta = np.subtract(rejected.xy, prior.xy)
    along = float(delta @ axis)
    lateral = float(delta @ side)
    travel = seconds * (speed + previous["v"]) / 7.2
    if not (
        1.16 + seconds * 17 < along < travel + 3.45
        and abs(lateral) < 0.32
        and abs(wrap(rejected.arrow - prior.arrow)) <= 3
        and abs(wrap(prior.yaw - rejected.yaw)) < 1.6
        and abs(wrap(prior.yaw - heading)) <= 4
    ):
        raise Uncertain("axis_motion")
    xy = tuple(map(float, prior.xy + axis * travel + side * lateral))
    _check(previous_roi, raster, prior.xy, prior, axis)
    _check(roi, raster, xy, rejected, axis)
    return AxisHold(xy, rejected.yaw, 0.0, 0.0, rejected.arrow)


def corroborate(hold, current, *, seconds, previous, speed):
    """Never chain two estimates, even if the image is still ambiguous."""
    if not (
        type(hold) is AxisHold
        and _strong(current)
        and _numeric(seconds, 0.070, 0.250)
        and previous.get("source") == "alignment"
        and previous.get("axis_hold") is True
        and previous.get("meter") == "ocr"
        and previous.get("road") == "watch"
        and previous.get("steer") == 0
        and previous.get("power") == 0
        and _numeric(speed, 8, 35)
        and _numeric(previous.get("v"), 12, 32)
        and abs(speed - previous["v"]) <= 4
    ):
        raise Uncertain("axis_reacquisition")
    axis = _unit(hold.arrow + 90)
    delta = np.subtract(current.xy, hold.xy)
    travel = seconds * (speed + previous["v"]) / 7.2
    along = float(delta @ axis)
    lateral = axis[0] * delta[1] - axis[1] * delta[0]
    if not (
        0.12 <= along
        and abs(along - travel) <= 0.53
        and abs(lateral) <= 0.27
        and abs(wrap(current.arrow - hold.arrow)) <= 3
        and abs(wrap(current.yaw - hold.yaw)) < 1.6
    ):
        raise Uncertain("axis_reacquisition")

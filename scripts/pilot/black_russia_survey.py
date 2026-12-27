"""An explicit, time-limited pedestrian survey using at most two camera turns.

No previous location, destination, angle from chat, walking input or device start.
The ordinary cold lock remains responsible for both independent full-map fixes.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import cv2
import numpy as np

from .black_russia_health import arc_fraction
from .black_russia_pedals import pedals
from .black_russia_radar import Uncertain, mini_angle, tile, wrap
from .black_russia_stride import Anchor, first_lock

_SCENE = frozenset(
    {
        "little_detail",
        "too_little_map",
        "flat_signature",
        "insufficient_coverage",
        "low_structural_support",
        "unobservable_axis",
        "weak_acquisition",
        "weak_registration",
        "ambiguous_site",
        "crowded_coarse_matches",
        "no_independent_runner_up",
    }
)


@dataclass(frozen=True)
class Survey:
    anchor: Anchor
    turns: tuple[int, ...]
    failures: tuple[str, ...]
    frames: int
    seconds: float


def _check(frame):
    if (
        not isinstance(frame, np.ndarray)
        or frame.shape != (1080, 1920, 3)
        or frame.dtype != np.uint8
        or pedals(frame)
        or (arc_fraction(frame) or 0.0) < 0.24
    ):
        raise Uncertain("need_pedestrian_hud")
    return tile(frame)


def rest_check(before, after):
    """Reject an unstable scene before a camera input, even on a failed map fit."""
    a, b = _check(before), _check(after)
    if abs(wrap(mini_angle(a) - mini_angle(b))) > 1.8:
        raise Uncertain("survey_rotation")
    for left, right in ((a, b), (before[630:950, 760:1160], after[630:950, 760:1160])):
        x, y = (cv2.cvtColor(item, cv2.COLOR_BGR2GRAY) for item in (left, right))
        if min(x.std(), y.std()) < 8:
            raise Uncertain("survey_detail")
        score = float(cv2.matchTemplate(x, y, cv2.TM_CCOEFF_NORMED)[0, 0])
        if not math.isfinite(score) or score < 0.90:
            raise Uncertain("survey_motion")


class _Views:
    def __init__(self, session, start, budget, clock):
        self.session = session
        self.atlas, self.engine = session.atlas, session.engine
        self.start, self.budget, self.clock = start, budget, clock
        self.when = start
        self.last = None
        self.frames = 0
        self.turned = None

    def elapsed(self):
        now = self.clock()
        if not math.isfinite(now) or now < self.when or now - self.start > self.budget:
            raise Uncertain("survey_budget")
        self.when = now
        return now - self.start

    def hud(self):
        self.elapsed()
        # Session.turn returns its last fresh observation. Consume it once,
        # then request a new device image for the second half of a pair.
        frame, self.turned = self.turned, None
        if frame is None:
            frame = self.session.hud()
        self.elapsed()
        _check(frame)
        self.last = frame
        self.frames += 1
        return frame


def survey(session, *, turn_camera=False, budget=10.0, clock=time.monotonic):
    """Allow a new view only after a texture failure on a stationary foreground HUD.

    Keep both accepted frames at a single heading. The timeout covers frame
    acquisition and calculation. A slow external read may finish late, in which
    case the result is discarded and no subsequent gesture is issued.
    """
    if type(turn_camera) is not bool or type(budget) not in (int, float) or not 1 <= budget <= 15:
        raise ValueError("survey_options")
    views = _Views(session, clock(), budget, clock)
    turns = []
    failures = []
    for dx in (-109, -206, None):
        views.last = None
        try:
            anchor = first_lock(views)
        except Uncertain as exc:
            if not turn_camera or dx is None or views.last is None or str(exc) not in _SCENE:
                raise
            failures.append(str(exc))
            first = views.last.copy()
            rest_check(first, views.hud())
            if views.elapsed() + 1.6 >= budget:
                raise Uncertain("survey_budget")
            # Session.turn enforces a fresh foreground observation itself.
            frame = session.turn(dx)
            _check(frame)
            views.turned = frame
            turns.append(dx)
            views.elapsed()
        else:
            return Survey(anchor, tuple(turns), tuple(failures), views.frames, views.elapsed())
    raise Uncertain("survey_failed")

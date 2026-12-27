"""Passive two-view geometry for the last pedestrian approach to a rental counter.

No input, route planning, rental selection or inference of payment. The caller
owns fresh independent observations, a valid local calibration, and evidence
of unobstructed walking space. A stationary title is not a range sensor.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import hypot
from typing import Literal

import cv2
import numpy as np

from .black_russia_pickup import PANELS


@dataclass(frozen=True)
class Sight:
    """One complete world label and its separate interaction prompt."""

    t: float
    x: int
    y: int
    score: float
    runner_up: float
    prompt_contrast: float
    screen: str | None = None

    @property
    def dx(self) -> int:
        return self.x - 960


@dataclass(frozen=True)
class Counter:
    """Only the external screen classifier identified an open counter."""

    t: float


@dataclass(frozen=True)
class Decision:
    status: Literal["unknown", "turn_left", "turn_right", "short_step", "counter"]
    reason: str
    target: Sight | None = None

    @property
    def dx(self) -> int | None:
        return self.target.dx if self.target is not None else None


def _number(value):
    return type(value) in (float, int) and 0 <= value < 2**53


def _native(frame):
    return (
        isinstance(frame, np.ndarray) and frame.dtype == np.uint8 and frame.shape == (1080, 1920, 3)
    )


def _yellow(frame):
    b, g, r = cv2.split(frame)
    return cv2.min(cv2.subtract(cv2.min(g, r), b), 200)


def _prompt(frame, x, y):
    return cv2.cvtColor(frame[y + 18 : y + 47, x - 222 : x + 222], cv2.COLOR_BGR2GRAY)


def _ink(yellow):
    return 2000 <= np.count_nonzero(yellow > 100) <= 3400 and yellow.std() >= 52


class RentalReader:
    """Calibrate once on a labelled native BGR frame with both lines visible."""

    def __init__(self, title, prompt):
        if not (
            isinstance(title, np.ndarray)
            and title.shape == (34, 356)
            and title.dtype == np.uint8
            and _ink(title)
            and isinstance(prompt, np.ndarray)
            and prompt.shape == (29, 444)
            and prompt.dtype == np.uint8
        ):
            raise ValueError("Invalid rental title or prompt")
        self._title = title.copy()
        # Pair bright lettering with its black outline. Ignore the background
        # through gaps between letters. Keep masks rather than the screenshot.
        kernel = np.ones((7, 7), np.uint8)
        bright = prompt > 233
        dark = (prompt < 36) & (cv2.dilate(np.uint8(bright), kernel) > 0)
        bright &= cv2.dilate(np.uint8(dark), kernel) > 0
        self._segments = []
        for x in range(0, 444, 148):
            white, black = bright[:, x : x + 148], dark[:, x : x + 148]
            if min(white.sum(), black.sum()) < 200:
                raise ValueError("Incomplete rental interaction prompt")
            self._segments.append((x, white, black))

    @classmethod
    def calibrate(cls, frame, center=(921, 447)) -> RentalReader:
        if (
            not _native(frame)
            or not isinstance(center, (list, tuple))
            or len(center) != 2
            or any(type(v) is not int for v in center)
            or not (348 <= center[0] <= 1572 and 272 <= center[1] <= 676)
        ):
            raise ValueError("Expected a native frame and a valid title centre")
        x, y = center
        profile = cls(_yellow(frame[y - 17 : y + 17, x - 178 : x + 178]), _prompt(frame, x, y))
        match = profile.read(frame, t=0)
        if not isinstance(match, Sight) or (match.x, match.y) != (x, y):
            raise ValueError("Expected one clear rental sign")
        return profile

    def _contrast(self, prompt):
        weakest = 255.0
        for x, white, black in self._segments:
            part = prompt[:, x : x + 148]
            strokes, outline = part[white], part[black]
            if (strokes > 192).mean() < 0.72:
                return 0.0
            weakest = min(weakest, float(strokes.mean() - outline.mean()))
        return weakest

    def read(self, frame, *, t, screen: str | None = None) -> Sight | Counter | None:
        """Pass Screens.classify(gray) for this frame. Absent screen = geometry only."""
        if not _native(frame) or not _number(t):
            return None
        if screen is not None and (
            type(screen) is not str or screen not in ("world_hud", "scooter_counter")
        ):
            return None
        yellow = _yellow(frame[255:693, 170:1750])
        matches = cv2.matchTemplate(yellow, self._title, cv2.TM_CCOEFF_NORMED)
        _, score, _, (x, y) = cv2.minMaxLoc(matches)
        if screen == "scooter_counter":
            # Never mix the known modal with a contradictory active label.
            if score >= 0.89 or any(
                cv2.cvtColor(frame[b:d, a:c], cv2.COLOR_BGR2GRAY).std() < 24
                for a, b, c, d in PANELS["scooter_counter"][1:]
            ):
                return None
            return Counter(t)
        if score < 0.89 or not _ink(yellow[y : y + 34, x : x + 356]):
            return None
        matches[max(0, y - 7) : y + 8, max(0, x - 12) : x + 13] = 0
        second = float(matches.max())
        if second >= 0.89:
            return None
        x += 348
        y += 272
        contrast = self._contrast(_prompt(frame, x, y))
        if contrast < 128:
            return None
        return Sight(t, x, y, score, second, contrast, screen)


def _valid(q):
    if not isinstance(q, (Sight, Counter)) or not _number(q.t):
        return False
    if isinstance(q, Counter):
        return True
    return (
        type(q.x) is int
        and type(q.y) is int
        and 348 <= q.x <= 1572
        and 272 <= q.y <= 676
        and _number(q.score)
        and 0.89 <= q.score <= 1
        and _number(q.runner_up)
        and q.runner_up < 0.89
        and _number(q.prompt_contrast)
        and 128 <= q.prompt_contrast <= 255
        and (q.screen is None or type(q.screen) is str and q.screen == "world_hud")
    )


def check_pair(
    first: Sight | Counter | None, second: Sight | Counter | None
) -> Sight | Counter | None:
    """Compare consecutive observations, returning the newer one or None."""
    if (
        first is second
        or not _valid(first)
        or not _valid(second)
        or type(first) is not type(second)
        or not first.t + 0.18 <= second.t <= first.t + 0.95
    ):
        return None
    if isinstance(first, Sight) and (
        first.screen != second.screen or hypot(first.x - second.x, first.y - second.y) > 9
    ):
        return None
    return second


def _side(q):
    if q.dx < -132:
        return "turn_left"
    if q.dx > 132:
        return "turn_right"
    return "short_step"


def approach(
    first: Sight | Counter | None,
    second: Sight | Counter | None,
    *,
    now: float,
    stationary: bool = False,
    on_foot: bool = False,
    terminal_zone: bool = False,
    path_clear: bool = False,
    previous_step_at: float | None = None,
    progress: bool | None = None,
    cancelled: bool = False,
) -> Decision:
    """Suggest geometry only. Recheck after each correction and never infer distance.

    Both frames must follow release of the last step. On a retry supply its
    release time and independent evidence of progress. A panel merely signals
    the end of the approach. It never authorizes selecting or paying for a ride.
    """
    if cancelled is not False:
        return Decision("unknown", "cancelled")
    match = check_pair(first, second)
    if match is None:
        return Decision("unknown", "no_pair")
    if not _number(now) or not match.t <= now <= match.t + 0.4:
        return Decision("unknown", "stale")
    if previous_step_at is not None and (
        not _number(previous_step_at) or first.t <= previous_step_at
    ):
        return Decision("unknown", "pre_step_view")
    if isinstance(match, Counter):
        return Decision("counter", "panel_visible")
    if match.screen != "world_hud" or stationary is not True or on_foot is not True:
        return Decision("unknown", "unverified_hud_or_motion")
    if (previous_step_at is not None or progress is not None) and progress is not True:
        return Decision("unknown", "progress_unverified")
    status = _side(match)
    if _side(first) != status:
        return Decision("unknown", "threshold_crossing")
    if status != "short_step":
        return Decision(status, "off_axis", match)
    # A distant kiosk may be perfectly centred. Even the vertical envelope
    # of recorded close approaches only excludes unsupported camera views.
    if not (435 <= first.y <= 485 and 435 <= match.y <= 485):
        return Decision("unknown", "uncalibrated_height")
    if terminal_zone is not True or path_clear is not True:
        return Decision("unknown", "unverified_approach")
    return Decision(status, "aligned", match)

"""Passive evidence for the observed mine introduction and first assignment.

Feed independent local captures to ShiftReader and pass the returned state to
the next advance call. Only new complete dialogues yield a button label. No
device, input, movement, timing of meter presses or inference of payment.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from math import hypot

import cv2
import numpy as np

from .black_russia_meter import meter_outcome
from .black_russia_mine_heading import edge_metres
from .black_russia_mine_target import MineTargetReader, Target, check_pair
from .black_russia_mine_ui import Box, MineUI, Observation, confirm_phase


@dataclass(frozen=True)
class DoorCue:
    x: int
    y: int
    score: float
    violet: int


def _native(frame):
    return (
        isinstance(frame, np.ndarray) and frame.shape == (1080, 1920, 3) and frame.dtype == np.uint8
    )


def _blue(pixels):
    b, _, r = cv2.split(pixels)
    return cv2.GaussianBlur(cv2.subtract(cv2.subtract(b, r), 60), (7, 7), 1.25)


def _violet(pixels):
    b, g, r = cv2.split(pixels)
    return int(
        np.count_nonzero(
            (b > 106)
            & (b < 190)
            & (g > 52)
            & (g < 109)
            & (r > 53)
            & (r < 131)
            & (cv2.subtract(b, g) > 29)
            & (cv2.subtract(b, r) > 25)
            & (cv2.absdiff(r, g) < 24)
        )
    )


def _number(value):
    return type(value) in (float, int) and 0 <= value <= 2**53


def _door_valid(q):
    return (
        isinstance(q, DoorCue)
        and type(q.x) is int
        and type(q.y) is int
        and 449 <= q.x <= 1471
        and 287 <= q.y <= 741
        and _number(q.score)
        and 0.90 <= q.score <= 1
        and type(q.violet) is int
        and 1400 <= q.violet <= 4400
    )


class MineDoor:
    """Optional, private profile of the blue title and violet portal below it."""

    def __init__(self, title: np.ndarray):
        if not (
            isinstance(title, np.ndarray)
            and title.shape == (26, 92)
            and title.dtype == np.uint8
            and title.std() >= 14
            and 300 <= np.count_nonzero(title > 35) <= 850
        ):
            raise ValueError("Invalid mine title")
        self._title = title.copy()

    @classmethod
    def calibrate(cls, frame, center=(947, 445)) -> MineDoor:
        """Supply a labelled view of the exterior door, never an arbitrary blue word."""
        if (
            not _native(frame)
            or not isinstance(center, (tuple, list))
            or len(center) != 2
            or any(type(v) is not int for v in center)
            or not (449 <= center[0] <= 1471 and 287 <= center[1] <= 741)
        ):
            raise ValueError("Expected a native frame with a valid title centre")
        x, y = center
        profile = cls(_blue(frame[y - 13 : y + 13, x - 46 : x + 46]))
        cue = profile(frame)
        if cue is None or hypot(cue.x - x, cue.y - y) > 2:
            raise ValueError("Expected one title above the portal")
        return profile

    def __call__(self, frame) -> DoorCue | None:
        if not _native(frame):
            return None
        blue = _blue(frame[274:754, 403:1517])
        matches = cv2.matchTemplate(blue, self._title, cv2.TM_CCOEFF_NORMED)
        _, score, _, (x, y) = cv2.minMaxLoc(matches)
        if score < 0.90 or not 300 <= np.count_nonzero(blue[y : y + 26, x : x + 92] > 35) <= 850:
            return None
        matches[max(0, y - 8) : y + 9, max(0, x - 16) : x + 17] = 0
        if matches.max() >= 0.84:
            return None
        x += 449
        y += 287
        cue = DoorCue(x, y, score, _violet(frame[y + 12 : y + 71, x - 41 : x + 41]))
        return cue if _door_valid(cue) else None


@dataclass(frozen=True)
class LockerCue:
    """Centre of the rotating shirt badge. Its size is not a range."""

    x: int
    y: int
    height: int


def _locker(frame):
    # Limit the search to the visible corridor. Ignore thin side-on badges.
    crop = frame[275:865, 367:1495]
    b, g, r = cv2.split(crop)
    blue = (
        cv2.inRange(crop, (130, 17, 0), (255, 145, 67))
        & cv2.inRange(cv2.subtract(b, g), 70, 255)
        & cv2.inRange(cv2.subtract(g, r), 15, 255)
    )
    contours, _ = cv2.findContours(blue, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    found = None
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if not (
            45 <= h <= 185
            and 0.42 <= w / h <= 1.05
            and 0.30 <= cv2.countNonZero(blue[y : y + h, x : x + w]) / (w * h) <= 0.68
        ):
            continue
        badge = crop[y : y + h, x : x + w]
        b, g, r = cv2.split(badge)
        shirt = (
            cv2.inRange(badge, (190, 136, 135), (255, 255, 255))
            & cv2.inRange(cv2.subtract(b, r), 18, 99)
            & cv2.inRange(cv2.absdiff(r, g), 0, 30)
        )
        _, sy, sw, sh = cv2.boundingRect(shirt)
        if not (
            0.16 <= sy / h <= 0.29
            and 0.50 <= sh / h <= 0.65
            and 0.39 <= sw / w <= 0.86
            and 0.17 <= cv2.countNonZero(shirt) / (w * h) <= 0.35
        ):
            continue
        # The sleeves extend sideways above the narrower torso.
        shoulders = cv2.boundingRect(shirt[round(h * 0.25) : round(h * 0.38)])[2]
        waist = cv2.boundingRect(shirt[round(h * 0.50) : round(h * 0.63)])[2]
        if not (0.37 * shoulders <= waist <= 0.82 * shoulders and shoulders > 0):
            continue
        if found is not None:
            return None
        found = LockerCue(x + 367 + w // 2, y + 275 + h // 2, h)
    return found


def _locker_pair(a, b):
    if (
        isinstance(a, LockerCue)
        and isinstance(b, LockerCue)
        and a is not b
        and all(type(v) is int for q in (a, b) for v in (q.x, q.y, q.height))
        and all(367 <= q.x < 1495 and 275 <= q.y < 865 and 45 <= q.height <= 185 for q in (a, b))
        and abs(a.height - b.height) <= 6
        and hypot(a.x - b.x, a.y - b.y) <= 12
    ):
        return b
    return None


@dataclass(frozen=True)
class Sight:
    ui: Observation
    target: Target | None = None
    door: DoorCue | None = None
    locker: LockerCue | None = None

    @property
    def phase(self) -> str:
        return "door" if self.door is not None else self.ui.phase


class ShiftReader:
    def __init__(self, ui: MineUI, targets: MineTargetReader, door: MineDoor | None = None):
        self.ui, self.targets, self.door = ui, targets, door

    def read(self, frame, *, t) -> Sight:
        obs = self.ui.read(frame, t=t)
        if obs.phase == "locker":
            return Sight(obs, locker=_locker(frame))
        if obs.phase == "find_ore":
            return Sight(obs, self.targets(frame, expected="ore"))
        if self.door is not None and obs.phase == "unknown" and obs.t is not None:
            return Sight(obs, door=self.door(frame))
        return Sight(obs)


# A complete offer can be the first observed scene. Once an introduction
# starts, none of its intermediate dialogues may be inferred or skipped.
_NEXT = {
    "start": ("door", "foreman", "take_shift"),
    "door": ("foreman",),
    "foreman": ("tour_locker",),
    "tour_locker": ("tour_dig",),
    "tour_dig": ("tour_belt",),
    "tour_belt": ("take_shift",),
    "take_shift": ("locker",),
    "locker": ("find_ore",),
    "find_ore": ("digging",),
    "digging": ("meter",),
    "meter": (),
}
_EVENTS = {
    "door": "door_seen",
    "foreman": "tour_offered",
    "tour_locker": "locker_explained",
    "tour_dig": "dig_explained",
    "tour_belt": "belt_explained",
    "take_shift": "shift_offered",
    "locker": "shift_accepted",
    "find_ore": "ore_assigned",
    "digging": "dig_ready",
    "meter": "meter_visible",
}


@dataclass(frozen=True)
class ShiftState:
    """Start a new state only at a separately verified new session."""

    phase: str = "start"
    door_seen: bool = False
    marker_seen: bool = False
    last_t: float | None = None
    confirmed_t: float | None = None
    pending: Sight | None = None
    review_reason: str | None = None

    @property
    def review(self) -> bool:
        return self.review_reason is not None

    @property
    def entry_confirmed(self) -> bool:
        return self.door_seen and self.phase not in ("start", "door")


@dataclass(frozen=True)
class Decision:
    state: ShiftState
    reason: str
    event: str | None = None
    action: str | None = None
    action_roi: Box | None = None
    target: Target | None = None
    metres: int | None = None
    first_marker: bool = False
    locker: LockerCue | None = None

    @property
    def events(self) -> tuple[str, ...]:
        """An assignment can arrive with the very first usable marker."""
        events = () if self.event is None else (self.event,)
        return (
            events + ("first_marker",)
            if self.first_marker and self.event != "first_marker"
            else events
        )


def _stop(state, reason):
    return Decision(replace(state, pending=None, review_reason=reason), reason)


def _pair(a: Sight, b: Sight):
    if a.phase == "door":
        return (
            a.door is not b.door
            and abs(a.door.x - b.door.x) <= 18
            and abs(a.door.y - b.door.y) <= 60
        )
    return confirm_phase(a.ui, b.ui) is not None


def _safe_target(q):
    return (
        isinstance(q, Target)
        and q.kind == "ore"
        and type(q.x) is int
        and type(q.y) is int
        and (q.metres is None or type(q.metres) is int)
        and type(q.clipped) is bool
        and type(q.evidence) is str
        and _number(q.score)
        and _number(q.digit_score)
    )


def _marker(a, b):
    if not (_safe_target(a) and _safe_target(b)):
        return None, None
    paired = check_pair(a, b)
    if paired is not None:
        return paired, paired.metres
    return None, edge_metres(a, b)


def advance(state: ShiftState, sight: Sight, *, declined: bool = False) -> Decision:
    """Consume one fresh observation. Only this call's action can be considered.

    Unknown views break the pair. A discontinuity, operator refusal or
    out-of-sequence confirmation permanently stops this session. A fresh
    stream may start at the actual offer without claiming the tour occurred.
    """
    if state.review:
        return Decision(state, state.review_reason)
    if state.phase == "meter":
        return Decision(state, "finished")
    if declined is not False:
        return _stop(state, "declined")
    if (
        not isinstance(sight, Sight)
        or not isinstance(sight.ui, Observation)
        or not _number(sight.ui.t)
    ):
        return _stop(state, "invalid_observation")
    t = sight.ui.t
    if state.last_t is not None:
        if t == state.last_t:
            return Decision(replace(state, pending=None), "duplicate")
        if t < state.last_t or t > state.last_t + 2:
            return _stop(state, "capture_gap")
    prev = state.pending
    state = replace(state, last_t=t, pending=None)
    # The longest observed caption animation on the tour was ~15 seconds.
    # Require continuous sampling throughout; this is not a capture-gap waiver.
    if state.confirmed_t is not None:
        timeout = 18 if state.phase in ("foreman", "tour_locker", "tour_dig", "tour_belt") else 10
        if t > state.confirmed_t + timeout:
            return _stop(state, "lost_scene")
    if sight.door is not None and (sight.ui.phase != "unknown" or not _door_valid(sight.door)):
        return _stop(state, "conflicting_door")
    if sight.locker is not None and sight.phase != "locker":
        return _stop(state, "conflicting_locker")
    if sight.target is not None and (sight.phase != "find_ore" or not _safe_target(sight.target)):
        return _stop(state, "conflicting_target")
    phase = sight.phase
    if phase == "unknown":
        return Decision(state, "unknown")
    if phase not in ("door", "meter") and (
        not _number(sight.ui.score) or not 0.94 <= sight.ui.score <= 1 or sight.ui.meter is not None
    ):
        return Decision(state, "weak_ui")
    if phase not in _EVENTS:
        return _stop(state, "other_task")
    if prev is None or prev.phase != phase or t > prev.ui.t + 2:
        return Decision(replace(state, pending=sight), "need_pair")
    if t < prev.ui.t + 0.08:
        # Keep the older sample at high frame rates only if the intervening
        # view is consistent. A transient marker loss breaks marker continuity.
        if phase == "locker" and _locker_pair(prev.locker, sight.locker) is None:
            prev = replace(prev, locker=None)
        if phase == "find_ore" and _marker(prev.target, sight.target)[1] is None:
            prev = replace(prev, target=None)
        if (
            phase == "door"
            and not _pair(prev, sight)
            or phase == "meter"
            and meter_outcome(prev.ui.meter, sight.ui.meter) != "unchanged"
        ):
            prev = sight
        return Decision(replace(state, pending=prev), "too_soon")
    if not _pair(prev, sight):
        return Decision(replace(state, pending=sight), "unstable")
    new = phase != state.phase
    if new and phase not in _NEXT[state.phase]:
        return _stop(state, "out_of_order")
    if phase == "digging" and not state.marker_seen:
        return _stop(state, "missing_marker")
    event = _EVENTS[phase] if new else None
    target, metres = _marker(prev.target, sight.target) if phase == "find_ore" else (None, None)
    first = not state.marker_seen and target is not None
    if first and event is None:
        event = "first_marker"
    state = replace(
        state,
        phase=phase,
        door_seen=state.door_seen or phase == "door",
        marker_seen=state.marker_seen or first,
        confirmed_t=t,
    )
    reason = "confirmed" if new or first else "repeat"
    if phase == "find_ore" and target is None:
        reason = "range_only" if metres is not None else "no_marker"
    return Decision(
        state,
        reason,
        event=event,
        action=sight.ui.label if new else None,
        action_roi=sight.ui.action_roi if new else None,
        target=target,
        metres=metres,
        first_marker=first,
        locker=_locker_pair(prev.locker, sight.locker),
    )

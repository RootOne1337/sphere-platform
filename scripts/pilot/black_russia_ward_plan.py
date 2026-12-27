"""Passive ward planning for one continuous episode, with no I/O or gesture execution.

Every emitted suggestion is consumed immediately. The caller must abandon the
episode if it skips a suggestion or cannot confirm that its own input succeeded.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from hashlib import blake2s
from math import dist, isfinite

import cv2
import numpy as np

from .black_russia_ward import Evidence, Phase, Point, WardReader, WardState, advance, twin_approach


class Action(str, Enum):
    ACK = "ok"
    ICU = "icu"
    LATERAL = "lateral"
    LEFT = "left"
    NUDGE = "nudge"
    TREAT = "treat"


@dataclass(frozen=True)
class Gesture:
    """Observed UI geometry, for operator review. bed is never a tap point."""

    start: Point
    end: Point | None = None
    duration_ms: int = 0


_CONTROLS = {
    Action.ACK: Gesture((954, 732)),
    Action.ICU: Gesture((1290, 864)),
    Action.LATERAL: Gesture((296, 850), (405, 739), 575),
    Action.LEFT: Gesture((296, 850), (180, 745), 564),
    Action.TREAT: Gesture((1406, 948)),
}


@dataclass(frozen=True)
class Observation:
    at: float
    seen: Evidence
    marks: tuple[bytes, ...] = field(default=(), repr=False)
    unlocked: bool = False
    rejection: str | None = None


@dataclass(frozen=True)
class PlanState:
    """Only evidence is retained. No raw image, UI text or real clock is needed."""

    ward: WardState = WardState()
    previous: Observation | None = None
    started: float | None = None
    last: float | None = None
    emitted: tuple[Action, ...] = ()
    issued: float | None = None
    target: Point | None = None
    mark: bytes | None = field(default=None, repr=False)
    review: str | None = None


@dataclass(frozen=True)
class Decision:
    state: PlanState
    reason: str
    action: Action | None = None

    @property
    def phase(self) -> Phase:
        return self.state.ward.phase

    @property
    def offer_respawn(self) -> bool:
        return self.state.ward.offer_respawn

    @property
    def bed(self) -> Point | None:
        return None if self.state.review else self.state.target

    @property
    def gesture(self) -> Gesture | None:
        if self.action == Action.NUDGE and self.bed is not None:
            dx = round((self.bed[0] - 960) * 0.16)
            return Gesture((296, 850), (296 + dx, 700), 201)
        return _CONTROLS.get(self.action)


def _points(v: Evidence) -> tuple[Point, ...]:
    return tuple(p for p in (v.free, v.occupied) if p is not None) + (v.twins or ())


def _bed_mark(yellow: np.ndarray, x: int, y: int) -> bytes | None:
    # The small bed number below the status line translates by a pixel or two
    # after movement. Trim padding before comparison. Do not retain or OCR it.
    crop = yellow[y + 42 : y + 78, x + 76 : x + 145]
    left, top, width, height = cv2.boundingRect(crop)
    if not (8 <= width <= 32 and 17 <= height <= 20 and 70 <= cv2.countNonZero(crop) <= 235):
        return None
    trimmed = crop[top : top + height, left : left + width]
    return blake2s(bytes((width, height)) + trimmed.tobytes(), digest_size=16).digest()


def observe(reader: WardReader, frame: np.ndarray, at: float) -> Observation:
    """Measure one fresh native BGR frame at its monotonic capture time, in seconds."""
    if (
        not isinstance(frame, np.ndarray)
        or frame.shape != (1080, 1920, 3)
        or frame.dtype != np.uint8
    ):
        return Observation(at, Evidence(), rejection="invalid_frame")
    v = reader(frame)
    if v.choice:
        blue, green, red = frame[846:883, 1112:1143].mean(axis=(0, 1))
        return Observation(at, v, unlocked=bool(red > 124 and red - max(blue, green) > 90))
    if not v.ward and not _points(v):
        return Observation(at, v)

    # WardReader searches a narrower central band for a single free bed.
    # An additional cropped label at either edge can make it look unique.
    yellow = cv2.inRange(frame[300:666], (0, 201, 201), (79, 255, 255))
    marks = []
    for x, y in _points(v):
        if not (237 <= x <= 1683 and 342 < y < 545):
            return Observation(at, v, rejection="bed_out_of_view")
        local_y = y - 300
        mark = _bed_mark(yellow, x, local_y)
        if mark is None or mark in marks:
            return Observation(at, v, rejection="unreadable_or_duplicate_bed")
        marks.append(mark)
        yellow[local_y - 20 : local_y + 112, x - 237 : x + 237] = 0
    if np.count_nonzero(yellow, axis=1).max() >= 12:
        return Observation(at, v, rejection="competing_label")
    return Observation(at, v, tuple(marks))


def _stop(state: PlanState, reason: str) -> Decision:
    return Decision(replace(state, review=reason, previous=None, ward=WardState()), reason)


def _issue(state: PlanState, action: Action, target: Point | None = None) -> Decision:
    # Clear the pair so no observation preceding this decision counts again.
    assert state.previous is not None
    mark = state.previous.marks[0] if target is not None else None
    return Decision(
        replace(
            state,
            emitted=(*state.emitted, action),
            issued=state.last,
            previous=None,
            target=target,
            mark=mark,
        ),
        "confirmed_pair",
        action,
    )


def _stable(a: Point | None, b: Point | None, tolerance: float = 12) -> bool:
    return a is not None and b is not None and dist(a, b) <= tolerance


def _track(state: PlanState, previous: Observation | None) -> Decision:
    """Follow a single treatment request through busy, healing and release."""
    sample = state.previous
    assert sample is not None and state.issued is not None
    v = sample.seen
    ward = state.ward
    hp = v.arc
    if (
        sample.marks != (state.mark,)
        or not _stable(state.target, v.occupied or v.free)
        or not v.hand
        or hp is None
        or not 0 < hp <= 1
    ):
        return _stop(state, "lost_treatment_bed")
    if ward.phase == Phase.BED_READY:
        if (
            sample.at - state.issued > 5
            or hp >= 0.35
            or v.discharge_y is not None
            or ward.last_arc is None
            or hp < ward.last_arc
        ):
            return _stop(state, "no_fresh_start")
        # A stale prompt, or the busy state arriving ahead of its notice, is
        # never a reason to press again.
        if v.start_y is None:
            return Decision(state, "await_start")
    if v.discharge_y is not None and v.start_y is not None and v.start_y >= v.discharge_y:
        return _stop(state, "notice_order")
    if ward.phase == Phase.TREATING and v.free is not None:
        return _stop(state, "missing_healing")
    current = advance(ward, v)
    if current.phase == Phase.UNKNOWN:
        return _stop(state, "inconsistent_treatment")
    if current.phase != Phase.DISCHARGED:
        return Decision(replace(state, ward=current), current.phase.value)

    # advance() is deliberately a one-frame recognizer. Delay its one-shot
    # offer until a second fresh view shows release at the same free bed.
    if (
        previous is not None
        and previous.seen.discharge_y is not None
        and 0.08 <= sample.at - previous.at <= 1.55
        and _stable(v.free, previous.seen.free, 10)
    ):
        return Decision(replace(state, ward=current, previous=None), "discharge_confirmed")
    pending = replace(ward, phase=Phase.AWAIT_NOTICE, last_arc=hp)
    return Decision(replace(state, ward=pending), "confirm_discharge")


def _approach(state: PlanState, prior: Observation | None) -> Decision:
    sample = state.previous
    assert sample is not None
    v = sample.seen
    earlier = prior.seen if prior else Evidence()
    history = state.emitted
    moved = any(a in history for a in (Action.LEFT, Action.LATERAL, Action.NUDGE))
    if (
        v.arc is None
        or not 0 < v.arc < 0.35
        or v.occupied is not None
        or v.start_y is not None
        or v.discharge_y is not None
    ):
        return _stop(state, "not_available_for_treatment")
    if earlier.arc is not None and abs(v.arc - earlier.arc) > 0.02:
        return Decision(state, "confirm_health")
    if v.twins is not None:
        if v.hand or v.ready or v.free or not v.ward or len(v.twins) != 2:
            return _stop(state, "ambiguous_twins")
        left, right = v.twins
        if not (
            350 <= left[0] <= 685
            and 1245 <= right[0] <= 1580
            and all(380 < y < 500 for _, y in v.twins)
            and abs(left[1] - right[1]) <= 6
        ):
            return _stop(state, "twin_layout")
        if moved:
            if history[-1] == Action.LEFT and sample.marks[0] == state.mark:
                return Decision(state, "await_left_bed")
            return _stop(state, "unexpected_twins")
        if prior is None or earlier.twins is None:
            return Decision(state, "confirm_twins")
        if prior.marks != sample.marks or not all(
            _stable(a, b, 8) for a, b in zip(earlier.twins, v.twins, strict=True)
        ):
            return _stop(state, "unstable_twins")
        if twin_approach(earlier, v, sample.at - prior.at) == left:
            return _issue(state, Action.LEFT, left)
        return Decision(state, "confirm_twins")

    if v.free is None:
        if not v.ward or v.hand or v.ready or state.mark is not None:
            return _stop(state, "no_unique_bed")
        if moved:
            return Decision(state, "await_single_bed")
        if earlier.ward and not _points(earlier) and not earlier.hand:
            return _issue(state, Action.LATERAL)
        return Decision(state, "confirm_room")

    # A movement can shift the status line substantially. Across a movement
    # require the same bed number, then re-establish stability in screen space.
    if state.mark is not None and sample.marks != (state.mark,):
        return _stop(state, "changed_bed")
    if prior and earlier.free and sample.marks != prior.marks:
        return _stop(state, "changed_bed")
    if v.ready != v.hand:
        return _stop(state, "incomplete_bed_prompt")
    x, y = v.free
    if not (625 < x < 1280 and 342 < y < 545):
        return _stop(state, "off_center_bed")
    if not v.ready and Action.LEFT not in history and not 760 < x < 1210:
        return _stop(state, "outside_approach")
    if not _stable(v.free, earlier.free) or v.hand != earlier.hand or v.ready != earlier.ready:
        return Decision(state, "confirm_single_bed")
    if v.ready:
        # WardReader.ready already performed bed_ready on each frame. Together
        # with the pair interval this is the same check as health.confirm_pair.
        ready = replace(state, ward=WardState(Phase.BED_READY, v.free, last_arc=v.arc))
        return _issue(ready, Action.TREAT, v.free)
    if history.count(Action.NUDGE) >= 2:
        return Decision(state, "nudge_limit")
    if Action.NUDGE in history:
        assert state.target is not None
        if _stable(state.target, v.free) or y < state.target[1] + 2:
            return Decision(state, "await_progress")
    return _issue(state, Action.NUDGE, v.free)


def step(state: PlanState, sample: Observation) -> Decision:
    """Pure reducer. Pass only observations from observe() for this episode."""
    if state.review:
        return Decision(state, state.review)
    if state.ward.phase == Phase.DISCHARGED:
        return Decision(replace(state, ward=WardState(Phase.DISCHARGED)), "complete")
    at, v = sample.at, sample.seen
    if isinstance(at, bool) or not isinstance(at, (int, float)) or not isfinite(at) or at < 0:
        return _stop(state, "invalid_time")
    if state.last is not None and not 0 < at - state.last <= 4.5:
        return _stop(state, "capture_gap_or_replay")
    if sample.rejection:
        return _stop(state, sample.rejection)
    points = _points(v)
    if (
        len(sample.marks) != len(points)
        or len(set(sample.marks)) != len(points)
        or any(not mark for mark in sample.marks)
        or sum(x is not None for x in (v.free, v.occupied, v.twins)) > 1
        or (v.ready and (not v.hand or v.free is None))
        or ((v.injury or v.choice) and v not in (Evidence(injury=True), Evidence(choice=True)))
    ):
        return _stop(state, "conflicting_evidence")
    previous = state.previous
    history = state.emitted
    state = replace(state, previous=sample, last=at)
    if state.started is None and (v.choice or v.injury or v.ward or points):
        state = replace(state, started=at)
    if state.started is not None:
        limit = 147 if Action.TREAT in history else 26
        if at - state.started >= limit:
            return _stop(state, "episode_timeout")
    if Action.TREAT in history:
        return _track(state, previous)

    # Every actionable pair is disjoint from all earlier suggestions.
    prior = previous if previous and 0.08 <= at - previous.at <= 1.5 else None
    if v.injury:
        if state.ward.phase in (Phase.WARD, Phase.CHOICE) or history and history != (Action.ACK,):
            return _stop(state, "new_injury")
        state = replace(state, ward=WardState(Phase.INJURY))
        if not history and prior and prior.seen.injury:
            return _issue(state, Action.ACK)
        return Decision(state, "await_choice" if history else "confirm_injury")
    if v.choice:
        if state.ward.phase == Phase.WARD or history not in (
            (Action.ACK,),
            (Action.ACK, Action.ICU),
        ):
            return _stop(state, "unconfirmed_injury")
        state = replace(state, ward=WardState(Phase.CHOICE))
        if Action.ICU in history:
            return Decision(state, "await_ward")
        if prior and prior.seen.choice and prior.unlocked and sample.unlocked:
            return _issue(state, Action.ICU)
        return Decision(state, "confirm_enabled_choice")
    if state.ward.phase == Phase.INJURY:
        return _stop(state, "missing_choice")
    if history == (Action.ACK,) and (v.ward or points):
        return _stop(state, "missing_icu")
    if not v.ward and not points:
        if state.ward.phase == Phase.WARD or v.start_y is not None or v.discharge_y is not None:
            return _stop(state, "lost_ward")
        return Decision(replace(state, previous=None), "await_ward")
    return _approach(replace(state, ward=WardState(Phase.WARD)), prior)


class WardPlanner:
    """One local stream. Construct a new instance for a new confirmed episode."""

    def __init__(self, reader: WardReader):
        self.reader = reader
        self.state = PlanState()

    def observe(self, frame: np.ndarray, at: float) -> Decision:
        result = step(self.state, observe(self.reader, frame, at))
        self.state = result.state
        return result

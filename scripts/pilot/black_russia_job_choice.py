"""Passive job-choice recognition after scooter rental, native BGR frames only.

No input, captures, ADB or game state changes. Times use the caller's monotonic
clock. A confirmed highlight does not prove that a waypoint has been created.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import cv2
import numpy as np


class Job(str, Enum):
    MINE = "mine"
    PLANT = "plant"
    FARM = "farm"


class Action(str, Enum):
    HOLD = "hold"
    SELECT = "select"
    CONFIRM = "confirm"


@dataclass(frozen=True)
class ParkingClock:
    # Hidden is distinct from a present but unreadable warning.
    visible: bool
    seconds: int | None = None


@dataclass(frozen=True)
class JobObservation:
    at: float
    focus: Job | None
    clock: ParkingClock
    offset: tuple[int, int] = (0, 0)
    metres: tuple[int, int, int] | None = None

    @property
    def state(self) -> str:
        return "job_choice_" + self.focus.value if self.focus is not None else "unknown"


@dataclass(frozen=True)
class Decision:
    action: Action
    reason: str
    state: str = "unknown"
    deadline: float | None = None


def _time(value) -> bool:
    return type(value) in (float, int) and 0 <= value < 2**53 and math.isfinite(value)


def decide(
    first: JobObservation,
    second: JobObservation,
    *,
    requested: Job,
    now: float,
    healthy: bool,
    deadline: float | None = None,
    selected_at: float | None = None,
) -> Decision:
    """Recommend one logical step using two recent frames of the same rental.

    healthy must cover the game, lease and session continuity. Supply an
    independently verified absolute deadline when the parking warning is
    hidden. Pass selected_at after requesting a row to avoid proposing it again.
    """
    if (
        healthy is not True
        or not isinstance(requested, Job)
        or not all(
            isinstance(obs, JobObservation) and isinstance(obs.clock, ParkingClock)
            for obs in (first, second)
        )
    ):
        return Decision(Action.HOLD, "unverified")
    if not all(_time(x) for x in (first.at, second.at, now)) or not (
        0.08 <= second.at - first.at <= 0.95 and 0 <= now - second.at <= 0.4
    ):
        return Decision(Action.HOLD, "stale")
    if selected_at is not None and (not _time(selected_at) or first.at - selected_at < 0.18):
        return Decision(Action.HOLD, "await_focus")
    if (
        not isinstance(first.focus, Job)
        or first.focus is not second.focus
        or first.offset != second.offset
    ):
        return Decision(Action.HOLD, "unstable")
    if first.metres != second.metres:
        return Decision(Action.HOLD, "changed_distances")
    if deadline is not None and not _time(deadline):
        return Decision(Action.HOLD, "bad_deadline")
    a, b = first.clock, second.clock
    if a.visible is not b.visible:
        return Decision(Action.HOLD, "clock_transition")
    if a.visible is True:
        if not all(type(s) is int and 0 <= s <= 30 for s in (a.seconds, b.seconds)):
            return Decision(Action.HOLD, "unreadable_clock")
        if not 0 <= a.seconds - b.seconds <= 1:
            return Decision(Action.HOLD, "clock_jump")
        # A displayed integer can be almost a second out of date.
        limit = min(first.at + a.seconds - 1, second.at + b.seconds - 1)
        deadline = limit if deadline is None else min(deadline, limit)
    elif (
        a.visible is not False or a.seconds is not None or b.seconds is not None or deadline is None
    ):
        return Decision(Action.HOLD, "missing_clock")
    if deadline - now < 3.0:
        return Decision(Action.HOLD, "insufficient_time", second.state, deadline)
    if second.focus is requested:
        return Decision(Action.CONFIRM, "focused", second.state, deadline)
    if selected_at is not None:
        return Decision(Action.HOLD, "not_focused", second.state, deadline)
    return Decision(Action.SELECT, "different_row", second.state, deadline)


# A static BRV1 entry can confirm this panel only. Row and clock checks run
# separately on the host. Each row has its own patch to tolerate highlighting.
PANEL_TEMPLATE = (
    "596-jobs",
    (844, 358, 1254, 404),
    (662, 358, 837, 404),
    (710, 640, 910, 696),
    (1002, 640, 1194, 696),
    (685, 433, 807, 474),
    (685, 494, 813, 534),
    (685, 554, 816, 595),
)
JOB_TEMPLATES = {"job_choice_panel": PANEL_TEMPLATE}
_CLOCK = ((1481, 267, 1796, 292), (1481, 294, 1656, 318), (1669, 292, 1706, 314))
_UNITS = (893, 443, 979, 469)
_AREAS = (*PANEL_TEMPLATE[1:], *_CLOCK, _UNITS)
_ROWS = (456, 517, 578)
_TIMER_SAMPLES = {
    "344-scooter": 29,
    "400-bat-rent-away": 20,
    "400-bat-rent-end": 18,
    "401-bat-out-end": 5,
    "453-tomsk-drive-end": 7,
    "453-tomsk-drive-ride": 9,
    "531-tomsk-town-ride": 14,
    "562-arz-ride-end": 26,
    "629-bat-guided-bay": 30,
    "452-tomsk-ride-end": 27,
    "563-arz-west-end": 1,
}
_DISTANCE_SAMPLES = {
    "596-jobs": (1747, 2214, 922),
    "452-tomsk-ride-end": (1036, 2816, 1245),
    "873-port-mine-jobs": (4992, 1624, 4305),
}


def _native(frame):
    return (
        isinstance(frame, np.ndarray) and frame.dtype == np.uint8 and frame.shape == (1080, 1920, 3)
    )


def _crop(frame, box, offset=(0, 0)):
    x, y, u, v = box
    dx, dy = offset
    return frame[y + dy : v + dy, x + dx : u + dx]


def _match(image, template):
    scores = cv2.matchTemplate(image, template, cv2.TM_CCOEFF_NORMED)
    _, best, _, point = cv2.minMaxLoc(scores)
    return best, point


def _locate(gray, box, template, radius=4):
    x, y, u, v = box
    score, (dx, dy) = _match(gray[y - radius : v + radius, x - radius : u + radius], template)
    return score, (dx - radius, dy - radius)


def _ink(tile):
    # Chroma alone can merge adjacent digits on subsampled video. Keep the
    # fine luminance edges while suppressing non-yellow lettering.
    b, g, r = cv2.split(tile.astype(np.int16))
    yellow = cv2.dilate(np.minimum(g, r) - b, np.ones((3, 3), np.uint8))
    gray = cv2.cvtColor(tile, cv2.COLOR_BGR2GRAY)
    return np.uint8(np.maximum(gray - np.median(gray[:4]), 0) * np.clip(yellow / 60.0, 0, 1))


def _glyphs(tile, *, clock):
    ink = _ink(tile)
    if ink.max() < (45 if clock else 75):
        return []
    _, labels, stats, _ = cv2.connectedComponentsWithStats(np.uint8(ink > 0.38 * ink.max()))
    glyphs = []
    right = 0
    for i, (x, y, w, h, area) in sorted(enumerate(stats[1:], 1), key=lambda p: p[1][0]):
        if area < 4:
            continue
        if clock:
            valid = 4 <= w <= 11 and 11 <= h <= 14 and 5 <= y <= 8
        else:
            valid = 5 <= w <= 16 and 14 <= h <= 17 and 6 <= y <= 10
        if not valid or (right and not -2 <= x - right <= 4):
            return []
        pixels = ink[y : y + h, x : x + w].copy()
        pixels[labels[y : y + h, x : x + w] != i] = 0
        glyphs.append(cv2.resize(pixels, (14, 16)).astype(np.float32))
        right = x + w
    if not glyphs or (not clock and len(glyphs) not in (3, 4)) or (clock and len(glyphs) > 2):
        return []
    # The number must fill the gap from its known start to the measured unit.
    first = min(int(x) for x, _, _, _, area in stats[1:] if area >= 4)
    if clock:
        valid = 3 <= first <= 5 and 2 <= ink.shape[1] - right <= 5
    else:
        valid = 6 <= first <= 9 and 5 <= ink.shape[1] - right <= 10
    return glyphs if valid else []


def _read(glyphs, bank):
    if not glyphs:
        return None

    # All samples have the same size. Compute the normalised correlations
    # in one batch, then compare distinct digits rather than individual samples.
    def normalized(images):
        rows = images.reshape(len(images), -1)
        return rows / np.maximum(np.linalg.norm(rows, axis=1, keepdims=True), 1)

    labels = list(bank)
    sizes = np.array([len(bank[k]) for k in labels])
    samples = normalized(np.concatenate([bank[k] for k in labels]))
    scores = normalized(np.stack(glyphs)) @ samples.T
    per_digit = np.maximum.reduceat(scores, np.cumsum(sizes) - sizes, axis=1)
    digits = ""
    for row in per_digit:
        second, best = row.argsort()[-2:]
        if row[best] < 0.90 or row[best] - row[second] < 0.04:
            return None
        digits += labels[best]
    return None if len(digits) > 1 and digits.startswith("0") else int(digits)


class JobReader:
    """Reusable local profile. No input frames are retained across observations."""

    def __init__(self, reference: np.ndarray):
        if not _native(reference):
            raise ValueError("Expected 1920x1080 BGR reference")
        gray = cv2.cvtColor(reference, cv2.COLOR_BGR2GRAY)
        self._patches = {box: _crop(gray, box).copy() for box in _AREAS}
        if any(t.std() < 4 for t in self._patches.values()):
            raise ValueError("Reference has insufficient contrast")
        self._time_digits = {}
        self._metre_digits = {}

    @classmethod
    def calibrate(cls, folder: Path | str, *, distances: bool = False):
        """Read only local reference frames. No complete source image is stored."""

        def load(stem):
            path = Path(folder) / (stem + ".png")
            frame = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
            if not _native(frame):
                raise ValueError("Invalid job reference")
            return frame

        reader = cls(load(PANEL_TEMPLATE[0]))

        def learn(bank, glyphs, value):
            if len(glyphs) != len(str(value)):
                raise ValueError("Incomplete numeral sample")
            for c, glyph in zip(str(value), glyphs, strict=True):
                bank.setdefault(c, []).append(glyph)

        for stem, value in _TIMER_SAMPLES.items():
            f = load(stem)
            gray = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
            learn(reader._time_digits, reader._timer_parts(f, gray, (0, 0)), value)
        if distances:
            for stem, values in _DISTANCE_SAMPLES.items():
                f = load(stem)
                gray = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
                for i, value in enumerate(values):
                    learn(reader._metre_digits, reader._distance_parts(f, gray, (0, 0), i), value)
        for bank in (reader._time_digits, reader._metre_digits):
            if bank and set(bank) != set("0123456789"):
                raise ValueError("Incomplete numeral profile")
        return reader

    def save(self, path: Path | str):
        """Store only cropped public labels and numeral shapes in a new private file."""
        target = Path(path)
        if target.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
            raise ValueError("Use a private profile outside the checkout")
        if not self._time_digits:
            raise ValueError("Calibrate the parking clock before export")
        arrays = {f"label_{i}": self._patches[box] for i, box in enumerate(_AREAS)}
        for prefix, bank in (("timer", self._time_digits), ("metre", self._metre_digits)):
            for digit, parts in bank.items():
                arrays[f"{prefix}_{digit}"] = np.stack(parts)
        with target.open("xb") as stream:
            np.savez_compressed(stream, **arrays)

    @classmethod
    def load(cls, path: Path | str):
        """Load a trusted local profile, rejecting missing or malformed components."""
        reader = cls.__new__(cls)
        reader._patches = {}
        reader._time_digits = {}
        reader._metre_digits = {}
        with np.load(path, allow_pickle=False) as arrays:
            expected = {f"label_{i}" for i in range(len(_AREAS))}
            expected.update(f"timer_{i}" for i in range(10))
            if "metre_0" in arrays.files:
                expected.update(f"metre_{i}" for i in range(10))
            if set(arrays.files) != expected or len(arrays.files) != len(expected):
                raise ValueError("Incomplete job profile")
            for i, box in enumerate(_AREAS):
                x, y, u, v = box
                tile = arrays[f"label_{i}"]
                if tile.shape != (v - y, u - x) or tile.dtype != np.uint8 or tile.std() < 4:
                    raise ValueError("Invalid job label")
                reader._patches[box] = tile
            for prefix, bank in (("timer", reader._time_digits), ("metre", reader._metre_digits)):
                if f"{prefix}_0" not in expected:
                    continue
                for digit in "0123456789":
                    parts = arrays[f"{prefix}_{digit}"]
                    if (
                        parts.ndim != 3
                        or parts.shape[1:] != (16, 14)
                        or not 1 <= len(parts) <= 32
                        or parts.dtype != np.float32
                        or not np.isfinite(parts).all()
                        or parts.min() < 0
                        or parts.max() > 255
                        or parts.std(axis=(1, 2)).min() < 4
                    ):
                        raise ValueError("Invalid numeral profile")
                    bank[digit] = parts
        return reader

    def _timer_parts(self, frame, gray, offset):
        score, (x, y) = _match(
            _crop(gray, (1666, 290, 1725, 316), offset), self._patches[_CLOCK[2]]
        )
        if score < 0.84 or abs(y - 2) > 1:
            return []
        return _glyphs(_crop(frame, (1657, 290, 1666 + x, 316), offset), clock=True)

    def _distance_parts(self, frame, gray, offset, i):
        top = (443, 505, 566)[i]
        score, (x, y) = _match(
            _crop(gray, (870, top - 2, 995, top + 28), offset), self._patches[_UNITS]
        )
        if score < 0.9 or abs(y - 2) > 1:
            return []
        center = _ROWS[i]
        return _glyphs(_crop(frame, (831, center - 16, 870 + x, center + 16), offset), clock=False)

    def parking_clock(self, frame) -> ParkingClock:
        if not _native(frame):
            return ParkingClock(True)
        return self._clock(frame, cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY))

    def _clock(self, frame, gray):
        title, offset = _locate(gray, _CLOCK[0], self._patches[_CLOCK[0]], 8)
        text, at = _locate(gray, _CLOCK[1], self._patches[_CLOCK[1]], 8)
        if max(title, text) < 0.44:
            # One remaining suffix or yellow counter is a suspect partial HUD.
            suffix, _ = _match(gray[284:322, 1658:1733], self._patches[_CLOCK[2]])
            b, g, r = cv2.split(frame[290:316, 1654:1687].astype(np.int16))
            yellow = np.count_nonzero(np.minimum(g, r) - b > 72)
            return ParkingClock(bool(suffix > 0.78 or yellow >= 12))
        if (
            min(title, text) < 0.9
            or offset != at
            or max(map(abs, offset)) > 4
            or not self._time_digits
        ):
            return ParkingClock(True)
        seconds = _read(self._timer_parts(frame, gray, offset), self._time_digits)
        return ParkingClock(True, seconds if seconds is not None and seconds <= 30 else None)

    def _panel(self, frame, gray):
        title = PANEL_TEMPLATE[1]
        score, offset = _locate(gray, title, self._patches[title])
        if score < 0.947:
            return None
        for box in PANEL_TEMPLATE[2:]:
            patch = _crop(gray, box, offset)
            ref = self._patches[box]
            if patch.max() < 0.85 * ref.max() or _match(patch, ref)[0] < 0.947:
                return None
        levels = []
        numbers = []
        for i, center in enumerate(_ROWS):
            band = _crop(gray, (1020, center - 9, 1204, center + 9), offset)
            if band.std() > 6:
                return None
            levels.append(float(band.mean()))
            # Geometry and unit labels are required even when OCR is disabled.
            parts = self._distance_parts(frame, gray, offset, i)
            if not parts:
                return None
            numbers.append(parts)
        low, other, high = sorted(levels)
        if not (31 <= low <= other <= 72 and 108 <= high <= 145 and high - other >= 36):
            return None
        return tuple(Job)[levels.index(high)], offset, numbers

    def __call__(self, frame, *, screen: str, at: float, distances: bool = False) -> JobObservation:
        """Observe one frame. The external screen guard always has veto power."""
        invalid = JobObservation(at, None, ParkingClock(True))
        if not _time(at) or screen not in ("nearby_jobs", "unknown") or not _native(frame):
            return invalid
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        result = self._panel(frame, gray)
        if result is None:
            return invalid
        focus, offset, numbers = result
        values = None
        if distances and self._metre_digits:
            raw = tuple(_read(parts, self._metre_digits) for parts in numbers)
            if None not in raw:
                values = raw
        return JobObservation(at, focus, self._clock(frame, gray), offset, values)


def confirmed_metres(
    first: JobObservation,
    second: JobObservation,
    *,
    requested: Job,
    now: float,
    healthy: bool,
    deadline: float | None = None,
) -> int | None:
    """Return one displayed distance only after two equal full readings."""
    decision = decide(
        first, second, requested=requested, now=now, healthy=healthy, deadline=deadline
    )
    if decision.action is Action.HOLD or first.metres is None:
        return None
    return first.metres[tuple(Job).index(requested)]

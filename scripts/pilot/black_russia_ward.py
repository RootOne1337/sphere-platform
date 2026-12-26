"""Passive hospital observations and a pure episode reducer.

The caller supplies fresh, ordered, native BGR frames for one character.
Only the two fixed hospital notices are matched. No text is transcribed.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from math import hypot
from pathlib import Path

import cv2
import numpy as np

from .black_russia_health import arc_fraction, bed_ready

Point = tuple[int, int]
_ARRIVAL_MAX = 0.35
_RELEASE_MIN = 0.96


@dataclass(frozen=True)
class Evidence:
    """One frame. Bed centres are screen pixels, notice positions are top rows."""

    injury: bool = False
    choice: bool = False
    arc: float | None = None
    ward: bool = False
    free: Point | None = None
    occupied: Point | None = None
    hand: bool = False
    ready: bool = False
    start_y: int | None = None
    discharge_y: int | None = None
    twins: tuple[Point, Point] | None = None


class Phase(str, Enum):
    UNKNOWN = "unknown"
    INJURY = "injury"
    CHOICE = "choice"
    WARD = "ward"
    BED_READY = "bed_ready"
    TREATING = "treating"
    HEALING = "healing"
    AWAIT_NOTICE = "await_notice"
    DISCHARGED = "discharged"


@dataclass(frozen=True)
class WardState:
    """Episode history. offer_respawn is true on the discharge transition only."""

    phase: Phase = Phase.UNKNOWN
    bed: Point | None = None
    initial_arc: float | None = None
    last_arc: float | None = None
    offer_respawn: bool = False


def _same_bed(a: Point | None, b: Point | None) -> bool:
    return a is not None and b is not None and hypot(a[0] - b[0], a[1] - b[1]) <= 12


def twin_approach(first: Evidence, second: Evidence, dt: float) -> Point | None:
    """Identify a stable left free-bed label. Does not authorize treatment."""
    if not 0.08 <= dt <= 1.5:
        return None
    for v in (first, second):
        if (
            v.twins is None
            or not v.ward
            or v.hand
            or v.ready
            or v.free
            or v.occupied
            or v.injury
            or v.choice
            or v.start_y is not None
            or v.discharge_y is not None
            or v.arc is None
            or not 0 < v.arc < _ARRIVAL_MAX
        ):
            return None
    if not all(_same_bed(a, b) for a, b in zip(first.twins, second.twins, strict=True)):
        return None
    return second.twins[0]


def advance(state: WardState, seen: Evidence) -> WardState:
    """Consume one observation. Never infer a discharge from health alone.

    Start with WardState() after a change of character, a scene cut or a long
    capture gap. Missing observations cannot substitute for episode evidence.
    """
    if seen.injury:
        return WardState(Phase.INJURY)
    if seen.choice:
        return WardState(Phase.CHOICE)
    if state.phase == Phase.DISCHARGED:
        return WardState(Phase.DISCHARGED)

    hp = seen.arc
    if hp is None or not 0 < hp <= 1:
        return WardState()
    if state.phase == Phase.CHOICE:
        if seen.ward and hp < _ARRIVAL_MAX and seen.start_y is None and seen.discharge_y is None:
            return WardState(Phase.WARD)
        return WardState()
    if state.phase in (Phase.WARD, Phase.BED_READY):
        if seen.discharge_y is not None:
            return WardState()
        if seen.start_y is not None:
            # Fresh treatment notice after a free bed with the hand in reach.
            if (
                state.phase == Phase.BED_READY
                and _same_bed(state.bed, seen.occupied)
                and seen.free is None
                and seen.hand
                and hp < _RELEASE_MIN
            ):
                return WardState(Phase.TREATING, state.bed, hp, hp)
            return WardState()
        if (
            seen.ready
            and seen.hand
            and seen.free is not None
            and seen.occupied is None
            and hp < _RELEASE_MIN
        ):
            return WardState(Phase.BED_READY, seen.free)
        return WardState(Phase.WARD) if hp < _ARRIVAL_MAX else WardState()

    if state.phase not in (Phase.TREATING, Phase.HEALING, Phase.AWAIT_NOTICE):
        return WardState()
    if state.initial_arc is None or state.last_arc is None or hp < state.last_arc or not seen.hand:
        return WardState()
    increased = hp > state.initial_arc
    released = (
        hp >= _RELEASE_MIN
        and increased
        and seen.occupied is None
        and _same_bed(state.bed, seen.free)
    )
    if seen.discharge_y is not None:
        if released:
            return WardState(Phase.DISCHARGED, offer_respawn=True)
        return WardState()
    if released:
        return WardState(Phase.AWAIT_NOTICE, state.bed, state.initial_arc, hp)
    if (
        state.phase == Phase.AWAIT_NOTICE
        or seen.free is not None
        or not _same_bed(state.bed, seen.occupied)
    ):
        return WardState()
    phase = Phase.HEALING if increased else Phase.TREATING
    return WardState(phase, state.bed, state.initial_arc, hp)


# Crop coordinates use exclusive right and bottom edges on native 1920 x 1080.
# Fixed service notices use monochrome text masks. Ward landmarks are reduced
# to one quarter of their original dimensions.
_REFERENCES = {
    "injury": ("253-status", (640, 319, 1310, 374)),
    "ack": ("253-status", (921, 711, 999, 767)),
    "icu": ("254-injured", (1162, 841, 1422, 891)),
    "wait": ("254-injured", (511, 841, 748, 891)),
    "near": ("255-hospital", (560, 460, 760, 564)),
    "left": ("255-hospital", (320, 300, 520, 404)),
    "right": ("255-hospital", (1200, 300, 1400, 404)),
    "hand": ("274-bed", (1377, 915, 1445, 986)),
    "word": ("274-bed", (524, 426, 978, 460)),
    "free": ("274-bed", (536, 434, 956, 464)),
    "busy": ("277-check", (554, 434, 794, 464)),
    "start": ("275-bed-choice", (366, 235, 1219, 259)),
    "discharge": ("280-bed-state", (366, 235, 1004, 259)),
}
_LANDMARKS = {"near": 0.96, "left": 0.80, "right": 0.75}


def _native(frame: np.ndarray) -> bool:
    return (
        isinstance(frame, np.ndarray) and frame.shape == (1080, 1920, 3) and frame.dtype == np.uint8
    )


def _features(name: str, crop: np.ndarray) -> np.ndarray:
    if name in _LANDMARKS:
        return cv2.resize(
            cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY),
            None,
            fx=0.25,
            fy=0.25,
            interpolation=cv2.INTER_AREA,
        )
    if name in ("free", "busy"):
        return cv2.inRange(crop, (0, 201, 201), (79, 255, 255))
    if name in ("hand", "word"):
        return cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    return cv2.inRange(crop, (190, 190, 190), (255, 255, 255))


def _locate(region: np.ndarray, sample: np.ndarray, minimum: float) -> Point | None:
    result = cv2.matchTemplate(region, sample, cv2.TM_CCOEFF_NORMED)
    _, score, _, origin = cv2.minMaxLoc(result)
    return origin if score >= minimum else None


class WardReader:
    """Reusable local profile. No input frames are retained between observations."""

    def __init__(self, templates: dict[str, np.ndarray]):
        if set(templates) != set(_REFERENCES):
            raise ValueError("Incomplete ward profile")
        self._templates = {}
        for name, (_, (x, y, x2, y2)) in _REFERENCES.items():
            ref = templates[name]
            scale = 4 if name in _LANDMARKS else 1
            shape = ((y2 - y) // scale, (x2 - x) // scale)
            if ref.shape != shape or ref.dtype != np.uint8 or ref.std() < 8:
                raise ValueError(f"Invalid ward profile feature {name}")
            self._templates[name] = ref.copy()

    @classmethod
    def calibrate(cls, folder: str | Path) -> WardReader:
        """Extract only the documented control, notice and location patches."""
        templates = {}
        previous = None
        frame = None
        for name, (stem, (x, y, x2, y2)) in _REFERENCES.items():
            if frame is None or stem != previous:
                frame = cv2.imread(str(Path(folder) / (stem + ".png")))
                if not _native(frame):
                    raise ValueError(f"Expected a native frame for {stem}")
                previous = stem
            templates[name] = _features(name, frame[y:y2, x:x2])
        return cls(templates)

    def save(self, path: str | Path) -> None:
        with Path(path).open("wb") as stream:
            np.savez_compressed(stream, **self._templates)

    @classmethod
    def load(cls, path: str | Path) -> WardReader:
        with np.load(path, allow_pickle=False) as archive:
            return cls(dict(archive))

    def _fixed(self, frame: np.ndarray, name: str, minimum: float = 0.94) -> bool:
        x, y, x2, y2 = _REFERENCES[name][1]
        area = _features(name, frame[y - 12 : y2 + 12, x - 12 : x2 + 12])
        return _locate(area, self._templates[name], minimum) is not None

    def _ward(self, frame: np.ndarray) -> bool:
        matches = []
        for name, minimum in _LANDMARKS.items():
            x, y, x2, y2 = _REFERENCES[name][1]
            area = _features(name, frame[y - 28 : y2 + 28, x - 220 : x2 + 220])
            loc = _locate(area, self._templates[name], minimum)
            if loc is None:
                return False
            matches.append(loc)
        # Bound the spread of displacements across three separate view patches.
        return np.ptp([p[0] for p in matches]) <= 24 and np.ptp([p[1] for p in matches]) <= 4

    def _notice(self, frame: np.ndarray, name: str) -> int | None:
        x, _, x2, _ = _REFERENCES[name][1]
        area = _features(name, frame[:265, x - 6 : x2 + 6])
        loc = _locate(area, self._templates[name], 0.90 if name == "discharge" else 0.82)
        return loc[1] if loc is not None else None

    def _paired_beds(self, frame: np.ndarray) -> tuple[Point, Point] | None:
        """A wide view of two opposite beds. No single action target yet."""
        area = _features("free", frame[306:592, 80:1850])
        if _locate(area, self._templates["busy"], 0.80) is not None:
            return None
        match = cv2.matchTemplate(area, self._templates["free"], cv2.TM_CCOEFF_NORMED)
        y, x = np.nonzero(match >= 0.91)
        if not len(x):
            return None
        clusters = np.split(np.argsort(x), np.flatnonzero(np.diff(np.sort(x)) > 5) + 1)
        if len(clusters) != 2:
            return None
        centers = []
        for indices in clusters:
            if np.ptp(x[indices]) > 4 or np.ptp(y[indices]) > 4:
                return None
            best = indices[np.argmax(match[y[indices], x[indices]])]
            centers.append((int(x[best]) + 290, int(y[best]) + 321))
        left, right = centers
        if not (
            350 <= left[0] <= 685
            and 1245 <= right[0] <= 1580
            and 380 < left[1] < 500
            and 380 < right[1] < 500
            and abs(left[1] - right[1]) <= 6
        ):
            return None
        return left, right

    def _bed_labels(self, frame: np.ndarray) -> tuple[Point | None, Point | None]:
        # Only scan bands with enough yellow pixels for a status line. Refuse
        # competing strong matches, even when both captions indicate free beds.
        mask = _features("free", frame[230:660, 100:1600])
        counts = cv2.reduce(mask, 1, cv2.REDUCE_SUM, dtype=cv2.CV_32S)
        rows = np.flatnonzero(counts.ravel() >= 40 * 255)
        if not rows.size:
            return None, None
        found = {}
        for group in np.split(rows, np.flatnonzero(np.diff(rows) > 7) + 1):
            top = max(int(group[0]) - 13, 0)
            band = mask[top : int(group[-1]) + 17]
            if len(band) < 30:
                continue
            # The busy label uses only the left prefix because another overlay
            # can cover the suffix. Both offsets refer to the full label centre.
            for name, threshold, offset in (("free", 0.90, 210), ("busy", 0.80, 192)):
                response = cv2.matchTemplate(band, self._templates[name], cv2.TM_CCOEFF_NORMED)
                ys, xs = np.nonzero(response >= threshold)
                if not len(xs):
                    continue
                if found or np.ptp(xs) > 4 or np.ptp(ys) > 4:
                    return None, None
                _, _, _, (x, y) = cv2.minMaxLoc(response)
                found[name] = (100 + x + offset, 230 + top + y + 15)
        return found.get("free"), found.get("busy")

    def __call__(self, frame: np.ndarray) -> Evidence:
        if not _native(frame):
            return Evidence()
        # The choice buttons also appear beneath the injury overlay.
        injury, ack = self._fixed(frame, "injury"), self._fixed(frame, "ack")
        if injury or ack:
            return Evidence(injury=injury and ack)
        if self._fixed(frame, "icu") and self._fixed(frame, "wait"):
            return Evidence(choice=True)
        arc = arc_fraction(frame)
        if arc is None:
            return Evidence()

        hand = self._fixed(frame, "hand", 0.80)
        ward = bool(arc < _ARRIVAL_MAX and self._ward(frame))
        twins = self._paired_beds(frame) if not hand and arc < _ARRIVAL_MAX else None
        free, occupied = self._bed_labels(frame) if twins is None else (None, None)
        ready = (
            free is not None
            and occupied is None
            and hand
            and bed_ready(frame, self._templates["word"], self._templates["hand"])
        )
        return Evidence(
            arc=arc,
            ward=ward or twins is not None,
            twins=twins,
            free=free,
            occupied=occupied,
            hand=hand,
            ready=ready,
            start_y=self._notice(frame, "start"),
            discharge_y=self._notice(frame, "discharge"),
        )

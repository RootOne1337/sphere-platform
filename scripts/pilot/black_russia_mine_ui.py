"""Passive 1920 x 1080 mine UI classification from caller-supplied local frames.

A single observation is tentative. Compare two independent frames with
confirm_phase. No capture, waiting, input, path finding or payment inference.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

import cv2
import numpy as np

from .black_russia_meter import MeterReference, Reading, meter_outcome, read_meter

Box = tuple[int, int, int, int]
_MIN = 0.94
_TITLE = (633, 750, 1042, 807)
_BODY = (633, 831, 1750, 950)
_NEXT = (1652, 1004, 1796, 1059)
_HEADER = (1478, 266, 1645, 297)
_TASK = (1478, 308, 1739, 363)
_MIC = (80, 550, 144, 642)
_DIG = (849, 574, 1070, 608)
_ICON = (77, 419, 152, 480)
_UNIT = (198, 430, 224, 464)
_AMOUNT = (171, 427, 311, 467)


@dataclass(frozen=True)
class _Dialog:
    source: str
    label: str
    button: Box
    tail: Box
    text: Box = _BODY


# The button and title can appear well before the last words are drawn.
# Receipt text ends above the personalised second line.
_DIALOGS = {
    "foreman": _Dialog("1019-inside-end", "Да", (1560, 993, 1647, 1040), (1575, 836, 1742, 876)),
    "tour_locker": _Dialog("1022-tutorial-0-current", "Далее", _NEXT, (1125, 877, 1290, 916)),
    "tour_dig": _Dialog("1022-tutorial-1-current", "Далее", _NEXT, (1305, 877, 1476, 916)),
    "tour_belt": _Dialog("1022-tutorial-2-current", "Далее", _NEXT, (635, 916, 771, 950)),
    "take_shift": _Dialog(
        "1023-foreman-end", "За работу!", (1505, 992, 1700, 1040), (1050, 877, 1240, 916)
    ),
    "receipt": _Dialog(
        "1065-receipt-end",
        "Хорошо",
        (1484, 991, 1722, 1040),
        (1500, 835, 1690, 874),
        (635, 831, 1723, 874),
    ),
}
_TASKS = {"locker": "1025-locker-end", "find_ore": "1030-outfit-end", "carry": "1048-tap-end"}


@dataclass(frozen=True)
class Observation:
    phase: str
    t: float | None
    score: float = 0.0
    meter: Reading | None = None
    _hud: tuple[int, ...] | None = field(default=None, repr=False, compare=False)

    # The archived hierarchy exposes only the renderer, no in-game button.
    xpath: ClassVar[None] = None

    @property
    def label(self) -> str | None:
        return _DIALOGS[self.phase].label if self.phase in _DIALOGS else None

    @property
    def action_roi(self) -> Box | None:
        return _DIALOGS[self.phase].button if self.phase in _DIALOGS else None


@dataclass(frozen=True)
class Handoff:
    """score is a visual difference, never a confidence or currency amount."""

    kind: str = "unconfirmed"
    score: float | None = None


def _number(value):
    return type(value) in (int, float) and 0 <= value <= 2**53


def _native(frame):
    return (
        isinstance(frame, np.ndarray) and frame.shape == (1080, 1920, 3) and frame.dtype == np.uint8
    )


def _gray(frame, box):
    x, y, u, v = box
    return cv2.cvtColor(frame[y:v, x:u], cv2.COLOR_BGR2GRAY)


def _template(frame, box):
    patch = _gray(frame, box)
    if patch.std() < 5:
        raise ValueError("empty mine UI reference")
    patch.flags.writeable = False
    return patch


def _match(frame, box, template):
    # Normalised correlation alone also matches the dim quest behind a modal.
    patch = _gray(frame, box)
    if patch.max() < 0.70 * template.max():
        return 0.0
    return float(cv2.matchTemplate(patch, template, cv2.TM_CCOEFF_NORMED)[0, 0])


def _hud(frame, icon, unit):
    # Register both the shift icon and the variable-position currency suffix.
    # Retain only coarse ink counts, with the suffix and background excluded.
    if _match(frame, _ICON, icon) < _MIN:
        return None
    panel = _gray(frame, _AMOUNT)
    _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(panel, unit, cv2.TM_CCOEFF_NORMED))
    if score < _MIN or not 2 <= y <= 4 or x < 22 or panel[:, x + 26 :].max(initial=0) >= 183:
        return None
    mask = panel >= 183
    mask[:, x:] = False
    rows, cols = np.nonzero(mask)
    if (
        len(rows) < 70
        or not 2 <= cols.min() <= 10
        or not 8 <= rows.min() <= 12
        or not 29 <= rows.max() <= 33
        or not 5 <= x - cols.max() <= 12
    ):
        return None
    return tuple(mask.reshape(4, 10, 20, 7).sum(axis=(1, 3)).ravel().tolist())


class MineUI:
    """Build once from trusted local PNG stems. Keep only fixed generic regions."""

    def __init__(self, load):
        def source(stem):
            frame = load(stem)
            if not _native(frame):
                raise ValueError(f"invalid mine UI reference {stem}")
            return frame

        self._dialogs = {}
        for phase, d in _DIALOGS.items():
            f = source(d.source)
            self._dialogs[phase] = tuple(_template(f, box) for box in (d.text, d.tail, d.button))
            if phase == "foreman":
                self._title = _template(f, _TITLE)
        self._tasks = {}
        for phase, stem in _TASKS.items():
            f = source(stem)
            self._tasks[phase] = _template(f, _TASK)
            if phase == "locker":
                self._header, self._mic = _template(f, _HEADER), _template(f, _MIC)
            if phase == "find_ore":
                self._icon, self._unit = _template(f, _ICON), _template(f, _UNIT)
        self._dig = _template(source("1040-spot-end"), _DIG)
        self._meter = MeterReference.from_frame(source("1041-metal-end"))

    @classmethod
    def from_folder(cls, folder):
        """Load a private flow directory. Missing or invalid references fail at build time."""

        def load(stem):
            raw = (Path(folder) / f"{stem}.png").read_bytes()
            return cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_UNCHANGED) if raw else None

        return cls(load)

    def read(self, frame, *, t) -> Observation:
        """Return a tentative phase or unknown. t is a monotonic timestamp in seconds."""
        unknown = Observation("unknown", t if _number(t) else None)
        if not _native(frame) or unknown.t is None:
            return unknown
        title = _match(frame, _TITLE, self._title)
        header = _match(frame, _HEADER, self._header)
        quest = header >= _MIN
        reading = read_meter(frame, self._meter, t=t)
        if reading is not None:
            if title >= 0.65 or quest:
                return unknown
            return Observation("meter", t, reading.score, reading)
        if title >= 0.65:
            if quest or title < _MIN:
                return unknown
            matches = []
            for phase, (text, tail, button) in self._dialogs.items():
                d = _DIALOGS[phase]
                score = min(title, _match(frame, d.button, button), _match(frame, d.tail, tail))
                if score >= _MIN:
                    score = min(score, _match(frame, d.text, text))
                    if score >= _MIN:
                        matches.append((phase, score))
            if len(matches) != 1:
                return unknown
            phase, score = matches[0]
        elif quest:
            matches = [(p, _match(frame, _TASK, ref)) for p, ref in self._tasks.items()]
            matches = [(p, min(header, s)) for p, s in matches if s >= _MIN]
            if len(matches) != 1:
                return unknown
            phase, score = matches[0]
            dig = _match(frame, _DIG, self._dig)
            mic = _match(frame, _MIC, self._mic)
            if dig >= 0.65:
                if phase != "find_ore" or dig < _MIN or mic >= _MIN:
                    return unknown
                phase, score = "digging", min(score, dig)
            elif mic >= _MIN:
                score = min(score, mic)
            else:
                # The HUD alone can persist behind chat or a transition.
                return unknown
        else:
            return unknown
        hud = (
            _hud(frame, self._icon, self._unit)
            if phase in ("carry", "find_ore", "receipt")
            else None
        )
        return Observation(phase, t, score, _hud=hud)


def confirm_phase(first, second) -> Observation | None:
    """Require two independent, recent observations in order, within one scene."""
    for q in (first, second):
        if not isinstance(q, Observation) or not _number(q.t) or not _number(q.score):
            return None
        if q.phase == "meter":
            if not isinstance(q.meter, Reading) or q.meter.t != q.t or q.meter.score != q.score:
                return None
        elif (
            q.phase not in (*_DIALOGS, *_TASKS, "digging")
            or q.meter is not None
            or not _MIN <= q.score <= 1
        ):
            return None
    if (
        first.phase != second.phase
        or second.t <= first.t
        or not first.t + 0.08 <= second.t <= first.t + 2
    ):
        return None
    if first.meter and meter_outcome(first.meter, second.meter) != "unchanged":
        return None
    return second


def _nearby(before_pair, after_pair):
    for pair in (before_pair, after_pair):
        if not isinstance(pair, (tuple, list)) or len(pair) != 2 or not confirm_phase(*pair):
            return False
    return before_pair[1].t < after_pair[0].t <= before_pair[1].t + 8


def _change(before_pair, after_pair):
    def difference(a, b):
        return sum(abs(x - y) for x, y in zip(a, b, strict=True)) / (sum(a) + sum(b))

    counts = [q._hud for q in (*before_pair, *after_pair)]
    for cells in counts:
        if (
            not isinstance(cells, tuple)
            or len(cells) != 80
            or not all(type(v) is int and 0 <= v <= 70 for v in cells)
            or sum(cells) < 70
        ):
            return None
    a, b, c, d = counts
    if max(difference(a, b), difference(c, d)) > 0.03:
        return None
    return min(difference(x, y) for x in (a, b) for y in (c, d))


def handoff(before_pair, after_pair) -> Handoff:
    """Check a nearby carry → receipt or carry → changed counter + find_ore transition."""
    if not _nearby(before_pair, after_pair) or before_pair[1].phase != "carry":
        return Handoff()
    phase = after_pair[1].phase
    if phase not in ("receipt", "find_ore"):
        return Handoff()
    score = _change(before_pair, after_pair)
    if phase == "receipt":
        return Handoff("receipt", score)
    if score is not None and score >= 0.14:
        return Handoff("hud_changed", score)
    return Handoff(score=score)


def returned_to_ore(before_pair, after_pair) -> bool:
    """Distinguish a return after the belt from the identical initial ore task."""
    if not _nearby(before_pair, after_pair) or after_pair[1].phase != "find_ore":
        return False
    return (
        before_pair[1].phase == "receipt" or handoff(before_pair, after_pair).kind == "hud_changed"
    )

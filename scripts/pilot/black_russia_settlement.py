"""Passive mine closeout evidence. No capture, account access, input or polling.

A local profile uses two separately labelled fonts. Unreadable digits or an
incomplete statement never imply payment. The left shift counter is not money
credited to the top-right balance.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

import cv2
import numpy as np

_OFFER = (
    (630, 748, 1003, 807),  # foreman
    (635, 823, 1317, 893),  # full question
    (1135, 835, 1309, 885),  # last words
    (1081, 981, 1390, 1044),  # red choice
    (1446, 982, 1772, 1044),  # green choice
    (77, 419, 152, 480),  # shift icon, excluding the counter
    (1280, 858, 1305, 875),  # final ellipsis can still be typing after the words
)
_GOAL = (1478, 266, 1645, 297)
_BALANCE = (1650, 140, 1880, 181)
_NUMBERS = (850, 232, 1370, 262)
_PREFIX = (355, 234, 851, 262)


@dataclass(frozen=True)
class Settlement:
    kg: int
    rubles: int
    before: int
    after: int


@dataclass(frozen=True)
class Evidence:
    t: float
    phase: str
    balance: int | None = None
    kg: int | None = None
    rubles: int | None = None


def _consistent(value):
    return (
        isinstance(value, Settlement)
        and all(type(n) is int and n > 0 for n in (value.kg, value.rubles, value.after))
        and type(value.before) is int
        and value.before >= 0
        and value.after - value.before == value.rubles
    )


def _time(t):
    return type(t) in (float, int) and 0 <= t <= 2**53


def _native(frame):
    return (
        isinstance(frame, np.ndarray) and frame.shape == (1080, 1920, 3) and frame.dtype == np.uint8
    )


def _crop(frame, box):
    x, y, u, v = box
    return frame[y:v, x:u]


def _gray(frame, box):
    return cv2.cvtColor(_crop(frame, box), cv2.COLOR_BGR2GRAY)


def _template(frame, box):
    patch = _gray(frame, box)
    if patch.std() < 5:
        raise ValueError("empty closeout reference")
    return patch


def _match(frame, box, template, margin=0):
    x, y, u, v = box
    patch = _gray(frame, (x - margin, y, u + margin, v))
    return (
        patch.max() >= 0.7 * template.max()
        and cv2.matchTemplate(patch, template, cv2.TM_CCOEFF_NORMED).max() >= 0.94
    )


def _glyphs(frame, *, yellow):
    """Segment every component in one line. Reject extra strokes, merged or cut digits."""
    box = _NUMBERS if yellow else _BALANCE
    low, high = ((0, 158, 158), (155, 255, 255)) if yellow else ((180, 180, 180), (255, 255, 255))
    mask = cv2.inRange(_crop(frame, box), low, high)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    glyphs = []
    for i, (x, y, w, h, area) in enumerate(stats[1:].tolist(), 1):
        if area < 4:
            continue
        if yellow:
            valid = 6 <= y <= 8 and 13 <= h <= 15 and 4 <= w <= 15
        else:
            valid = 7 <= y <= 9 and 17 <= h <= 20 and 7 <= w <= 22
        if not valid or area < 20 or x == 0 or x + w == mask.shape[1]:
            return []
        mask_i = np.uint8(labels[y : y + h, x : x + w] == i)
        glyphs.append((box[0] + x, mask_i))
    return sorted(glyphs, key=lambda g: g[0])


def _end(glyph):
    return glyph[0] + glyph[1].shape[1]


def _statement(frame):
    # The white wording moves with the two yellow numbers. Find both groups
    # before comparing the middle and trailing tokens at their actual positions.
    glyphs = _glyphs(frame, yellow=True)
    if not glyphs or not 854 <= glyphs[0][0] <= 858:
        return None
    gaps = [b[0] - _end(a) for a, b in zip(glyphs, glyphs[1:])]
    breaks = [i + 1 for i, gap in enumerate(gaps) if 254 <= gap <= 262]
    if len(breaks) != 1 or any(not -1 <= gap <= 6 and not 254 <= gap <= 262 for gap in gaps):
        return None
    weight, pay = glyphs[: breaks[0]], glyphs[breaks[0] :]
    middle, last = _end(weight[-1]) + 4, _end(pay[-1]) + 4
    return weight, pay, (_PREFIX, (middle, 234, middle + 250, 262), (last, 234, last + 94, 262))


def _learn(alphabet, glyphs, text):
    if len(glyphs) != len(text):
        raise ValueError("closeout transcription length")
    for (_, patch), char in zip(glyphs, text, strict=True):
        alphabet.setdefault(char, []).append(patch)


def _similar(patch, reference):
    h, w = patch.shape
    rh, rw = reference.shape
    if abs(h - rh) > 1 or abs(w - rw) > 2:
        return 0.0
    # Allow a one-pixel difference in antialiasing while keeping all strokes in the score.
    tile = np.zeros((28, 28), np.uint8)
    tile[3 : 3 + h, 3 : 3 + w] = patch
    fixed = np.zeros((26, 26), np.uint8)
    fixed[2 : 2 + rh, 2 : 2 + rw] = reference
    return float(cv2.matchTemplate(tile, fixed, cv2.TM_CCORR_NORMED).max())


def _decode(alphabet, glyphs, *, balance=False):
    if not glyphs:
        return None
    text = ""
    for _, patch in glyphs:
        scores = sorted(
            (max(_similar(patch, t) for t in templates), char)
            for char, templates in alphabet.items()
        )
        score, char = scores[-1]
        if len(scores) < 2 or score < (0.955 if balance else 0.90) or score - scores[-2][0] < 0.10:
            return None
        text += char
    if balance:
        # The complete balance, including its suffix, is centred at x=1810.5.
        # Missing a leading symbol must not silently produce a smaller number.
        centre = (glyphs[0][0] + _end(glyphs[-1])) / 2
        if (
            not text.endswith("P")
            or abs(centre - 1810.5) > 2
            or any(not -1 <= b[0] - _end(a) <= 10 for a, b in zip(glyphs, glyphs[1:]))
        ):
            return None
        text = text[:-1]
    if not text.isdecimal() or (len(text) > 1 and text.startswith("0")):
        return None
    return int(text)


class SettlementReader:
    """Calibrate with trusted native BGR references and a human transcription."""

    def __init__(self, offer, before, after, labels: Settlement):
        if not _consistent(labels) or not all(_native(f) for f in (offer, before, after)):
            raise ValueError("invalid closeout calibration")
        self._offer = [_template(offer, box) for box in _OFFER]
        self._goal = _template(before, _GOAL)
        parsed = _statement(after)
        if parsed is None:
            raise ValueError("missing workday statement")
        weight, pay, boxes = parsed
        self._words = [_template(after, box) for box in boxes]
        self._yellow, self._white = {}, {}
        _learn(self._yellow, weight, str(labels.kg))
        _learn(self._yellow, pay, str(labels.rubles))
        _learn(self._white, _glyphs(before, yellow=False), f"{labels.before}P")
        _learn(self._white, _glyphs(after, yellow=False), f"{labels.after}P")
        for frame, expected in (
            (offer, Evidence(0, "offer")),
            (before, Evidence(0, "balance", labels.before)),
            (after, Evidence(0, "statement", labels.after, labels.kg, labels.rubles)),
        ):
            if self.read(frame, t=0, healthy=True) != expected:
                raise ValueError("ambiguous closeout calibration")

    @classmethod
    def from_folder(cls, folder):
        """Rebuild from the three local, manually transcribed reference PNGs."""

        def load(stem):
            data = (Path(folder) / f"{stem}.png").read_bytes()
            return (
                cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED) if data else None
            )

        return cls(
            load("1153-offer-end"),
            load("1154-leave-end"),
            load("1154-leave-later"),
            Settlement(136, 3264, 200, 3464),
        )

    def read(self, frame, *, t, healthy=None) -> Evidence | None:
        """One provisional reading. The caller must attest a healthy linked session."""
        if healthy is not True or not _time(t) or not _native(frame):
            return None
        if _match(frame, _OFFER[0], self._offer[0]):
            if _match(frame, _PREFIX, self._words[0]):
                return None
            if not all(
                _match(frame, box, ref) for box, ref in zip(_OFFER, self._offer, strict=True)
            ):
                return None
            b, g, r, _ = cv2.mean(_crop(frame, _OFFER[3]))
            if r - max(b, g) < 100:
                return None
            b, g, r, _ = cv2.mean(_crop(frame, _OFFER[4]))
            return Evidence(t, "offer") if g - max(b, r) >= 75 else None
        balance = _decode(self._white, _glyphs(frame, yellow=False), balance=True)
        if balance is None:
            return None
        if _match(frame, _GOAL, self._goal):
            if _match(frame, _PREFIX, self._words[0]):
                return None
            return Evidence(t, "balance", balance)
        parsed = _statement(frame)
        if parsed is None:
            return None
        weight, pay, boxes = parsed
        if not all(_match(frame, box, ref, 2) for box, ref in zip(boxes, self._words, strict=True)):
            return None
        kg, rubles = _decode(self._yellow, weight), _decode(self._yellow, pay)
        if not kg or not rubles:
            return None
        return Evidence(t, "statement", balance, kg, rubles)


def confirm_pair(a, b) -> Evidence | None:
    """Use two independently captured, nearby readings with identical values."""
    for q in (a, b):
        if not isinstance(q, Evidence) or not _time(q.t):
            return None
        if q.phase == "offer":
            if q != Evidence(q.t, "offer"):
                return None
        elif type(q.balance) is not int or q.balance < 0:
            return None
        elif q.phase == "balance":
            if q.kg is not None or q.rubles is not None:
                return None
        elif q.phase != "statement" or any(type(v) is not int or v <= 0 for v in (q.kg, q.rubles)):
            return None
    if b.t <= a.t or not a.t + 0.12 <= b.t <= a.t + 1.5 or b != replace(a, t=b.t):
        return None
    return b


def verify_settlement(offer_pair, before_pair, after_pair) -> Settlement | None:
    """Require offer → pre-credit balance → itemised payment, in the same linked session."""
    prior = None
    for phase, pair in (("offer", offer_pair), ("balance", before_pair), ("statement", after_pair)):
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            return None
        sample = confirm_pair(*pair)
        if sample is None or sample.phase != phase:
            return None
        if prior is not None and not prior.t < pair[0].t <= prior.t + 4:
            return None
        prior = sample
    before, after = before_pair[1], after_pair[1]
    result = Settlement(after.kg, after.rubles, before.balance, after.balance)
    return result if _consistent(result) else None

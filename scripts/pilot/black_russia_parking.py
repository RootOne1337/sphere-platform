"""Passive scooter rental and parking evidence from linked 1920 x 1080 frames.

No controls, captures or polling. Monetary evidence and parking evidence are
independent. A hidden clock, zero seconds, travelled distance and the rental
counter are never proof of either departure or towing.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import cv2
import numpy as np

from .black_russia_job_choice import JobReader, ParkingClock
from .black_russia_pickup import AMOUNT, PANELS
from .black_russia_settlement import _decode, _learn

_OFFER = PANELS["scooter_offer"][1:]
# The wide text can still correlate if half the last zero is obscured.
# Inspect the complete amount at a second, tighter scale.
_AMOUNT = (*AMOUNT, (958, 500, 1114, 534), (958, 504, 1000, 529))
_RIDE = ((1540, 922, 1631, 983), (1774, 902, 1810, 1002))
_SPENT = ((839, 998, 992, 1025), (993, 998, 1033, 1025), (1034, 998, 1115, 1025))
_TOW = (
    (770, 982, 941, 1006),
    (806, 982, 840, 1006),  # negation in the first line
    (941, 982, 1193, 1006),
    (769, 1007, 918, 1032),
    (918, 1007, 1092, 1032),
)


@dataclass(frozen=True)
class ParkingFrame:
    """Provisional. A single frame cannot verify an event."""

    t: float
    screen: Literal["offer", "ride", "tow_notice"]
    clock: ParkingClock
    balance: int | None = None
    price: int | None = None
    receipt: int | None = None


@dataclass(frozen=True)
class ParkingStatus:
    state: Literal["unknown", "countdown", "expired", "towed"]
    seconds: int | None = None


@dataclass(frozen=True)
class RentalAudit:
    price: int
    before: int
    after: int
    receipt: int | None

    @property
    def balance_drop(self) -> int:
        return self.before - self.after

    @property
    def verified_charge(self) -> int | None:
        """A matching expense message and balance drop are both required."""
        if self.receipt == self.balance_drop and self.balance_drop > 0:
            return self.receipt
        return None

    @property
    def result(self) -> str:
        if self.verified_charge is not None:
            return "matched" if self.price == self.verified_charge else "price_mismatch"
        if self.receipt is None and self.balance_drop == 0:
            return "unchanged"
        return "unreconciled"


def _time(t):
    return type(t) in (float, int) and 0 <= t < 2**53


def _valid(q):
    if (
        not isinstance(q, ParkingFrame)
        or not _time(q.t)
        or not isinstance(q.clock, ParkingClock)
        or type(q.clock.visible) is not bool
        or q.balance is not None
        and (type(q.balance) is not int or q.balance < 0)
    ):
        return False
    s = q.clock.seconds
    if s is not None and (not q.clock.visible or type(s) is not int or not 0 <= s <= 30):
        return False
    if q.screen == "ride":
        return q.price is None and (
            q.receipt is None or type(q.receipt) is int and q.receipt == 100
        )
    if q.receipt is not None or q.clock.visible:
        return False
    if q.screen == "offer":
        return type(q.price) is int and q.price in (0, 100)
    return q.screen == "tow_notice" and q.price is None


def _pair(a, b):
    return (
        _valid(a)
        and _valid(b)
        and a.screen == b.screen
        and a.t < b.t
        and a.t + 0.18 <= b.t <= a.t + 0.95
    )


def confirm_parking(a, b, *, now: float, healthy: bool) -> ParkingStatus:
    """Verify a recent clock or two complete towing notices from the same rental."""
    unknown = ParkingStatus("unknown")
    if healthy is not True or not _time(now) or not _pair(a, b) or not b.t <= now <= b.t + 0.4:
        return unknown
    if b.screen == "tow_notice":
        return ParkingStatus("towed")
    x, y = a.clock.seconds, b.clock.seconds
    if b.screen != "ride" or x is None or y is None or not 0 <= x - y <= 1 or (y == 0 and x != 0):
        return unknown
    return ParkingStatus("expired" if y == 0 else "countdown", y)


def verify_rental(
    before_pair, after_pair, *, accepted_at: float, now: float, healthy: bool
) -> RentalAudit | None:
    """Compare two offer and two settled ride readings around one known acceptance.

    The caller must attest continuity of the healthy linked session and the
    absence of another transaction. All times are monotonic seconds.
    """
    if healthy is not True or not _time(accepted_at) or not _time(now):
        return None
    for pair, screen in ((before_pair, "offer"), (after_pair, "ride")):
        if not isinstance(pair, (tuple, list)) or len(pair) != 2 or not _pair(*pair):
            return None
        a, b = pair
        if (
            b.screen != screen
            or b.balance is None
            or a.balance != b.balance
            or a.price != b.price
            or a.receipt != b.receipt
        ):
            return None
    before, after = before_pair[-1], after_pair[-1]
    if (
        not before.t < accepted_at <= before.t + 2
        or after_pair[0].t <= accepted_at
        or after_pair[0].t < accepted_at + 1
        or after.t > accepted_at + 9
        or not after.t <= now <= after.t + 0.4
    ):
        return None
    return RentalAudit(before.price, before.balance, after.balance, after.receipt)


def _native(frame):
    return (
        isinstance(frame, np.ndarray) and frame.dtype == np.uint8 and frame.shape == (1080, 1920, 3)
    )


def _gray(f, box):
    x, y, u, v = box
    return cv2.cvtColor(f[y:v, x:u], cv2.COLOR_BGR2GRAY)


def _references(f, boxes):
    refs = [(box, _gray(f, box)) for box in boxes]
    if any(tile.std() < 8 for _, tile in refs):
        raise ValueError("Missing rental reference")
    return refs


def _matches(f, refs):
    for box, reference in refs:
        patch = _gray(f, box)
        if patch.max() < 0.78 * reference.max():
            return False
        if cv2.matchTemplate(patch, reference, cv2.TM_CCOEFF_NORMED)[0, 0] < 0.95:
            return False
    return True


def _digits(f):
    # The price modal dims the HUD to ~153, the riding HUD peaks near 255.
    # Require the full centred four-digit balance and its currency glyph.
    g = np.min(f[140:181, 1740:1874], axis=2)
    peak = np.percentile(g[7:28, 20:119], 93)
    if not (133 <= peak <= 169 or 231 <= peak <= 255):
        return []
    mask = np.uint8(g >= round(0.84 * peak))
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    glyphs = []
    for i, (x, y, w, h, area) in enumerate(stats[1:].tolist(), 1):
        if area < 4:
            continue
        if not (
            7 <= y <= 10 and 16 <= h <= 20 and 7 <= w <= 22 and 45 <= area and 0 < x < x + w < 134
        ):
            return []
        glyphs.append((1740 + x, np.uint8(labels[y : y + h, x : x + w] == i)))
    return sorted(glyphs, key=lambda p: p[0]) if len(glyphs) == 5 else []


class ParkingReader:
    """Build only from trusted, manually labelled native BGR references."""

    def __init__(self, *, zero, hundred, paid_ride, towed, balances, clock):
        if not all(_native(f) for f in (zero, hundred, paid_ride, towed)):
            raise ValueError("Invalid parking reference")
        if not callable(getattr(clock, "parking_clock", None)):
            raise ValueError("Missing parking clock reader")
        self._clock = clock
        self._offer = _references(zero, _OFFER)
        self._amount = {0: _references(zero, _AMOUNT), 100: _references(hundred, _AMOUNT)}
        self._ride = _references(paid_ride, _RIDE)
        self._spent = _references(paid_ride, _SPENT)
        self._tow = _references(towed, _TOW)
        self._bank = {}
        self._known = set()
        samples = []
        for value, frame in balances:
            if type(value) is not int or not 1000 <= value <= 9999 or not _native(frame):
                raise ValueError("Invalid wallet reference")
            digits = _digits(frame)
            if not digits:
                raise ValueError("Unreadable wallet reference")
            _learn(self._bank, digits, str(value) + "P")
            self._known.add(value)
            samples.append((value, digits))
        if not self._known:
            raise ValueError("Missing wallet references")
        if any(_decode(self._bank, digits, balance=True) != value for value, digits in samples):
            raise ValueError("Conflicting wallet references")
        for frame, screen, price in (
            (zero, "offer", 0),
            (hundred, "offer", 100),
            (paid_ride, "ride", None),
            (towed, "tow_notice", None),
        ):
            read = self.read(frame, t=0, healthy=True)
            if read is None or read.screen != screen or read.price != price:
                raise ValueError("Ambiguous parking reference")
            if screen == "ride" and read.receipt != 100:
                raise ValueError("Missing spending message")

    @classmethod
    def from_folder(
        cls,
        folder: Path | str,
        *,
        clock: JobReader | None = None,
        wallet_samples: tuple[tuple[int, np.ndarray], ...] = (),
    ):
        """Add explicitly transcribed four-digit balances as (amount, native frame) pairs."""
        folder = Path(folder)

        def load(name):
            raw = (folder / (name + ".png")).read_bytes()
            return cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR) if raw else None

        zero = load("1191-free-price")
        hundred = load("1240-east-price")
        paid_ride = load("1240-east-bay")
        return cls(
            zero=zero,
            hundred=hundred,
            paid_ride=paid_ride,
            towed=load("1236-ride-end"),
            balances=((3464, zero), (3364, hundred), (3264, paid_ride), *wallet_samples),
            clock=clock if clock is not None else JobReader.calibrate(folder),
        )

    def read(self, frame, *, t: float, healthy: bool) -> ParkingFrame | None:
        if healthy is not True or not _time(t) or not _native(frame):
            return None
        offer = _matches(frame, self._offer)
        riding = _matches(frame, self._ride)
        tow = _matches(frame, self._tow)
        if sum((offer, riding, tow)) != 1:
            return None
        clock = self._clock.parking_clock(frame)
        if not isinstance(clock, ParkingClock):
            return None
        value = _decode(self._bank, _digits(frame), balance=True)
        balance = value if value in self._known else None
        spent = _matches(frame, self._spent)
        if offer:
            prices = [v for v, refs in self._amount.items() if _matches(frame, refs)]
            if len(prices) != 1:
                return None
            result = ParkingFrame(t, "offer", clock, balance, price=prices[0])
        else:
            result = ParkingFrame(
                t,
                "ride" if riding else "tow_notice",
                clock,
                balance,
                receipt=100 if spent else None,
            )
        return result if _valid(result) and not (offer and spent) else None

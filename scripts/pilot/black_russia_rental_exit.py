"""Passive evidence that a specific rental survived its parking countdown.

ParkingReader supplies the frames. A visible ride HUD after the deadline
does not locate a boundary, confirm speed or authorize movement.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from typing import Literal

from .black_russia_parking import ParkingFrame, ParkingStatus, _time, _valid, confirm_parking

# Observed frame time + displayed seconds - acceptance was 29.5 to 32.6 s.
# Keep the entire confirming ride series beyond that window.
_EARLIEST = 28.0
_LATEST = 34.0
_RETAIN_AFTER = 35.0


@dataclass(frozen=True)
class RentalSample:
    """Bind the unmodified reader result to one externally verified acceptance."""

    rental_id: str
    accepted_at: float
    frame: ParkingFrame | None


@dataclass(frozen=True)
class RentalExit:
    state: Literal["unknown", "countdown", "expired", "ended", "retained"]
    reason: str
    seconds: int | None = None
    # Start of a sustained absence after a verified positive countdown.
    # This can be observed before any final outcome is known.
    hidden_since: float | None = None


def rental_exit(
    samples: tuple[RentalSample, ...] | list[RentalSample],
    *,
    rental_id: str,
    accepted_at: float,
    now: float,
    healthy: bool,
    continuous: bool,
) -> RentalExit:
    """Evaluate consecutive captures in one monotonic time domain, in seconds.

    The caller must attest healthy foreground and lease, fresh independent
    captures and continuity of this exact rental since acceptance. A short
    late series needs the same proof. Never concatenate disconnected runs or
    discard an observed expiry, another rental or conflicting evidence.
    """
    if not (
        healthy is True
        and continuous is True
        and type(rental_id) is str
        and rental_id.strip()
        and _time(accepted_at)
        and _time(now)
        and accepted_at < now
        and isinstance(samples, (list, tuple))
        and len(samples) >= 2
    ):
        return RentalExit("unknown", "unverified")

    previous = last_digit = None
    earliest, latest = math.inf, -math.inf
    paired = ParkingStatus("unknown")
    window: deque[ParkingFrame] = deque()
    countdown = expired = notice = False
    hidden_start = late_start = None
    hidden_count = late_count = 0

    for item in samples:
        if not (
            isinstance(item, RentalSample)
            and type(item.rental_id) is str
            and item.rental_id == rental_id
            and _time(item.accepted_at)
            and item.accepted_at == accepted_at
            and _valid(item.frame)
        ):
            return RentalExit("unknown", "unlinked")
        frame = item.frame
        t = frame.t
        if not accepted_at < t <= now or (
            previous is not None and not previous.t < t <= previous.t + 0.95
        ):
            return RentalExit("unknown", "discontinuous")
        age = t - accepted_at
        if frame.screen == "offer" or (frame.receipt is not None and age > 9):
            return RentalExit("unknown", "transaction")
        if frame.screen == "tow_notice":
            # The integer timer may be up to one second behind. A notice
            # several seconds before its predicted end is contradictory.
            if not _EARLIEST <= age <= _RETAIN_AFTER or age + 1 < latest:
                return RentalExit("unknown", "notice_time")
            notice = True
        elif notice:
            return RentalExit("unknown", "conflict")

        seconds = frame.clock.seconds
        if frame.clock.visible and age > _LATEST:
            return RentalExit("unknown", "clock_time")
        if seconds is not None:
            estimate = age + seconds
            earliest, latest = min(earliest, estimate), max(latest, estimate)
            if (
                not _EARLIEST <= estimate <= _LATEST
                or latest - earliest > 2
                or last_digit is not None
                and not 0 <= last_digit.clock.seconds - seconds <= math.ceil(t - last_digit.t)
            ):
                return RentalExit("unknown", "clock_time")
            last_digit = frame
            expired |= seconds == 0

        # A partial clock can neither close a pair nor count as hidden.
        paired = ParkingStatus("unknown")
        if seconds is not None or notice:
            if window and (
                window[-1].screen != frame.screen
                or (window[-1].clock.seconds == 0) != (seconds == 0)
            ):
                window.clear()
            while window and t > window[0].t + 0.95:
                window.popleft()
            window.append(frame)
            paired = confirm_parking(window[0], frame, now=t, healthy=True)
            countdown |= paired.state == "countdown"
        else:
            window.clear()

        if frame.screen == "ride" and not frame.clock.visible:
            if not hidden_count:
                hidden_start = t
            hidden_count += 1
            if age >= _RETAIN_AFTER:
                if not late_count:
                    late_start = t
                late_count += 1
        else:
            hidden_count = late_count = 0
        previous = frame

    if now > previous.t + 0.4:
        return RentalExit("unknown", "stale")
    if paired.state == "towed":
        return RentalExit("ended", "tow_notice")
    if paired.state in ("countdown", "expired"):
        return RentalExit(paired.state, "clock", paired.seconds)
    if expired or notice:
        return RentalExit("unknown", "await_notice")

    hidden_since = None
    if countdown and hidden_count >= 3 and previous.t >= hidden_start + 0.48:
        hidden_since = hidden_start
    if late_count >= 3 and previous.t >= late_start + 0.48:
        return RentalExit("retained", "late_ride", hidden_since=hidden_since)
    if hidden_since is not None:
        return RentalExit("unknown", "hidden_early", hidden_since=hidden_since)
    return RentalExit("unknown", "insufficient")

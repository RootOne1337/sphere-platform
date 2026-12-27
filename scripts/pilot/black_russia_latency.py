"""Offline timing breakdown for recorded road-probe *-clocks.json rows.

There is no shared epoch between the host and Android. The age intervals
below require clocks advancing at the same rate during one leg. No host
stamp acknowledges Android receipt, establishes a timeout or permits input.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import median
from typing import Literal

_HOST = ("b", "pkt", "img", "inf", "pred", "dec", "end")
_FIELDS = frozenset(("seq", "ts", *_HOST))
# Android elapsedRealtime() has millisecond resolution. The wrappers round
# host perf_counter() to 0.01 ms. Across two observations allow 1 + .01 ms.
_PAIR_ERROR = 101  # hundredths of one millisecond
Age = tuple[float, float]


@dataclass(frozen=True, slots=True)
class FrameTiming:
    """All durations in ms. None means a required boundary is unobserved."""

    seq: int
    last_stamp: str
    device_step_ms: int | None
    loop_gap_ms: float | None  # preceding end -> b
    host_cycle_ms: float | None  # b -> end; not the Android age
    packet_call_ms: float | None  # b -> pkt, includes ordinary interframe wait
    image_tail_ms: float | None  # pkt -> img, includes guard, dial and road reads
    before_model_ms: float | None  # img -> inf, includes OCR and localization
    model_ms: float | None  # inf -> pred, entire local_model call
    after_model_ms: float | None  # pred -> dec, through the last host checks
    respond_ms: float | None  # dec -> end, local return only
    image_to_decision_ms: float | None  # also usable when the model was skipped
    decision_step_ms: float | None  # successive host respond entries
    packet_excess_ms: float | None  # offset from interior median, can be negative
    packet_age_ms: Age | None
    image_age_ms: Age | None
    decision_age_ms: Age | None


@dataclass(frozen=True, slots=True)
class LegTiming:
    """A fresh sequence number zero starts a new timing origin."""

    frames: tuple[FrameTiming, ...]
    alignment: Literal["conditional", "insufficient", "inconsistent"]
    reference_count: int

    @property
    def last_completed(self) -> FrameTiming | None:
        return next((row for row in reversed(self.frames) if row.last_stamp == "end"), None)


def _stamp(value):
    if type(value) not in (int, float) or not 0 <= value <= 1e13 or not math.isfinite(value):
        raise ValueError("clock_stamp")
    return round(value * 100)


def _parse(row):
    if not isinstance(row, dict) or not row.keys() <= _FIELDS:
        raise ValueError("clock_fields")
    seq = row.get("seq")
    if type(seq) is not int or not 0 <= seq < 1450:
        raise ValueError("clock_sequence")
    # The packet wrapper records ts and pkt together. Missing pairs or holes
    # are not measurable stages. The detector can be skipped or raise.
    if (
        "b" not in row
        or ("ts" in row) != ("pkt" in row)
        or ("img" in row and "pkt" not in row)
        or ("inf" in row and "img" not in row)
        or ("pred" in row and "inf" not in row)
        or ("dec" in row and "img" not in row)
        or ("end" in row and "dec" not in row)
    ):
        raise ValueError("clock_fields")
    stamps = {k: _stamp(row[k]) for k in _HOST if k in row}
    if list(stamps.values()) != sorted(stamps.values()):
        raise ValueError("host_order")
    if "ts" in row:
        if type(row["ts"]) is not int:
            raise ValueError("device_stamp")
        stamps["ts"] = _stamp(row["ts"])
    return stamps


def _leg(rows):
    # Work in relative integer ticks. For adjacent exchanges in the same leg
    # the previous respond entry precedes Android's next capture start, which
    # precedes packet return. 'end' is too late to use as a causal lower bound.
    linked = [r for r in rows if "ts" in r]
    if linked:
        base = linked[0]["pkt"] - linked[0]["ts"]
        for row in linked:
            row["origin"] = row["ts"] + base
    offsets = [r["pkt"] - r["origin"] for r in linked]
    previous = [a["dec"] - b["origin"] for a, b in zip(linked, linked[1:])]
    low = max(previous) if previous else None
    high = min(offsets) if offsets else None
    if low is None or high is None:
        alignment = "insufficient"
    elif low > high + _PAIR_ERROR:
        alignment = "inconsistent"
    else:
        alignment = "conditional"
    # Exclude first-packet MSG_PEEK and the final observed packet, even when
    # a following b-only row exists. A very short leg has no robust baseline.
    reference = offsets[1:-1]
    normal = median(reference) if len(reference) >= 5 and alignment == "conditional" else None

    def age(row, stage):
        if alignment != "conditional" or stage not in row:
            return None
        delta = row[stage] - row["origin"]
        return max(0, delta - high - _PAIR_ERROR) / 100, (delta - low + _PAIR_ERROR) / 100

    def diff(a, start, b, stop):
        if start not in a or stop not in b:
            return None
        return (b[stop] - a[start]) / 100

    frames = []
    prior = {}
    for i, row in enumerate(rows):
        step = diff(prior, "ts", row, "ts")
        excess = None
        if normal is not None and "pkt" in row:
            excess = (offsets[i] - normal) / 100
        frames.append(
            FrameTiming(
                seq=i,
                last_stamp=next(k for k in reversed(_HOST) if k in row),
                device_step_ms=int(step) if step is not None else None,
                loop_gap_ms=diff(prior, "end", row, "b"),
                host_cycle_ms=diff(row, "b", row, "end"),
                packet_call_ms=diff(row, "b", row, "pkt"),
                image_tail_ms=diff(row, "pkt", row, "img"),
                before_model_ms=diff(row, "img", row, "inf"),
                model_ms=diff(row, "inf", row, "pred"),
                after_model_ms=diff(row, "pred", row, "dec"),
                respond_ms=diff(row, "dec", row, "end"),
                image_to_decision_ms=diff(row, "img", row, "dec"),
                decision_step_ms=diff(prior, "dec", row, "dec"),
                packet_excess_ms=excess,
                packet_age_ms=age(row, "pkt"),
                image_age_ms=age(row, "img"),
                decision_age_ms=age(row, "dec"),
            )
        )
        prior = row
    return LegTiming(tuple(frames), alignment, len(reference))


def analyze_clocks(rows) -> tuple[LegTiming, ...]:
    """Parse one decoded clock archive without a trace, device, model or I/O.

    Preserve incomplete final stages. Reject ambiguous sequences and host
    reversals. Inconsistent cross-clock timing only disables derived clock
    comparisons. The ordinary host intervals remain available for review.
    """
    if not isinstance(rows, (list, tuple)):
        raise ValueError("clock_rows")
    legs = []
    current = []
    for row in rows:
        parsed = _parse(row)
        seq = row["seq"]
        if seq == 0 and current:
            legs.append(_leg(current))
            current = []
        if seq != len(current):
            raise ValueError("clock_sequence")
        if current:
            prev = current[-1]
            if "end" not in prev:
                raise ValueError("incomplete_exchange")
            if parsed["b"] < prev["end"]:
                raise ValueError("host_order")
            if "ts" in parsed and parsed["ts"] <= prev["ts"]:
                raise ValueError("device_order")
        current.append(parsed)
    if current:
        legs.append(_leg(current))
    return tuple(legs)

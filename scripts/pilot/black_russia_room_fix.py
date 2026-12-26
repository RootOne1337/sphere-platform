"""Read one stationary interior checkpoint from user-provided gameplay frames.

No network, input or polling. An indoor position must stay inside a caller's
measured volume and match a private, independently checked room suffix. The
outdoor Reader and its limits are never modified.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .black_russia_coordinates import (
    PATTERN,
    Cords,
    Reader,
    glyph,
    groups,
    identify,
    matches,
)
from .black_russia_radar import Uncertain


def _number(x):
    return type(x) in (float, int) and abs(x) < 10_000 and math.isfinite(x)


@dataclass(frozen=True)
class Volume:
    """Small XYZ envelope in avatar coordinates, one mapped interior at a time."""

    low: tuple[float, float, float]
    high: tuple[float, float, float]

    def __post_init__(self):
        if not all(
            type(v) is tuple and len(v) == 3 and all(_number(x) for x in v)
            for v in (self.low, self.high)
        ) or not all(
            0 < b - a <= limit
            for a, b, limit in zip(self.low, self.high, (1024, 1024, 128), strict=True)
        ):
            raise ValueError("room_envelope")

    def contains(self, point: Cords) -> bool:
        return all(
            a <= n <= b
            for n, a, b in zip((point.x, point.y, point.z), self.low, self.high, strict=True)
        )


def _position(tokens, volume):
    if not tokens or any(
        not _number(s) or not _number(m) or not 0.872 <= s <= 1.001 or m < 0.004
        for _, s, m in tokens
    ):
        raise Uncertain("unclear_glyph")
    line = "".join(c for c, _, _ in tokens)
    if not PATTERN.fullmatch(line):
        raise Uncertain("invalid_coordinate_line")
    result = Cords(*(float(n) for n in line.split(",")))
    if not 0 <= result.heading <= 360 or not volume.contains(result):
        raise Uncertain("outside_room")
    return result


def _digit(suffix, run, alphabet):
    a, b = run
    if not 3 <= b - a <= 14:
        raise Uncertain("room_digit_width")
    sample = glyph(suffix[:, a:b])
    ranked = sorted(
        (max(float(sample @ ref) for ref, _ in glyphs), c)
        for c, glyphs in alphabet.items()
        if c.isdigit()
    )
    if len(ranked) != 10 or not ranked[-1][0] >= 0.905 or not ranked[-1][0] - ranked[-2][0] > 0.047:
        raise Uncertain("room_digit")
    return ranked[-1][1]


def _signature(row, bar, alphabet):
    """Match the observed int=1 layout. Never infer the world from XYZ alone."""
    if type(bar) is not int or not 980 < bar < 1510:
        raise Uncertain("room_delimiter")
    suffix = row[:, bar : bar + 205]
    if suffix.shape != (19, 205):
        raise Uncertain("room_suffix")
    body = suffix > 206
    a = groups(body[:, 46:58].any(axis=0))
    if (
        len(a) != 1
        or not 3 <= a[0][0] <= 7
        or a[0][1] >= 12
        or _digit(suffix, (46 + a[0][0], 46 + a[0][1]), alphabet) != "1"
    ):
        raise Uncertain("room_interior")
    # Extra ink right next to a digit could be a truncated/covered world number.
    runs = groups(body[:, 106:].any(axis=0))
    if not runs or not 3 <= runs[0][0] <= 9:
        raise Uncertain("room_world")
    value = ""
    last = -1
    for start, end in runs:
        if last >= 0 and start - last > 7:
            if start - last < 19:
                raise Uncertain("room_world_gap")
            break
        value += _digit(suffix, (106 + start, 106 + end), alphabet)
        last = end
    if not 1 <= len(value) <= 5 or value.startswith("0") or last > 79:
        raise Uncertain("room_world_width")
    return value


def _normalise(row):
    # On a bright ceiling, the background can join commas with adjacent digits.
    # Require consensus *after* contrast adjustment. Never repair punctuation.
    return np.clip((row.astype(np.float32) - 181) * (100 / 74) + 155, 0, 255).astype(np.uint8)


def _votes(row, alphabet, volume):
    for image in (row, _normalise(row)):
        for t in (203, 206, 214):
            tokens, bar = identify(image, alphabet, threshold=t)
            try:
                point = _position(tokens, volume)
            except Uncertain:
                continue
            yield point, bar


class RoomReader:
    """Session-local profile. The room reference must be trusted by the caller."""

    def __init__(self, base: Reader, volume: Volume, reference):
        if not isinstance(base, Reader) or not isinstance(volume, Volume):
            raise ValueError("room_reference")
        self.base = base
        self.volume = volume
        row = self._latest_row(reference)
        _, bar = identify(row, self.base.lookup, threshold=206)
        self._world = _signature(row, bar, self.base.lookup)
        self._prefix = (row[:, bar : bar + 106] > 207).copy()
        if self._prefix.sum() < 190:
            raise Uncertain("room_reference")
        self._prefix.flags.writeable = False
        self.decode(row)

    def _latest_row(self, frame):
        rows = list(self.base.rows(frame))
        if not rows:
            raise Uncertain("no_response")
        return rows[-1]

    def decode(self, row):
        result = []
        tested = {}
        for sample, bar in _votes(row, self.base.lookup, self.volume):
            if bar not in tested:
                try:
                    signature = _signature(row, bar, self.base.lookup)
                except Uncertain:
                    continue
                if signature != self._world:
                    raise Uncertain("different_room")
                tested[bar] = matches(row[:, bar - 2 : bar + 108] > 207, self._prefix) >= 0.71
            if tested[bar]:
                result.append(sample)
        if len(result) < 2 or len(set(result)) != 1:
            raise Uncertain("unverified_room_response")
        return result[0]

    def latest(self, frame):
        """One provisional reading. Do not drive on a single frame."""
        return self.decode(self._latest_row(frame))

    def pair(self, before, first, second, *, gap, stationary=False):
        """Require one checked pre-request frame and two new, consistent reads."""
        if (
            stationary is not True
            or not _number(gap)
            or not 0.08 <= gap <= 3
            or first is second
            or before is first
            or before is second
        ):
            raise Uncertain("room_timing")
        a, b = self.latest(first), self.latest(second)
        if a != b:
            raise Uncertain("room_changed")
        for row in self.base.rows(before):
            found = {p for p, _ in _votes(row, self.base.lookup, self.volume)}
            if not found or a in found:
                raise Uncertain("room_stale")
        return b

"""Private, command-specific OCR for an optional, stationary game checkpoint.

Only a matched HUD header, four numbers and the outdoor world footer are read.
No generic chat reader, message sender or background updates are provided.
"""

from __future__ import annotations

import math
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .black_russia_radar import Uncertain

# Local fixture label, not a location prior. No screenshots shipped.
REFERENCE = "2780.559570,-2441.651611,21.832553,237.902038"
NUMBER = r"-?(?:0|[1-9][0-9]{0,3})\.[0-9]{6}"
PATTERN = re.compile(",".join([NUMBER] * 4))


@dataclass(frozen=True)
class Cords:
    x: float
    y: float
    z: float
    heading: float

    @property
    def xy(self):
        return (self.x, self.y)


def parse(value):
    if not PATTERN.fullmatch(value):
        raise Uncertain("invalid_coordinate_line")
    c = Cords(*(float(v) for v in value.split(",")))
    if not (abs(c.x) < 3500 and abs(c.y) < 3500 and -300 < c.z < 2000 and 0 <= c.heading <= 360):
        raise Uncertain("coordinate_range")
    return c


def white(frame):
    if frame is None or frame.shape != (1080, 1920, 3) or frame.dtype != np.uint8:
        raise Uncertain("coordinate_resolution")
    crop = frame[:270]
    return np.where(np.ptp(crop, axis=2) < 53, crop.min(axis=2), 0).astype(np.uint8)


def groups(a):
    xs = np.flatnonzero(a)
    if not len(xs):
        return []
    return [(int(t[0]), int(t[-1]) + 1) for t in np.split(xs, np.flatnonzero(np.diff(xs) > 1) + 1)]


def glyph(col):
    g = np.clip((col.astype("f") - 155) / 100, 0, 1)
    x = cv2.resize(g, (14, 19), interpolation=cv2.INTER_LINEAR).ravel()
    return x / (np.linalg.norm(x) + 1e-6)


def abc(strip, reference):
    lookup = {}
    w = strip[:, 725:]
    for (a, b), c in zip(groups((w > 206).any(axis=0)), reference, strict=False):
        lookup.setdefault(c, []).append((glyph(w[:, a:b]), b - a))
    return lookup


def punctuation(patch):
    if patch.shape[0] != 19 or not 1 <= patch.shape[1] <= 4:
        return None
    ink = np.any(patch > 205, axis=1)
    if ink[:11].any() or not ink[12:15].all():
        return None
    if ink[15:17].all():
        return ","
    return None if ink[15:].any() else "."


def identify(strip, lookup, *, threshold=209):
    w = strip[:, 725:]
    d = {}

    def pair(a, b):
        if (a, b) not in d:
            g = glyph(w[:, a:b])
            scored = sorted(
                [
                    (
                        max(
                            [
                                float(g @ ref) - 0.023 * max(0, abs(b - a - width) - 1)
                                for ref, width in refset
                            ]
                        ),
                        k,
                    )
                    for k, refset in lookup.items()
                ],
                reverse=True,
            )
            # The tiny comma's tail can occupy just one column. Check its
            # original baseline before normalisation erases that distinction.
            if b - a <= 4 and {scored[0][1], scored[1][1]} == {".", ","}:
                mark = punctuation(w[:, a:b])
                if mark is not None:
                    best = next(val for val, c in scored if c == mark)
                    if best >= 0.872 and scored[0][0] - best <= 0.035:
                        scored = [(best, mark)] + [p for p in scored if p[1] not in ".,"]
            d[a, b] = scored[0][1], scored[0][0], scored[0][0] - scored[1][0]
        return d[a, b]

    def decode(a, b):
        s = pair(a, b)
        if b - a <= 14:
            return [s]
        splits = []
        for k in range(a + 3, b - 2):
            if k - a > 14 or b - k > 14:
                continue
            first = pair(a, k)
            second = pair(k, b)
            splits.append((min(first[1], second[1]) + 0.4 * (first[1] + second[1]), first, second))
        if splits:
            return list(max(splits)[1:])
        return [("?", 0.0, 0.0)]

    chars = []
    for a, b in groups((w > threshold).any(axis=0)):
        if b - a <= 5 and a > 256 and np.max((w[:, a:b] > 203).sum(axis=0)) >= 18:
            return chars, a + 725
        chars.extend(decode(a, b))
        if len(chars) > 52:
            break
    return [], 0


def choose(tokens):
    if not tokens or any(sc < 0.872 or margin < 0.004 for c, sc, margin in tokens):
        raise Uncertain("unclear_glyph")
    return parse("".join(c for c, sc, margin in tokens))


def matches(x, y):
    return float(cv2.matchTemplate(np.float32(x), np.float32(y), cv2.TM_CCORR_NORMED).max())


def _empty_tail(tail):
    """Distinguish isolated background flecks from another footer character."""
    if tail.shape != (19, 48) or tail.dtype != np.uint8:
        return False
    ink = tail > 204
    count = np.count_nonzero(ink)
    if count == 0:
        return True
    # Keep a full glyph of clean separation after the world number. Neither
    # contiguous strokes nor bright text qualify as a sparse background.
    if count > 4 or ink[:, :14].any() or np.max(tail) > 229:
        return False
    _, _, stats, _ = cv2.connectedComponentsWithStats(ink.astype(np.uint8), connectivity=8)
    return bool(stats[1:, cv2.CC_STAT_AREA].max() <= 2)


class Reader:
    def __init__(self, frame):
        row = white(frame)[238:257]
        self.header = np.float32(row[:, 362:724] > 205)
        self.footer = np.float32(row[:, 1243:1374] > 207)
        self.lookup = abc(row, REFERENCE)
        if (
            self.header.sum() < 900
            or self.footer.sum() < 280
            or set(self.lookup) != set("0123456789-.,")
        ):
            raise Uncertain("coordinate_reference")
        if self.decode(row) != parse(REFERENCE):
            raise Uncertain("coordinate_reference")

    def outdoors(self, row, bar):
        # Check both zero glyphs. A matching prefix alone would also accept
        # interiors, a different world and clipped lines underneath the HUD.
        suffix = row[:, bar : bar + 183]
        if not _empty_tail(suffix[:, 135:]):
            return False
        if matches(row[:, bar - 3 : bar + 135] > 207, self.footer) < 0.79:
            return False
        runs = groups((suffix > 206).any(axis=0))
        for pos in (52, 118):
            found = [(a, b) for a, b in runs if abs(a - pos) <= 2 and 10 <= b - a <= 13]
            if len(found) != 1:
                return False
            a, b = found[0]
            sample = glyph(suffix[:, a:b])
            scores = {
                c: max(float(sample @ v) for v, _ in vlist)
                for c, vlist in self.lookup.items()
                if c.isdigit()
            }
            if scores["0"] < 0.91 or max(scores, key=scores.get) != "0":
                return False
        return True

    def _bright_retry(self, row, readings):
        """One uncertain digit can have a bright neighbour in its border."""
        if len(readings) != 3:
            raise Uncertain("unverified_response")
        tokens, bar = readings[0]
        text = "".join(t[0] for t in tokens)
        expected = parse(text)
        weak = set()
        for marks, pos in readings:
            if pos != bar or "".join(t[0] for t in marks) != text:
                raise Uncertain("unverified_response")
            for j, (char, score, margin) in enumerate(marks):
                if not (score >= 0.82 and margin >= 0.004):
                    raise Uncertain("unverified_response")
                if score < 0.872:
                    if not char.isdigit() or margin < 0.035:
                        raise Uncertain("unverified_response")
                    weak.add(j)
        if len(weak) != 1:
            raise Uncertain("unverified_response")
        for threshold in (220, 225):
            fresh, pos = identify(row, self.lookup, threshold=threshold)
            if pos != bar or choose(fresh) != expected or "".join(t[0] for t in fresh) != text:
                raise Uncertain("unverified_response")
        return expected

    def decode(self, row):
        votes = []
        readings = []
        for t in (206, 209, 214):
            tokens, bar = identify(row, self.lookup, threshold=t)
            if not tokens or not self.outdoors(row, bar):
                continue
            readings.append((tokens, bar))
            try:
                votes.append(choose(tokens))
            except Uncertain:
                continue
        if len(set(votes)) > 1:
            raise Uncertain("unverified_response")
        if len(votes) < 2:
            try:
                return self._bright_retry(row, readings)
            except Uncertain as exc:
                raise Uncertain("unverified_response") from exc
        return votes[0]

    def rows(self, frame):
        img = white(frame)
        val = cv2.matchTemplate(
            np.float32(img[:, 362:724] > 205), self.header, cv2.TM_CCORR_NORMED
        ).ravel()
        for lo, hi in groups(val > 0.76):
            y = int(lo + np.argmax(val[lo:hi]))
            if y >= 27:
                yield img[y : y + 19]

    def latest(self, frame):
        lines = list(self.rows(frame))
        if not lines:
            raise Uncertain("no_response")
        # Never fall back to an older clear result if a newer one is damaged.
        return self.decode(lines[-1])

    def history(self, frame):
        # Resolve enough of the numbers to exclude an old response even if
        # the footer of that previous line is now obscured by the interface.
        history = set()
        for row in self.rows(frame):
            for threshold in (206, 209, 214):
                tokens, bar = identify(row, self.lookup, threshold=threshold)
                if tokens:
                    try:
                        c = parse("".join(t[0] for t in tokens))
                        history.add(c)
                    except Uncertain:
                        pass
        return history


def fresh_pair(before, first, second):
    if first != second or first in before:
        raise Uncertain("stale_or_changed_response")
    return first


def _reserve(folder: Path, *, clock=time.time, prior=None):
    """Make a conservative, process-safe reservation. No device ID or location stored."""
    path = folder / "checkpoint-budget.sqlite"
    now = float(clock())
    if not (math.isfinite(now) and now > 0):
        raise Uncertain("invalid_clock")
    db = sqlite3.connect(path, timeout=1)
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS budget (id INTEGER PRIMARY KEY, ts REAL NOT NULL)")
        prev = db.execute("SELECT ts FROM budget WHERE id=1").fetchone()
        if prior is None:
            if prev is not None and now - prev[0] < 60:
                raise Uncertain("checkpoint_cooldown")
        elif prev is None or prev[0] != prior or not 0 <= now - prior < 50:
            raise Uncertain("expired_checkpoint")
        db.execute("INSERT OR REPLACE INTO budget(id,ts) VALUES(1,?)", (now,))
        db.commit()
        return now
    finally:
        db.close()


def cooldown(folder: Path, *, clock=time.time):
    return _reserve(folder, clock=clock)


def stable(frame1, frame2):
    """Require a stationary mini-map, before any text command is considered."""
    from .black_russia_localizer import signal0
    from .black_russia_radar import mini_angle, tile

    a, b = tile(frame1), tile(frame2)
    mini_angle(a)
    mini_angle(b)
    x, m = signal0(a)
    y, n = signal0(b)
    keep = cv2.erode(m * n, np.ones((3, 3), np.uint8))
    if keep.sum() < 8400:
        raise Uncertain("unverified_stop")

    def highpass(c):
        return (c - cv2.GaussianBlur(c, (0, 0), 3.2)) * keep

    p, q = highpass(x), highpass(y)
    similarity = (p.ravel() @ q.ravel()) / max(1.0, np.linalg.norm(p) * np.linalg.norm(q))
    if not similarity > 0.925:
        raise Uncertain("not_stationary")


def request_once(session, folder, *, pause=time.sleep):
    """Send exactly one verified literal after an explicit request at a stop."""
    from .black_russia_flow import Halt, do_step, exact_line, key_position
    from .black_russia_sensor import parse_raw
    from .black_russia_ui_state import frame

    device = session.game

    def keys():
        device.guard()
        view = parse_raw(device.read("exec-out", "screencap"))
        gray = cv2.cvtColor(view, cv2.COLOR_BGR2GRAY)
        if device.screens.classify(gray) != "keyboard":
            raise Halt("not_game_keyboard")
        return gray

    reader = Reader(cv2.imread(str(device.folder / "292-first-coordinates.png")))
    expected = frame(device.folder / "291-mycords.png")
    one = session.hud()
    pause(0.4)
    other = session.hud()
    stable(one, other)
    seen = reader.history(one) | reader.history(other)
    reservation = cooldown(folder)
    session.latest = None
    do_step(device, "chat")
    if not exact_line(keys(), None):
        raise Halt("nonempty_chat")
    for character in "/mycords":
        keys()
        device.press(key_position(character))
        pause(0.08)
    for _ in range(2):
        pause(0.22)
        if not exact_line(keys(), expected):
            raise Halt("command_not_verified")
    # Reserve again for the actual send, after all guarded keyboard steps.
    _reserve(folder, prior=reservation)
    device.press((1827, 1027))
    pause(0.65)
    last = None
    for _ in range(4):
        image = session.hud()
        session.latest = None
        try:
            c = reader.latest(image)
        except Uncertain:
            c = None
        if c and c == last and c not in seen:
            stable(other, image)
            return fresh_pair(seen, last, c)
        last = c
        pause(0.25)
    raise Uncertain("stale_or_changed_response")


def locate(session, folder, *, allow_fallback=False):
    """Prefer a visual pair. An optional single fallback yields XYZ, never a camera yaw."""
    from .black_russia_stride import first_lock

    try:
        a = first_lock(session)
    except Uncertain as e:
        if not allow_fallback or str(e) not in {
            "ambiguous_site",
            "no_independent_runner_up",
            "texture_contradiction",
            "low_structural_support",
            "crowded_coarse_matches",
            "unobservable_axis",
            "weak_acquisition",
            "global_local_disagreement",
            "weak_registration",
            "unstable_fit",
            "little_detail",
            "singular",
        }:
            raise
        return request_once(session, folder)
    return a

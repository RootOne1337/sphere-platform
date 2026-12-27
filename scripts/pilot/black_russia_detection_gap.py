"""Drop at most two throttle pulses on a short, central detection gap.

There is no stationary or clear-road inference. Complete sequences of native
non-self detections are used, never a guess about a frame outside the window.
"""

from __future__ import annotations


def _central(boxes):
    # The caller supplies complete native non-self road detections.
    return [b for b in boxes if b[0] in (0, 3) and b[5] >= 420 and b[2] <= 1060 and b[4] >= 860]


def _pair(p, b):
    # A growing detection directly above the existing vertical risk band.
    # Require lateral overlap, excluding sweeps parallel to the image plane.
    label, score, x, top, right, bottom = b
    return (
        p[0] == label == 0
        and min(p[1], score) >= 0.36
        and max(p[1], score) >= 0.50
        and 470 <= bottom < 494
        and bottom - p[5] >= 4
        and (bottom - top) - (p[5] - p[3]) >= 4
        and abs(x + right - p[2] - p[4]) <= 36
        and x < p[4]
        and right > p[2]
    )


def withhold_after_loss(rows, ms, objects):
    """Review only an otherwise positive pedal on a normal watch frame.

    rows is prior scooter telemetry. objects is the current full non-self
    detection sequence as (class, score, left, top, right, bottom), before
    trace truncation. No frame fetching and no renewal from missing frames.
    """
    if len(rows) < 2 or len(objects) >= 24 or _central(objects):
        return False
    if any("objects" not in row for row in rows[-2:]):
        return False
    previous_missing = not _central(rows[-1]["objects"])
    tail = rows[-3:] if previous_missing else rows[-2:]
    if len(tail) != 2 + previous_missing:
        return False
    a, b = tail[:2]
    if ms - b["ms"] > 285:
        return False
    end = ms
    for r in reversed(tail):
        if not (
            80 <= end - r["ms"] <= 175
            and r.get("road") == "watch"
            and r.get("source") == "fit"
            and not r.get("broad")
            and not r.get("departure")
            and not r.get("landmark")
            and "objects" in r
            and len(r["objects"]) < 24
        ):
            return False
        end = r["ms"]
    past, last = _central(a["objects"]), _central(b["objects"])
    return len(past) == len(last) == 1 and _pair(past[0], last[0])

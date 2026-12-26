"""Count segments with actual commands without treating stops as finished journeys.

One labelled segment is a single explicit foreground test, possibly a repeat or
part of a longer itinerary. Never aggregate this sample as a door-to-door rate.
All numbers come from local route reports. No aliases, pictures or coordinates
are exported. An absent meter, missing endpoint or unknown result is not success.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass

import numpy as np

from .black_russia_transport import PROBE, STOP


@dataclass(frozen=True)
class Segment:
    mode: str
    reason: str
    reached: bool
    route_m: float
    progress_m: float
    endpoint_m: float
    elapsed_s: float
    samples: int
    controls: int
    cross_track_p95_m: float
    top_kmh: int | None
    gps_samples: int


def _distance(start, end):
    if len(start) != 2 or len(end) != 2:
        raise ValueError("invalid_coordinates")
    v = math.dist(start, end)
    if not math.isfinite(v):
        raise ValueError("invalid_coordinates")
    return v


def assess(report):
    """Return None only for probes, old/non-route formats or traces without commands."""
    if not isinstance(report, dict) or not report.get("route") or not report.get("trace"):
        return None
    rows = report["trace"]
    if "s" not in rows[0]:
        return None
    controls = sum(row.get("cmd") not in (None, PROBE, STOP) for row in rows)
    if not controls:
        return None
    vehicle = "power" in rows[0]
    route = report["route"]
    length = math.fsum(_distance(a, b) for a, b in zip(route, route[1:]))
    if (
        length <= 0
        or any(("power" in q) != vehicle for q in rows)
        or any(a["ms"] >= b["ms"] for a, b in zip(rows, rows[1:]))
    ):
        raise ValueError("invalid_trace")
    if any(
        not (
            0 <= q["off"] < float("inf")
            and -0.002 <= q["s"] <= length + 0.002
            and math.isfinite(q["ms"])
        )
        for q in rows
    ):
        raise ValueError("invalid_measurement")
    v = [q["v"] for q in rows if q.get("v") is not None]
    terminal = rows[-1]
    reason = report.get("status", "incomplete")
    remaining = length - terminal["s"]
    final = (terminal["x"], terminal["y"])
    released = report.get("test", {}).get("trial_state")
    if vehicle:
        # Legacy traces had no separate release code or meter source.
        # Keep terminal observations distinguishable from a verified park.
        error = _distance(final, route[-1])
        reached = (
            reason in {"stopped", "parked"}
            and terminal.get("cmd") == STOP
            and terminal.get("source", "fit") == "fit"
            and terminal.get("meter", "ocr") == "ocr"
            and terminal.get("v") == 0
            and remaining <= 2.401
            and error <= 3
            and released in (None, "released")
        )
    else:
        error = _distance(report.get("final", final), route[-1])
        reached = released == "released" and (
            (reason == "arrived" and "final" in report and error <= 1.351 and remaining <= 1.561)
            or (
                reason in {"at_rental", "at_dealership"}
                and remaining <= 3.501
                and error <= 3.6
                and report.get("arrival_panel")
                == {"at_rental": "scooter_counter", "at_dealership": "dealership"}[reason]
            )
        )
    return Segment(
        "ride" if vehicle else "walk",
        reason,
        reached,
        round(length, 3),
        terminal["s"],
        round(error, 3),
        round((terminal["ms"] - rows[0]["ms"]) / 1000, 3),
        len(rows),
        controls,
        round(float(np.quantile([q["off"] for q in rows], 0.95)), 3),
        max(v, default=None),
        sum(q.get("gps") is not None for q in rows),
    )


def summarize(segments):
    segments = list(segments)
    out = {}
    for mode in ("walk", "ride"):
        sample = [s for s in segments if s.mode == mode]
        out[mode] = dict(
            segments=len(sample),
            reached=sum(s.reached for s in sample),
            unfinished=dict(Counter(s.reason for s in sample if not s.reached)),
        )
    return out

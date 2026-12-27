"""Verify the end of a QA ride before any optional metrics or disk I/O."""

from __future__ import annotations

import time

from .black_russia_departure import departure
from .black_russia_gauge import read_frame
from .black_russia_pedals import active, pedals, verify_release
from .black_russia_radar import Uncertain


def measure_stop(game, report, *, clock=time.monotonic, pause=time.sleep):
    """Observe release from this ride. Previous stationarity reports are invalid."""
    report.pop("rest_barrier_ms", None)
    checks = report["stationary_check"] = []
    if report.get("release_check") == "game_stopped":
        return False
    start = clock()
    for i in range(7):
        if i:
            pause(0.45)
        frame = game.snapshot()
        present = bool(pedals(frame))
        pressed = bool(active(frame))
        speed = read_frame(frame)
        t = round(clock() - start, 3)
        if t <= 0 or checks and t <= checks[-1][0]:
            raise Uncertain("invalid_release_time")
        checks.append([t, speed, pressed, present])
        if not present:
            break
        if pressed and i and checks[-2][2]:
            state = verify_release(game)
            report["release_check"] = state
            break
        if len(checks) >= 3 and all(
            type(c[1]) is int and c[1] == 0 and not c[2] and c[3] for c in checks[-3:]
        ):
            test = report.get("test")
            if (
                type(test) is dict
                and test.get("trial_state") == "released"
                and test.get("gas_state") == "off"
                and report.get("release_check", "off") == "off"
            ):
                report["rest_barrier_ms"] = int(clock() * 1000)
                return True
            break
    return False


def finish_ride(game, report, *, save, origin="road", before_ms=None):
    """Persist raw observations even on failed verification. Never infer a new rental.

    A route continuation measures elapsed time from resumption only. Callers must
    independently verify that both the current pose and the new road are clear.
    """
    try:
        stationary = measure_stop(game, report)
        if origin not in ("rental", "continuation", "road"):
            raise ValueError("invalid_ride_origin")
        if "exit_stats" in report or "continuation_stats" in report:
            raise ValueError("prior_departure")
        if origin != "road" and before_ms is not None and report.get("trace"):
            key = "exit_stats" if origin == "rental" else "continuation_stats"
            report[key] = departure(report["trace"], before_ms=before_ms)
        return stationary
    finally:
        save(report)

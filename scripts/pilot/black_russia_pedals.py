"""Independent check of the game accelerator after a failed or uncertain release.

Only the selected game on the same verified emulator boot may be stopped.
No input injection, gas taps, retries, relaunches or background tasks.
"""

from __future__ import annotations

import re
import subprocess
import time

import cv2
import numpy as np

from .black_russia_flow import BUILDS, Halt
from .black_russia_session import BOOT, BindingError, BoundDevice
from .black_russia_xpath import PACKAGE

# Same annulus as ThrottleGuard.java. Read only native RGB pixels, never video.
Y, X = np.mgrid[-86:87, -86:87]
RING = ((X**2 + Y**2) >= 81**2) & ((X**2 + Y**2) <= 85**2)
QUADRANT = ((X >= 0) + 2 * (Y >= 0))[RING]


def active(frame):
    if frame.shape != (1080, 1920, 3) or frame.dtype != np.uint8:
        raise ValueError("unverified_gas_size")
    b, g, r = frame[865:1038, 1705:1878][RING].astype(np.int16).T
    lit = (g > 95) & (g - b > 12) & (g - r > 15)
    return bool(lit.sum() >= 520 and np.bincount(QUADRANT[lit], minlength=4).min() >= 75)


def pedals(frame):
    # Both white pedal glyphs must be present. No decision on a menu.
    def count(x, y, w, h):
        return np.all(frame[y : y + h, x : x + w] > 226, axis=2).sum()

    return 2250 <= count(1764, 900, 54, 104) <= 4720 and 2880 <= count(1522, 907, 124, 94) <= 6300


def out_of_fuel(frame):
    """Require the stopped-engine indicator and the empty numerator together.

    The game can round a low running tank to zero. A red engine alone may
    represent damage instead. This is a startup veto, never a gas permit.
    """
    if frame.shape != (1080, 1920, 3) or frame.dtype != np.uint8 or not pedals(frame):
        return False
    b, g, r = cv2.split(frame[999:1038, 956:1013].astype(np.int16))
    red = (r > 120) & (r - g > 45) & (r - b > 48)
    green = (g > 90) & (g - r > 26) & (g - b > 22)
    if not 280 <= red.sum() <= 535 or green.sum() >= 45:
        return False
    ink = np.min(frame[943:959, 813:842], axis=2)
    for threshold in (204, 218):
        mask = (ink >= threshold).astype(np.uint8)
        stats = cv2.connectedComponentsWithStats(mask, connectivity=8)[2][1:]
        glyphs = [row for row in stats if row[4] >= 6]
        if len(glyphs) != 1:
            return False
        x, y, w, h, area = glyphs[0]
        if not (
            17 <= x <= 19 and 2 <= y <= 4 and 8 <= w <= 11 and 9 <= h <= 12 and 39 <= area <= 69
        ):
            return False
        # Both uprights flank a hollow centre in the middle rows.
        band = mask[6:10, x : x + w]
        if band[:, :3].sum() < 6 or band[:, -3:].sum() < 6 or band[:, 3:6].sum() > 3:
            return False
    return True


def _stop_target(game):
    """Check only the local stop target when the normal network guard already failed."""
    try:
        game.guard()
    except Halt as exc:
        if str(exc) != "unverified_vpn":
            raise
        # The route verifier can reject the tunnel before checking focus.
        # This second check authorizes only force-stop, never a capture or input.
        game.binding.verify(game.shell(BOOT))
        package = game.shell(f"pm list packages -U --show-versioncode {PACKAGE}")
        if (
            game.build not in BUILDS
            or package.strip() != f"package:{PACKAGE} versionCode:{game.build} uid:{game.uid}"
        ):
            raise Halt("build_or_uid_changed") from exc
        focused = game.shell("dumpsys -t 4 window | grep 'mCurrentFocus=Window'")
        if len(focused.splitlines()) != 1 or f" u0 {PACKAGE}/" not in focused:
            raise Halt("focus_changed") from exc


def verify_release(game, *, trip=False, pause=time.sleep):
    """Two fresh samples. A latched device trip is already based on repeated readings."""
    if not isinstance(getattr(game, "binding", None), BoundDevice):
        return "unbound"
    try:
        # Never route a stop by a stale serial or to a different foreground app.
        if not trip:
            game.guard()
            was = None
            for _ in range(3):
                frame = game.snapshot()
                on = active(frame)
                if not pedals(frame):
                    return "unverified"
                if was == on:
                    if not on:
                        return "off"
                    break
                was = on
                pause(0.094)
            else:
                return "unverified"
        _stop_target(game)
        game.binding.verify(game.shell(BOOT))
        game.shell(f"am force-stop {PACKAGE}")
        for _ in range(5):
            pause(0.12)
            game.binding.verify(game.shell(BOOT))
            processes = game.shell(f"pidof {PACKAGE} || true")
            if not processes.strip():
                return "game_stopped"
            if not re.fullmatch(r"[0-9 ]+", processes.strip()):
                return "unverified"
        return "stop_unconfirmed"
    except (OSError, ValueError, RuntimeError, Halt, BindingError, subprocess.SubprocessError):
        return "unverified"

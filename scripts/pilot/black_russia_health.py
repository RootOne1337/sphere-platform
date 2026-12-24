"""Identify the HUD gauge and paired bedside prompts from user-provided QA frames.

An arc fraction is not a numeric HP reading, permission to act or evidence
that the server discharged the character. No interactions or background loop.
"""

from __future__ import annotations

import cv2
import numpy as np


def arc_fraction(frame):
    if (
        not isinstance(frame, np.ndarray)
        or frame.shape != (1080, 1920, 3)
        or frame.dtype != np.uint8
    ):
        return None
    t = np.deg2rad(np.arange(138, 196, 1))[:, None]
    r = np.arange(123, 132)[None, :]
    ys = np.rint(159.5 + r * np.sin(t)).astype(int)
    xs = np.rint(159.5 + r * np.cos(t)).astype(int)
    b, g, red = cv2.split(frame[ys, xs].astype(np.int16))
    lit = ((red > 195) & (g < 127) & (b < 149) & (red - g > 81)).sum(axis=1) >= 3
    if not lit[0] or np.any(lit[1:] & ~lit[:-1]):
        return None
    return round(float(lit.mean()), 3)


def bed_ready(frame, word, hand):
    """Match both the available-bed label and hand glyph. Never match the ring alone."""
    if (
        not isinstance(frame, np.ndarray)
        or frame.shape != (1080, 1920, 3)
        or frame.dtype != np.uint8
    ):
        return False
    # A full bar and a free bed can coexist after discharge.
    hp = arc_fraction(frame)
    if hp is None or hp >= 0.96:
        return False
    if hand.shape != (71, 68) or word.shape != (34, 454):
        return False

    def score(patch, ref):
        if (
            ref.dtype != np.uint8
            or ref.ndim != 2
            or ref.std() < 8
            or any(a > b for a, b in zip(ref.shape, patch.shape))
        ):
            return 0
        return float(
            cv2.matchTemplate(
                cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY), ref, cv2.TM_CCOEFF_NORMED
            ).max()
        )

    return (
        score(frame[899:1002, 1364:1457], hand) > 0.80
        and score(frame[230:660, 100:1600], word) > 0.82
    )


def confirm_pair(a, b, delta_seconds, word, hand):
    return 0.08 <= delta_seconds <= 1.5 and bed_ready(a, word, hand) and bed_ready(b, word, hand)

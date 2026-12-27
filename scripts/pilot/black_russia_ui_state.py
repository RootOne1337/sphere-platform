"""Recognize observed LDPlayer UI states offline using operator-supplied reference frames.

No live display capture, game inputs, networking, state changes or image outputs.
This is a HUD observation. It cannot certify server connectivity or map position.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

REGIONS = {
    "tutorial_exit": (1814, 30, 1889, 106),
    "objective": (1484, 269, 1720, 344),
    "run": (1732, 899, 1854, 1008),
    # Only the invariant caption above the name. The lower line identifies
    # a particular server and used to reject otherwise identical new players.
    "server": (102, 1001, 199, 1024),
    "disconnect_banner": (360, 201, 736, 226),
}


def frame(path: Path) -> np.ndarray:
    if path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("Frame exceeds the local diagnostic size limit")
    image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_GRAYSCALE)
    if image is None or image.shape not in ((1080, 1920), (720, 1280)):
        raise ValueError("Use a full 1920x1080 or 1280x720 game frame without window borders")
    return cv2.resize(image, (1920, 1080), interpolation=cv2.INTER_LINEAR)


def score(reference: np.ndarray, sample: np.ndarray, region: str) -> float:
    return region_score(reference, sample, REGIONS[region])


def region_score(reference: np.ndarray, sample: np.ndarray, rect: tuple) -> float:
    x, y, right, bottom = rect
    patch = reference[y:bottom, x:right]
    area = sample[y - 6 : bottom + 6, x - 6 : right + 6]
    if patch.std() < 5 or area.std() < 5:
        return 0.0
    return float(cv2.matchTemplate(area, patch, cv2.TM_CCOEFF_NORMED).max())


# Region coordinates are measured on a full 1920x1080 capture, not a desktop window.
PANELS = {
    "lobby": {
        "play": (1458, 916, 1750, 1008),
        "guest_note": (135, 457, 632, 548),
    },
    "events": {
        "title": (42, 40, 265, 79),
        "dismiss": (1807, 24, 1873, 92),
    },
    "menu": {
        "title": (693, 396, 1070, 444),
        "stop": (725, 534, 1066, 567),
        "select": (712, 603, 939, 666),
        "close": (980, 602, 1210, 669),
    },
    "world": {
        "phone": (1814, 36, 1884, 103),
        "bag": (1706, 35, 1775, 102),
        "run": REGIONS["run"],
    },
}


def disconnect_score(reference: np.ndarray, sample: np.ndarray) -> float:
    """Check all seven chat lines. Both the phrase and 'сервера' must match at the same offset."""
    x, y, right, bottom = REGIONS["disconnect_banner"]
    patch = reference[y:bottom, x:right]
    if patch.std() < 5 or patch[:, -135:].std() < 5:
        return 0.0
    best = 0.0
    # Messages move by 33 pixels when another line arrives.
    for index in range(-5, 2):
        top = y + index * 33
        area = sample[top - 7 : top + patch.shape[0] + 7, x - 6 : right + 6]
        if area.std() < 5:
            continue
        scores = cv2.matchTemplate(area, patch, cv2.TM_CCOEFF_NORMED)
        _, strength, _, (dx, dy) = cv2.minMaxLoc(scores)
        if strength <= best:
            continue
        aligned = area[dy : dy + patch.shape[0], dx : dx + patch.shape[1]]
        suffix = aligned[:, -135:]
        if suffix.std() < 5:
            continue
        tail = cv2.matchTemplate(suffix, patch[:, -135:], cv2.TM_CCOEFF_NORMED)
        best = max(best, min(strength, float(tail[0, 0])))
    return best


def highlighted_stop_score(reference: np.ndarray, sample: np.ndarray) -> float:
    """Compare the letters without the white row number, which dominates a selected row.

    Android 9 renders red type only 6 grey levels above the selected background.
    Reject blank regions, use local contrast and still require the complete word shape.
    """
    patch = reference[537:562, 752:1066]
    area = sample[531:568, 746:1072]
    if patch.std() < 5 or area.std() < 1:
        return 0.0
    return float(cv2.matchTemplate(area, patch, cv2.TM_CCOEFF_NORMED).max())


def menu_selection(sample: np.ndarray) -> str:
    """Compare the two row backgrounds in blank margins, away from the words."""
    margins = []
    for y in (468, 530):
        margins.append(float(np.median(sample[y : y + 30, 1204:1212])))
    delta = margins[1] - margins[0]
    if delta >= 35:
        return "quest_stop_selected"
    if delta <= -35:
        return "quest_restart_selected"
    return "quest_selection_unclear"


def _winter_events_score(reference: np.ndarray, sample: np.ndarray, title: float) -> float:
    """Recognize only the observed winter page with a framed, blank close control.

    The normal X check and the exported panel rectangles stay independent.
    Correlation alone also matches a darkened page behind a modal, so require
    absolute luminance, the artwork and the central text layout on this page.
    """
    if title < 0.93 or np.mean(sample[40:79, 42:265] >= 230) < 0.08:
        return 0.0
    center = sample[33:82, 1815:1865]
    if center.min() < 22 or center.max() > 33:
        return 0.0

    # Compare the entire rounded outline at the calibrated location, excluding
    # the icon on both sides. A blank rectangle or a missing border must fail.
    def outline(image):
        tile = image[18:97, 1801:1879].copy()
        tile[15:64, 14:64] = 27
        return tile

    observed, expected = outline(sample), outline(reference)
    if not (12 < observed.std() < 23 and 12 < expected.std() < 23):
        return 0.0
    rim = cv2.matchTemplate(observed, expected, cv2.TM_CCOEFF_NORMED)
    if rim[0, 0] < 0.96:
        return 0.0
    tabs = min(
        region_score(reference, sample, (48, 250, 222, 308)),
        region_score(reference, sample, (48, 752, 213, 815)),
    )
    if tabs < 0.94:
        return 0.0

    # A descending diagonal of three highlights on the winter artwork,
    # with a dark strip above them and a dark upper right corner.
    lights = (sample[515:675, 680:830] >= 180).reshape(4, 40, 3, 50).mean(axis=(1, 3))
    if lights[0].max() > 0.08 or lights[1:3, 2].max() > 0.05:
        return 0.0
    if not (lights[1, 0] > 0.40 and lights[2, 1] > 0.23 and lights[3, 2] > 0.40):
        return 0.0

    # A compact dialog can fit between the highlights and the paragraph.
    # Check the transition from textured artwork to high-contrast lettering.
    central = sample[425:665, 870:1070]
    contrast = central.reshape(6, 40, 5, 40).std(axis=(1, 3))
    if contrast.min() < 8 or contrast[2:, 3:].min() < 40:
        return 0.0
    if contrast[:3, :2].max() > 35 or not 54 < central[:120, :80].mean() < 76:
        return 0.0
    shade, glow = sample[545:585, 830:870], sample[545:585, 910:950]
    if shade.std() > 6 or not 38 < shade.mean() < 55:
        return 0.0
    if not (37 < glow.std() < 60 and 65 < glow.mean() < 100):
        return 0.0

    # Require the wide heading and intact lines on both sides of the central
    # panel. Occlusion, a solid replacement and a moved paragraph all fail.
    heading = sample[148:191, 1180:1855] >= 180
    if not all(0.15 < part.mean() < 0.30 for part in np.hsplit(heading, 3)):
        return 0.0
    for y in (468, 509, 562, 615, 669, 722):
        right = 1140 if y == 468 else 1304
        line = sample[y : y + 17, 976:right] >= 180
        if not all(0.10 < half.mean() < 0.25 for half in np.hsplit(line, 2)):
            return 0.0
        if np.mean(sample[y + 18 : y + 25, 976:right] >= 180) > 0.02:
            return 0.0
    return min(title, float(rim[0, 0]), tabs)


def inspect(
    tutorial: np.ndarray,
    disconnected: np.ndarray,
    sample: np.ndarray,
    *,
    panels: dict[str, np.ndarray] | None = None,
) -> dict:
    scores = {
        name: score(tutorial, sample, name) for name in REGIONS if name != "disconnect_banner"
    }
    scores["disconnect_banner"] = disconnect_score(disconnected, sample)
    matched = set()
    partial_menu = False
    for panel, reference in (panels or {}).items():
        matches = [region_score(reference, sample, rect) for rect in PANELS[panel].values()]
        if panel == "menu":
            names = dict(zip(PANELS[panel], matches, strict=True))
            partial_menu = sum(names[k] >= 0.8 for k in ("title", "select", "close")) >= 2
            if (
                partial_menu
                and names["stop"] < 0.8
                and menu_selection(sample) == "quest_stop_selected"
            ):
                alternate = highlighted_stop_score(reference, sample)
                if alternate >= 0.90:
                    names["stop"] = alternate
                matches = list(names.values())
        scores[panel] = min(matches)
        if scores[panel] >= 0.80:
            matched.add(panel)
        elif panel == "events":
            alternate = _winter_events_score(reference, sample, matches[0])
            if alternate:
                scores["events_winter_frame"] = alternate
                matched.add(panel)

    state = "unknown"
    if scores["disconnect_banner"] >= 0.78:
        state = "disconnected_banner"
    elif partial_menu and "menu" not in matched:
        # Never pass a partially covered dialog through to the underlying door button.
        state = "ambiguous_overlay"
    elif len(matched) > 1:
        state = "ambiguous_overlay"
    elif "menu" in matched:
        # A quest menu can be opened in unrelated missions. Require the prologue HUD too.
        if scores["tutorial_exit"] >= 0.75 and scores["objective"] >= 0.75:
            state = menu_selection(sample)
        else:
            state = "other_quest_menu"
    elif "events" in matched:
        state = "event_center"
    elif "lobby" in matched:
        state = "guest_lobby"
    elif "world" in matched:
        state = "world_hud"
    elif all(scores[k] >= 0.75 for k in ("tutorial_exit", "objective", "run", "server")):
        state = "tutorial_visible"
    return {"state": state, "scores": {k: round(v, 3) for k, v in scores.items()}}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tutorial", required=True, type=Path)
    parser.add_argument("--disconnected", required=True, type=Path)
    for name in PANELS:
        parser.add_argument(f"--{name}", type=Path, help=f"Local calibration frame for {name}")
    parser.add_argument("sample", type=Path)
    args = parser.parse_args()
    tutorial, disconnected = frame(args.tutorial), frame(args.disconnected)
    if (
        inspect(tutorial, disconnected, tutorial)["state"] != "tutorial_visible"
        or inspect(tutorial, disconnected, disconnected)["state"] != "disconnected_banner"
    ):
        parser.error("Reference frames are ambiguous or missing required UI regions")
    panels = {k: frame(getattr(args, k)) for k in PANELS if getattr(args, k)}
    print(json.dumps(inspect(tutorial, disconnected, frame(args.sample), panels=panels)))


if __name__ == "__main__":
    main()

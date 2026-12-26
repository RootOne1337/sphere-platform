"""Passive arrival observations for the winter client, build 1641.

The player arrow disappears when the rental counter opens. Classify the panel
only after the stick has been released. No selection, purchase or confirmation.
"""

from __future__ import annotations

import math
import time

# Separate the dialog body from its amount. A known title with unreadable
# numbers is never a free offer. All crops are from local operator references.
PANELS = {
    "scooter_counter": (
        "341-at-transport-end",
        (617, 374, 1306, 418),
        (735, 487, 1173, 531),
        (743, 625, 903, 686),
        (990, 625, 1150, 686),
    ),
    "scooter_offer": (
        "342-scooter-rent",
        (700, 445, 1108, 495),
        (701, 499, 946, 535),
        (706, 553, 945, 609),
        (1001, 561, 1170, 610),
    ),
    "nearby_jobs": (
        "452-tomsk-ride-end",
        (676, 367, 1253, 415),
        (700, 435, 789, 601),
        (1002, 635, 1194, 699),
    ),
    "dealership": (
        "583-arz-door-end",
        (44, 29, 312, 92),
        (48, 126, 383, 193),
        (1814, 22, 1892, 87),
        (1196, 975, 1485, 1050),
    ),
}
AMOUNT = ((953, 502, 986, 531), (816, 498, 1108, 537))
OFFERS = {
    "scooter_offer_0": ("529-tomsk-price", *AMOUNT),
    "scooter_offer_100": ("342-scooter-rent", *AMOUNT),
}
ARRIVALS = {"scooter_counter": "at_rental", "dealership": "at_dealership"}


def modal_hits(hits, gray, patches):
    if "scooter_offer" not in hits:
        return hits
    prices = {
        name
        for name in OFFERS
        if name in patches and all(patch.strength(gray) >= 0.94 for patch in patches[name])
    }
    label = prices.pop() if len(prices) == 1 else "scooter_offer_unknown"
    return (hits - {"scooter_offer"}) | {label}


def confirm_arrival(report, panel, observe, *, pause=time.sleep):
    """Preserve the raw motion result. No drive, input or retry on uncertainty."""
    if panel not in ARRIVALS:
        raise ValueError("unsupported_arrival")
    if (
        report.get("status") == "no_displacement"
        and report.get("test", {}).get("trial_state") == "released"
        and report.get("trace")
    ):
        # A shop zone can cover the world while leaving the radar live. Only
        # report a stable, known interruption. Never infer arrival or pay.
        if observe() == "kiosk_empty":
            pause(0.24)
            if observe() == "kiosk_empty":
                return dict(
                    report,
                    motion_status=report["status"],
                    status="panel_blocked",
                    blocking_panel="kiosk_empty",
                )
        return report
    # The sampler can finish its last valid radar measurement immediately
    # before the expected dialog opens. Preserve the reason for the stop and
    # require the same panel twice after verified release.
    expected_dialog = report.get("status") == f"wrong_screen_{panel}"
    if (
        (
            not expected_dialog
            and report.get("status")
            not in {"ambiguous_hud_arrow", "lost_radar", "braking", "too_little_map"}
        )
        or report.get("test", {}).get("trial_state") != "released"
        or not report.get("trace")
    ):
        return report
    last = report["trace"][-1]
    left = report["length"] - last["s"]
    if not (
        0 <= left <= 3.5
        and 0 <= last["off"] <= 1.3
        and math.hypot(left, last["off"]) <= 3.5
        and last["fine"] >= 0.65
        and (
            last["score"] >= 0.69
            or (
                expected_dialog
                and last["score"] >= 0.65
                and last["fine"] >= 0.78
                and left <= 1.4
                and last["off"] < 0.6
            )
        )
    ):
        return report
    if observe() != panel:
        return report
    pause(0.24)
    if observe() != panel:
        return report
    return dict(report, motion_status=report["status"], status=ARRIVALS[panel], arrival_panel=panel)

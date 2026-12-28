"""Screen recognizer for locally calibrated 1920 × 1080 frames of build 1641.

This layer only observes. The overlay has priority over the underlying HUD. Native
login buttons still require a unique match in the live Android hierarchy.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .black_russia_pickup import OFFERS, PANELS, modal_hits
from .black_russia_ui_state import frame, inspect

Rect = tuple[int, int, int, int]

PHONE_X = (1770, 10, 1815, 58)
GEAR = (1766, 600, 1819, 647)
CONFIG = (202, 205, 427, 268)
MENU_FOOT = (1006, 971, 1167, 1026)
DIALOG_X = (1880, 278, 1906, 306)
MAP_X = (1787, 51, 1826, 96)
INV_X = (1726, 26, 1770, 76)

# Use the fixed portions only. Never match identity fields, public chat or balances.
# Each local image is referenced by its original filename. No image is shipped.
TEMPLATES = {
    "auth_page": ("01-login", (810, 327, 1111, 396), (1093, 672, 1272, 733), (786, 438, 1117, 499)),
    "expired_page": (
        "02-guest",
        (706, 387, 1212, 449),
        (823, 503, 1092, 560),
        (871, 613, 1058, 679),
    ),
    "spawn_station": (
        "161-spawn",
        (117, 49, 599, 110),
        (147, 258, 330, 322),
        (458, 672, 525, 752),
        (894, 951, 1024, 1006),
    ),
    "spawn_last": (
        "162-last-selected",
        (117, 49, 599, 110),
        (579, 257, 892, 315),
        (885, 670, 950, 752),
        (894, 951, 1024, 1006),
    ),
    "spawn_scrolled": (
        "163-spawn-more",
        (117, 49, 599, 110),
        (1032, 253, 1153, 321),
        (1513, 441, 1750, 592),
        (894, 951, 1024, 1006),
    ),
    "create_guest": (
        "06-current",
        (651, 309, 1260, 386),
        (868, 493, 1039, 548),
        (820, 676, 1098, 755),
        (706, 571, 1254, 615),
    ),
    "starter_skin": (
        "08-skin",
        (37, 17, 377, 88),
        (35, 915, 623, 999),
        (1363, 240, 1586, 743),
        (1375, 974, 1586, 1033),
    ),
    "keyboard": (
        "25-chat",
        (68, 716, 128, 775),
        (79, 998, 120, 1059),
        (1732, 892, 1820, 963),
        (943, 813, 984, 870),
        (1762, 993, 1882, 1065),
    ),
    "menu": ("32-menu", (701, 30, 1196, 86), (728, 287, 1002, 326), MENU_FOOT),
    "statistics": (
        "87-inv-stats",
        (672, 89, 1255, 154),
        (681, 445, 920, 535),
        (878, 906, 1042, 953),
    ),
    "chat_settings": (
        "34-personal",
        (523, 298, 1149, 354),
        (725, 697, 905, 763),
        (1040, 693, 1148, 763),
    ),
    "command_groups": (
        "36-commands",
        (702, 31, 1225, 81),
        (1012, 970, 1162, 1027),
        (743, 971, 910, 1024),
    ),
    "commands": ("37-general", (558, 125, 1099, 182), (870, 866, 1040, 925)),
    "gps": ("69-nav", (697, 28, 1022, 85), MENU_FOOT),
    "gps_places": ("73-gps-sites", (643, 30, 1171, 82), (1010, 975, 1176, 1026)),
    "gps_first_jobs": ("76-novice-jobs", (646, 352, 1287, 417), (1025, 640, 1156, 687)),
    "gps_stations": ("79-stations", (693, 239, 1114, 296), (1025, 749, 1161, 815)),
    "gps_nearby": ("82-nearest", (561, 28, 1226, 83), (1018, 974, 1167, 1027)),
    "inventory": ("86-inventory", (322, 21, 596, 82), INV_X, (1177, 221, 1396, 274)),
    "phone_guide_profile": ("46-phone", (665, 256, 1239, 330), (1621, 221, 1673, 280)),
    "phone_guide_side": ("47-phone-help2", (598, 253, 1322, 331), (1621, 221, 1673, 280)),
    "phone_guide_nav": ("48-phone-help3", (643, 253, 1268, 331), (1621, 221, 1673, 280)),
    "phone": ("49-phone-main", (965, 212, 1372, 257), (1483, 675, 1597, 823), GEAR, PHONE_X),
    "phone_more": ("67-phone-second", (965, 212, 1372, 257), (733, 309, 1071, 471), GEAR, PHONE_X),
    "phone_preferences": (
        "50-phone-settings",
        CONFIG,
        (244, 291, 543, 361),
        (777, 498, 908, 541),
        GEAR,
    ),
    "personal": ("51-config", CONFIG, (672, 225, 997, 273), (675, 467, 1048, 515), GEAR),
    "winter": ("52-winter", CONFIG, (658, 204, 1073, 258), (661, 372, 1240, 425), GEAR),
    "audio": ("53-sound", CONFIG, (672, 205, 1005, 265), (674, 352, 1017, 411), GEAR),
    "audio_more": ("60-sound-b", CONFIG, (673, 220, 1169, 263), (669, 758, 995, 805), GEAR),
    "graphics": ("54-graphics", CONFIG, (676, 205, 938, 253), (674, 346, 1075, 412), GEAR),
    "graphics_more": ("58-graphics-b", CONFIG, (674, 232, 1146, 291), (679, 688, 874, 748), GEAR),
    "controls": ("55-control", CONFIG, (671, 218, 1089, 277), (671, 344, 1125, 410), GEAR),
    "controls_more": ("56-control-b", CONFIG, (672, 302, 1291, 361), (678, 635, 1082, 673), GEAR),
    "controls_last": (
        "65-control-last",
        CONFIG,
        (679, 467, 1031, 526),
        (681, 724, 1002, 784),
        GEAR,
    ),
    "graphics_scroll_1": (
        "57-graphics-top",
        CONFIG,
        (675, 232, 1075, 289),
        (678, 391, 1150, 428),
        GEAR,
    ),
    "graphics_scroll_2": (
        "61-graphics",
        CONFIG,
        (673, 358, 1128, 418),
        (675, 507, 1066, 565),
        GEAR,
    ),
    "graphics_scroll_3": (
        "62-graphics-mid",
        CONFIG,
        (672, 257, 1155, 312),
        (678, 412, 1124, 462),
        GEAR,
    ),
    "controls_scroll": ("63-control", CONFIG, (670, 338, 1312, 385), (675, 646, 1101, 702), GEAR),
    "map_guide": ("20-map", (814, 181, 1105, 224), (1732, 159, 1785, 223)),
    "map_legend": ("104-legend", (94, 51, 140, 96), (174, 52, 371, 96), MAP_X),
    "map": ("21-map-site", (94, 51, 140, 96), (174, 52, 371, 96), MAP_X),
    "registration_notice": (
        "42-guest-warning",
        DIALOG_X,
        (1572, 448, 1803, 491),
        (1478, 290, 1644, 319),
    ),
    "winter_notice": ("44-pause", DIALOG_X, (1481, 285, 1694, 325), (1603, 431, 1773, 467)),
}
NOTICES = frozenset({"registration_notice", "winter_notice"})
MODALS = frozenset(
    {
        "menu",
        "chat_settings",
        "statistics",
        "command_groups",
        "commands",
        "gps",
        "gps_nearby",
        "gps_stations",
        "gps_first_jobs",
        "gps_places",
        "store_247",
    }
)


@dataclass(frozen=True)
class Patch:
    area: Rect
    pixels: np.ndarray

    def strength(self, gray):
        x, y, X, Y = self.area
        # A horizontal card list can finish several pixels off its resting point.
        pad = (
            8
            if self.area
            in {
                (147, 258, 330, 322),
                (458, 672, 525, 752),
                (579, 257, 892, 315),
                (885, 670, 950, 752),
            }
            else 4
        )
        window = gray[y - pad : Y + pad, x - pad : X + pad]
        if window.std() < 3:
            return 0.0
        return float(cv2.matchTemplate(window, self.pixels, cv2.TM_CCOEFF_NORMED).max())


    def lettering(self, gray):
        """Suppress broad lighting changes behind a translucent notice."""
        x, y, X, Y = self.area
        def detail(a):
            p=a.astype(np.float32)
            return p-cv2.GaussianBlur(p,(0,0),3)
        text=detail(self.pixels)[3:-3,3:-3]
        region=detail(gray[y-6:Y+6,x-6:X+6])
        if text.std()<3 or region.std()<3:
            return 0.
        return float(cv2.matchTemplate(region,text,cv2.TM_CCOEFF_NORMED).max())


# A launcher update is a hard stop, never an action to install a package.
PATCH_FRAMES = {
    # Dismissible overlays from the winter port. Keep only the close glyph,
    # fixed heading and visual title or empty-order total. No personal data.
    "pass_offer": (
        "744-pass-end",
        (1802, 17, 1889, 95),
        (68, 120, 536, 172),
        (1390, 413, 1871, 625),
    ),
    "kiosk_empty": (
        "758-kiosk-end",
        (1390, 270, 1497, 342),
        (434, 279, 740, 355),
        (439, 695, 627, 795),
    ),
    # The list and the highlighted item are mutable, even after a purchase.
    # Only the shop title and the two footer buttons are stable.
    "store_247": (
        "2809-shop-end",
        (607, 27, 841, 79),
        (700, 954, 949, 1047),
        (974, 955, 1218, 1046),
    ),
    # The guest warning expands on the second level. Retain the play button,
    # guest header and warning independently. Never match identity or chat.
    "guest_lobby": (
        "609-slot2-end",
        (1458, 916, 1750, 1008),
        (135, 398, 706, 473),
        (131, 329, 264, 369),
    ),
    "content_patch_required": (
        "586-update32",
        (567, 274, 1344, 356),
        (664, 608, 1235, 690),
        (834, 744, 1090, 817),
    ),
    "launcher_update_required": (
        "586-dec26-return-end",
        (558, 283, 1360, 383),
        (634, 582, 1281, 692),
        (840, 717, 1085, 803),
    ),
}


class Screens:
    def __init__(self, path: Path, base):
        self.base = base
        self.patches = {}
        for name, (stem, *rectangles) in (TEMPLATES | PANELS | OFFERS | PATCH_FRAMES).items():
            if name not in TEMPLATES and not (path / f"{stem}.png").is_file():
                continue
            src = frame(path / f"{stem}.png")
            items = []
            for rect in rectangles:
                x, y, X, Y = rect
                patch = src[y:Y, x:X].copy()
                if patch.std() < 4:
                    raise ValueError(f"Unusable local reference {name} {rect}")
                items.append(Patch(rect, patch))
            self.patches[name] = items

    def matches(self, gray):
        hits = {
            k
            for k, items in self.patches.items()
            if k not in OFFERS and all(t.strength(gray) >= (0.80 if k in NOTICES else 0.915 if k in PANELS else 0.865) for t in items)
        }
        # The white station wall shows through the title. Require independent
        # strong matches on both the X and the actual button before using text.
        if "registration_notice" not in hits and "registration_notice" in self.patches:
            close,button,caption=self.patches["registration_notice"]
            if (close.strength(gray)>=.94 and button.strength(gray)>=.94
                    and caption.lettering(gray)>=.865):
                hits.add("registration_notice")
        return modal_hits(hits, gray, self.patches)

    def classify(self, gray):
        if gray.ndim != 2 or gray.shape != (1080, 1920) or gray.dtype != np.uint8:
            raise ValueError("Expected an unscaled 1080p game frame")
        raw = inspect(self.base.tutorial, self.base.disconnected, gray, panels=self.base.panels)[
            "state"
        ]
        if raw == "disconnected_banner":
            return raw
        hits = self.matches(gray)
        if "guest_lobby" in hits and raw not in ("unknown","guest_lobby"):
            return "ambiguous_overlay"
        if "keyboard" in hits:
            return "keyboard"
        if "map_guide" in hits:
            hits -= {"map", "map_legend"}
        if any(name.startswith("phone_guide_") for name in hits):
            hits -= {"phone", "phone_more"}
        if hits & MODALS or hits.intersection(PANELS) or any(k.startswith("scooter_offer_") for k in hits):
            hits -= NOTICES
        if raw == "world_hud" and not hits - NOTICES:
            core = gray[306:922:4, 350:1430:4]
            if core.std() < 17 or np.mean(core < 10) > 0.75:
                return "dim_or_transition"
        if len(hits) > 1:
            return "ambiguous_overlay"
        if hits:
            hit = next(iter(hits))
            if hit in NOTICES and raw != "world_hud":
                return "ambiguous_overlay"
            return hit
        if raw == "world_hud":
            # Keep movement inhibited when a price or order has changed.
            for k in ("pass_offer", "kiosk_empty"):
                if k in self.patches and all(t.strength(gray) > 0.84 for t in self.patches[k][:2]):
                    return "ambiguous_overlay"
            # Other native dialogs can keep every HUD icon visible behind a panel.
            # Don't treat a partially matched modal as a ready player.
            for k in MODALS:
                # The optional winter shop reference may be absent from older
                # capture sets. The title still blocks motion under a receipt.
                if k in self.patches and self.patches[k][0].strength(gray) > 0.73:
                    return "ambiguous_overlay"
            if self.patches["registration_notice"][0].strength(gray) > 0.77:
                return "ambiguous_overlay"
        return raw

"""Compile private, sampled luminance templates for a local Android test APK.

The small binary is tied to one layout. Never publish templates or signed test
binaries. A screen name selects a crop, never a click or an Android permission.
"""

from __future__ import annotations

import argparse
import io
import struct
from pathlib import Path

from .black_russia_screens import TEMPLATES
from .black_russia_ui_state import PANELS, REGIONS, frame

MAGIC = b"BRV1"
EXTRA = {
    "guest_lobby": ("lobby", *PANELS["lobby"].values()),
    "event_center": ("events", *PANELS["events"].values()),
    "quest_dialog": ("menu", *(PANELS["menu"][k] for k in ("title", "select", "close"))),
    "tutorial_visible": (
        "tutorial",
        *(REGIONS[k] for k in ("tutorial_exit", "objective", "run", "server")),
    ),
    "world_hud": ("world", *PANELS["world"].values()),
    "disconnected_banner": ("disconnected", REGIONS["disconnect_banner"], (601, 201, 736, 226)),
}


def compile_bank(root: Path, *, mine=False, ward=False):
    out = io.BytesIO()
    items = {
        **TEMPLATES,
        **EXTRA,
        "spawn_pending": (
            "161-spawn",
            (117, 49, 599, 110),
            (147, 258, 330, 322),
            (579, 257, 892, 315),
        ),
    }

    def extend(templates):
        if items.keys() & templates.keys() or len(items) + len(templates) > 128:
            raise ValueError("Invalid BRV1 extension")
        items.update(templates)

    if mine:
        from .black_russia_mine_scripts import MINE_TEMPLATES

        extend(MINE_TEMPLATES)
    if ward:
        from .black_russia_ward_scripts import WARD_TEMPLATES

        extend(WARD_TEMPLATES)
    out.write(MAGIC)
    out.write(struct.pack(">H", len(items)))
    for key, (stem, *rects) in items.items():
        name = key.encode("ascii")
        out.write(struct.pack(">H", len(name)))
        out.write(name)
        out.write(struct.pack(">B", len(rects)))
        img = frame(root / ("references" if key in EXTRA else "flow-01") / f"{stem}.png")
        for x, y, X, Y in rects:
            tile = img[y:Y, x:X]
            pitch = 1
            while tile[::pitch, ::pitch].size > 1550:
                pitch += 1
            grid = tile[::pitch, ::pitch]
            if grid.std() < 4:
                raise ValueError(f"Unusable reference {key}")
            out.write(struct.pack(">HHHHB", x, y, X - x, Y - y, pitch))
            out.write(grid.tobytes())
    return out.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--mine", action="store_true", help="Include the private mine UI crops")
    parser.add_argument("--ward", action="store_true", help="Include the private ward UI crops")
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        parser.error("Keep calibration outside the checkout")
    args.output.write_bytes(compile_bank(args.root, mine=args.mine, ward=args.ward))


if __name__ == "__main__":
    main()

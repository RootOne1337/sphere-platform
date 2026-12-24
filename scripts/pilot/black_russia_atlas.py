"""Build a local read-only map detector from matching user-supplied game data."""

from __future__ import annotations

import argparse
import struct
from io import BytesIO
from pathlib import Path

import cv2

from .black_russia_map import ICONS, coordinates
from .black_russia_ui_state import frame


def encode(base, legend, icons=ICONS):
    out = BytesIO()
    out.write(struct.pack(">4sH", b"BRM1", len(icons)))
    for kind, x, y, d in icons:
        tile = base[y - d : y + d, x - d : x + d]
        if tile.shape != (d * 2, d * 2) or not 11 <= d <= 18 or tile.std() < 25:
            raise ValueError("Invalid reference icon")
        if not 1 <= len(legend[kind]) <= 160:
            raise ValueError("Invalid legend")
        # Choose a bright interior pixel for cheap candidate generation.
        weight = (
            cv2.blur(tile.astype("f"), (5, 5), borderType=cv2.BORDER_CONSTANT) * 0.8 + tile * 0.2
        )
        anchor = int(weight.argmax())
        out.write(struct.pack(">HBHH", kind, d, anchor, len(legend[kind])))
        out.write(tile.tobytes())
        for wx, wy in legend[kind]:
            if not (abs(wx) < 4000 and abs(wy) < 4000):
                raise ValueError("Invalid landmark")
            out.write(struct.pack(">ff", wx, wy))
    return out.getvalue()


def compile_map(root):
    base = frame(root / "flow-01" / "21-map-site.png")
    path = root / "client-16.124.0" / "jsons" / "client-jsons.zip"
    return encode(base, coordinates(path))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        cli.error("Keep calibration outside the checkout")
    args.output.write_bytes(compile_map(args.root))


if __name__ == "__main__":
    main()

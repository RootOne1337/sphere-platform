"""CLI for a single supervised HUD observation or short, pre-inspected test path.

It runs locally on the workstation. No server, listener, game login or background
loop. Movement requires an explicit route, inspection bounds and --execute.
"""

from __future__ import annotations

import argparse
import json
import math
import struct
import subprocess
import time
import zipfile
from pathlib import Path

import cv2
import numpy as np

from .black_russia_flow import Game, Halt
from .black_russia_localizer import ARCHIVE, RadarAtlas, agree
from .black_russia_radar import Uncertain, mini_angle, tile, wrap
from .black_russia_walk import Bounds, feedback


def acceleration(atlas, device):
    if device == "cpu":
        return None
    import pyopencl as cl

    from .black_russia_gpu import CoarseGPU

    devices = [
        d
        for platform in cl.get_platforms()
        for d in platform.get_devices()
        if d.type & cl.device_type.GPU
    ]
    if not devices:
        raise Uncertain("no_opencl_gpu")
    return CoarseGPU(atlas.plane, max(devices, key=lambda d: d.max_compute_units))


def parse_raw(raw):
    if len(raw) != 1920 * 1080 * 4 + 16 or struct.unpack_from("<III", raw) != (1920, 1080, 1):
        raise Halt("unexpected_frame_header")
    return cv2.cvtColor(
        np.frombuffer(raw, offset=16, dtype=np.uint8).reshape((1080, 1920, 4)), cv2.COLOR_RGBA2BGR
    )


class Session:
    def __init__(self, game, atlas, *, engine=None, raw=False):
        self.game, self.atlas, self.engine, self.raw = game, atlas, engine, raw
        self.fixes = []
        self.latest = None

    def hud(self):
        # Even a failed observation invalidates any preceding input opportunity.
        self.latest = None
        if self.raw:
            self.game.guard()
            image = parse_raw(self.game.read("exec-out", "screencap"))
            self.game.guard()
        else:
            image = self.game.snapshot()
        state = self.game.screens.classify(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY))
        if state != "world_hud":
            raise Uncertain("wrong_screen_" + state)
        self.latest = time.monotonic()
        return image

    def fix(self):
        start = time.monotonic()
        pair = []
        for _ in range(2):
            image = self.hud()
            pair.append(self.atlas.global_fix(image, engine=self.engine))
        loc = agree(*pair)
        self.fixes.append(
            {
                "seconds": round(time.monotonic() - start, 3),
                "xy": list(loc.xy),
                "yaw": round(loc.yaw, 2),
                "score": round(loc.score, 3),
                "margin": round(loc.margin, 3),
            }
        )
        return loc.xy, wrap(loc.yaw + mini_angle(tile(image)) - 90), image

    def swipe(self, x, y, x1, y1, millis):
        self.game.guard()
        if self.latest is None or time.monotonic() - self.latest > 2.5:
            raise Uncertain("stale_frame")
        self.latest = None
        self.game.shell(f"input swipe {x} {y} {x1} {y1} {millis}")

    def turn(self, pixels):
        if type(pixels) is not int or not 1 <= abs(pixels) <= 536:
            raise Uncertain("turn_limit")
        x = 1180 if pixels > 0 else 1440
        self.swipe(x, 510, x + pixels, 510, max(265, round(abs(pixels) * 1.12)))
        time.sleep(0.255)
        self.hud()
        return self.hud()

    def step(self, dx, dy, millis):
        if (
            not all(type(t) is int for t in (dx, dy, millis))
            or abs(dx) > 64
            or not -185 <= dy <= -170
            or not 440 <= millis <= 1850
        ):
            raise Uncertain("stick_limit")
        self.swipe(296, 850, 296 + dx, 850 + dy, millis)
        time.sleep(0.42)
        self.hud()
        return self.hud()


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--adb", required=True)
    cli.add_argument("--device", required=True)
    cli.add_argument("--root", required=True, type=Path)
    cli.add_argument("--engine", choices=("cpu", "opencl"), default="cpu")
    cli.add_argument(
        "--raw", action="store_true", help="16-byte RGBA header, calibrated LDPlayer 9 only"
    )
    cli.add_argument("--bounds", type=float, nargs=4, metavar=("WEST", "EAST", "SOUTH", "NORTH"))
    cli.add_argument("--point", action="append", type=float, nargs=2, metavar=("X", "Y"))
    cli.add_argument("--execute", action="store_true")
    args = cli.parse_args(argv)
    if args.execute != bool(args.bounds) or args.execute != bool(args.point):
        cli.error("--point, --bounds and --execute are required together")
    if args.bounds and not all(math.isfinite(x) for x in args.bounds):
        cli.error("Use a finite test area")
    cv2.setNumThreads(3)
    try:
        g = Game(args.adb, args.device, args.root)
        atlas = RadarAtlas(args.root / ARCHIVE)
        try:
            engine = acceleration(atlas, args.engine)
        except (ImportError, RuntimeError, ValueError) as exc:
            raise Uncertain("requested_backend_unavailable") from exc
        session = Session(g, atlas, engine=engine, raw=args.raw)
        if args.execute:
            result = feedback(session, args.point, Bounds(*args.bounds), atlas=atlas)
        else:
            session.fix()
            result = {"outcome": "located"}
        return {**result, "fixes": session.fixes, "engine": args.engine}
    except (Uncertain, Halt) as e:
        return {"outcome": "halt", "reason": str(e)}
    except (OSError, ValueError, subprocess.SubprocessError, cv2.error, zipfile.BadZipFile):
        return {"outcome": "halt", "reason": "device_or_reference_error"}


if __name__ == "__main__":
    report = main()
    print(json.dumps(report, ensure_ascii=False, allow_nan=False))
    if report["outcome"] not in ("verified_end", "located"):
        raise SystemExit(2)

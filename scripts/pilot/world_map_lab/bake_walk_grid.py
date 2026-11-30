"""Build a calibrated walking reference grid from a bounded area of the source map."""

import argparse
import json
import math
from pathlib import Path

from playwright.sync_api import sync_playwright

from scripts.pilot.world_map_lab.bake_world_course import renderer
from scripts.pilot.world_map_lab.check_destination_district import bake_views, grid_sites, map_views
from scripts.pilot.world_map_lab.live_destination import RoadMap
from scripts.pilot.world_map_lab.live_destination_atlas import SIZE


def bake(scene, bounds, focal_at_640, output, *, planner, step, chrome):
    x0, y0, x1, y1 = bounds
    if (
        not 4 <= step <= 12
        or x1 < x0
        or y1 < y0
        or ((x1 - x0) // step + 1) * ((y1 - y0) // step + 1) > 512
        or not math.isfinite(focal_at_640)
        or not 80 <= focal_at_640 <= 1200
    ):
        raise ValueError("invalid reference grid bounds, spacing, or lens")
    if output.suffix != ".npz" or output.exists():
        raise ValueError("expected a new .npz output")
    road = RoadMap(planner)
    revision = road.meta["placementRevision"]
    if json.loads(scene.read_bytes())["revision"] != revision:
        raise ValueError("source map and walking mesh revisions differ")
    sites = [[x, y, z + 0.10] for x, y, z in grid_sites(road, bounds, step, ["walk"])]
    if not sites or len(sites) > 512:
        raise ValueError("no walking surfaces or too many elevation levels for one grid")
    output.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=chrome, headless=True,
            args=["--enable-gpu", "--use-angle=d3d11", "--disk-cache-size=16777216"],
        )
        try:
            page, focal = renderer(browser, road.base, scene, SIZE, focal_at_640=focal_at_640)
            return bake_views(
                map_views(page, sites, 45, focal), revision, output,
                engine_reference_spacing=step,
            )
        finally:
            browser.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--scene", type=Path, required=True)
    cli.add_argument("--bounds", type=int, nargs=4, required=True)
    cli.add_argument("--focal-at-640", type=float, required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--planner", default="http://127.0.0.1:8817")
    cli.add_argument("--step", type=int, default=12)
    cli.add_argument("--chrome")
    evidence = bake(**vars(cli.parse_args()))
    print(f"{evidence['trainingViews']} views, {evidence['landmarks']} landmarks", flush=True)

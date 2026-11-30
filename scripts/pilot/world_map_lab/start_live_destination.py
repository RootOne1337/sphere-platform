"""Start or reuse the local road planner and registered image service on Windows."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

from scripts.pilot.world_map_lab.detail_scene_service import detail_appearance


def code_digest():
    folder = Path(__file__).resolve().parent
    digest = hashlib.sha256()
    for name in (
        "live_destination.py",
        "live_destination_atlas.py",
        "destination_tiles.py",
        "destination_detail.py",
        "ariane_geometry.py",
        "detail_scene_service.py",
        "ariane_terrain_materials.mjs",
        "journey_scene.mjs",
        "destination_itinerary.py",
        "world_scene_acquisition.py",
        "world_survey_clip.py",
        "walk_frame_archive.py",
        "stationary_walk_views.py",
        "source_block_locator.py",
        "source_pavement_support.py",
        "source_place_aliases.py",
        "visual_sweep.py",
        "stream_sweep.py",
        "world_scene_retrieval.py",
        "world_material_search.py",
        "world_material_pose.py",
        "render_world_search_views.py",
        "observe_world_journey.mjs",
        "verify_world_scene_candidates.py",
        "verify_world_scene_sparse.py",
        "scooter_road_access.py",
        "walking_mesh_tracker.py",
        "walking_camera_rotation.py",
        "world_walk_trip.py",
        "pedestrian_surface.py",
        "pedestrian_crossing.py",
        "pedestrian_corridor.py",
        "survey_clearance.py",
        "serve_world_navmesh.py",
    ):
        digest.update(hashlib.sha256((folder / name).read_bytes()).digest())
    digest.update(hashlib.sha256((folder.parent / "route_roma_runtime.py").read_bytes()).digest())
    return digest.hexdigest()


def get(url, *, origin="http://127.0.0.1:3015"):
    try:
        with urlopen(
            Request(url, headers={"Origin": origin}), timeout=2
        ) as response:
            return json.load(response)
    except (URLError, TimeoutError):
        return None


def start(module, args, url, log):
    existing = get(url)
    if existing is not None:
        return existing
    root = Path(__file__).resolve().parents[3]
    name = module.rsplit(".", 1)[-1]
    log_file = log / (name + "-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".log")
    with log_file.open("xb") as output:
        process = subprocess.Popen(
            [sys.executable, "-u", "-m", module, *map(str, args)],
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    end = time.monotonic() + 90
    while time.monotonic() < end:
        if process.poll() is not None:
            raise RuntimeError(f"{name} exited; see {log_file}")
        result = get(url)
        if result is not None:
            return result
        time.sleep(0.4)
    raise TimeoutError(f"{name} did not start; see {log_file}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("map-folder", "atlas", "logs"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument(
        "--search-atlas", action="append", nargs=2, default=[], metavar=("DISTRICT", "NPZ")
    )
    parser.add_argument(
        "--walk-weather-atlas", action="append", nargs=2, default=[], metavar=("LABEL", "NPZ")
    )
    parser.add_argument(
        "--water", type=Path, help="Source data/water.dat for detailed street map tiles"
    )
    parser.add_argument("--world-search-config", type=Path)
    parser.add_argument("--source-block-index", type=Path)
    parser.add_argument("--source-knn-backend", choices=("flann", "hip"), default="flann")
    parser.add_argument("--pedestrian-material-overlay", type=Path)
    parser.add_argument("--survey-worker", type=Path, help="Browser panorama worker for world search")
    parser.add_argument("--texture-pack", type=Path)
    parser.add_argument("--terrain-overview", type=Path)
    parser.add_argument("--menu-background", type=Path)
    parser.add_argument("--drive-region", action="append", default=[], metavar="DISTRICT")
    parser.add_argument("--search-hfov", action="append", type=float, default=[])
    parser.add_argument("--preview-origin", action="append", default=[])
    args = parser.parse_args()
    if args.source_knn_backend != "flann" and not args.source_block_index:
        parser.error("--source-knn-backend hip requires --source-block-index")
    folder = args.map_folder.resolve(strict=True)
    atlas = args.atlas.resolve(strict=True)
    adapter = (folder / "journey/ariane-nav.dll").resolve(strict=True)
    logs = args.logs.resolve()
    logs.mkdir(parents=True, exist_ok=True)
    texture_pack = args.texture_pack.resolve(strict=True) if args.texture_pack else None
    overlay = args.pedestrian_material_overlay.resolve(strict=True) if args.pedestrian_material_overlay else None
    overlay_signature = json.loads(overlay.with_suffix(".json").read_bytes())["sha256"] if overlay else None
    road = start(
        "scripts.pilot.world_map_lab.serve_world_navmesh",
        [
            "--folder",
            folder,
            "--adapter",
            adapter,
            "--port",
            "8817",
            *(["--detail-folder", texture_pack] if texture_pack else []),
            *(["--pedestrian-material-overlay", overlay] if overlay else []),
        ],
        "http://127.0.0.1:8817/api/world",
        logs,
    )
    appearance = detail_appearance(texture_pack) if texture_pack else None
    if appearance and road.get("detailAppearance") != appearance:
        raise ValueError("The map server is still serving a different texture pack")
    search_args = []
    if road.get("pedestrianMaterialOverlay") != overlay_signature:
        raise ValueError("the planner is using a different pedestrian material overlay")
    if overlay:
        search_args.extend(["--pedestrian-material-overlay", overlay])
    index_signature = None
    if args.source_block_index:
        if not args.world_search_config:
            parser.error("--source-block-index requires --world-search-config")
        index = args.source_block_index.resolve(strict=True)
        index_signature = hashlib.sha256((index / "index.json").read_bytes()).hexdigest()
        search_args.extend(["--source-block-index", index, "--source-knn-backend", args.source_knn_backend])
    for angle in args.search_hfov:
        search_args.extend(["--search-hfov", str(angle)])
    for origin in args.preview_origin:
        search_args.extend(["--preview-origin", origin])
    for name in args.drive_region:
        search_args.extend(["--drive-region", name])
    expected_config = None
    if args.survey_worker:
        if not args.world_search_config:
            parser.error("--survey-worker requires --world-search-config")
        search_args.extend(["--survey-worker", args.survey_worker.resolve(strict=True)])
    if args.world_search_config:
        config = args.world_search_config.resolve(strict=True)
        search_args.extend(["--world-search-config", config])
        expected_config = hashlib.sha256(config.read_bytes()).hexdigest()
    menu_digest = None
    if args.menu_background:
        background = args.menu_background.resolve(strict=True)
        search_args.extend(["--menu-background", background])
        menu_digest = hashlib.sha256(background.read_bytes()).hexdigest()
    expected = {}
    for label, filename in args.search_atlas:
        path = Path(filename).resolve(strict=True)
        search_args.extend(["--search-atlas", label, path])
        with path.open("rb") as source:
            expected[label] = hashlib.file_digest(source, "sha256").hexdigest()
    expected_weather = {}
    for label, filename in args.walk_weather_atlas:
        path = Path(filename).resolve(strict=True)
        search_args.extend(["--walk-weather-atlas", label, path])
        with path.open("rb") as source:
            expected_weather[label] = hashlib.file_digest(source, "sha256").hexdigest()
    if args.water:
        search_args.extend(["--detail-folder", folder, "--water", args.water.resolve(strict=True)])
    if texture_pack:
        search_args.extend(["--texture-pack", texture_pack])
    if args.terrain_overview:
        search_args.extend(["--terrain-overview", args.terrain_overview.resolve(strict=True)])
    visual = start(
        "scripts.pilot.world_map_lab.live_destination",
        ["--atlas", atlas, "--logs", logs, *search_args],
        "http://127.0.0.1:8849/world",
        logs,
    )
    for origin in args.preview_origin:
        if get("http://127.0.0.1:8849/world", origin=origin) is None:
            raise ValueError(f"The running visual service does not admit preview origin {origin}")
    with atlas.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    if (
        visual.get("codeDigest") != code_digest()
        or visual.get("sourceBlockIndex") != index_signature
        or visual.get("sourceLocalBackend") != (args.source_knn_backend if index_signature else None)
        or visual.get("pedestrianMaterialOverlay") != overlay_signature
        or (visual.get("worldSearch") or {}).get("config") != expected_config
        or bool((visual.get("worldSearch") or {}).get("surveyClip")) != bool(args.survey_worker)
        or visual.get("searchCameraHfovs", []) != args.search_hfov
        or visual.get("searchAtlases", {}) != expected
        or visual.get("walkWeatherAtlases", {}) != expected_weather
        or visual.get("menuBackgroundDigest") != menu_digest
        or visual.get("driveRegions", []) != args.drive_region
        or (args.water and not visual.get("streetTiles"))
        or (
            appearance
            and args.water
            and any(
                (visual.get("streetTiles") or {}).get(key) != appearance[key]
                for key in ("textureLimit", "layeredMaterials")
            )
        )
        or visual.get("atlasDigest") != digest
        or visual.get("mapRevision") != road["drive"]["placementRevision"]
    ):
        raise ValueError(
            "The running visual atlas or road revision differs from the selected files"
        )
    print("Ready: http://127.0.0.1:3015")


if __name__ == "__main__":
    main()

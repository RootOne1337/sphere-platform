"""Build a resumable visual search gallery from the road mesh across the entire world."""

import argparse
import base64
import hashlib
import json
import math
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np
from playwright.sync_api import sync_playwright

from scripts.pilot.world_map_lab.live_destination import RoadMap


def select_sites(faces, spacing):
    counts = faces["vertices"]
    xyz = faces["xyz"]
    if not np.all((counts >= 3) & (counts <= xyz.shape[1])):
        raise ValueError("invalid road polygon")
    mask = np.arange(xyz.shape[1])[None, :] < counts[:, None]
    centers = np.where(mask[:, :, None], xyz, 0.0).sum(axis=1) / counts[:, None]
    cells = np.floor(centers[:, :2] / spacing).astype(int)
    # Keep a real polygon center on each elevation instead of averaging stacked roads.
    groups = defaultdict(list)
    for i, cell in enumerate(cells):
        groups[tuple(cell)].append(i)
    result = []
    for col, row in sorted(groups, key=lambda ij: (ij[0], ij[1] if ij[0] % 2 else -ij[1])):
        pts = centers[groups[col, row]]
        xy = np.array([col + 0.5, row + 0.5]) * spacing
        ordered = np.argsort(np.linalg.norm(pts[:, :2] - xy, axis=1), kind="stable")
        levels = []
        for i in ordered:
            x, y, z = pts[i]
            if all(abs(z - other) > 6 for other in levels):
                result.append([round(x, 3), round(y, 3), round(z + 1.45, 3)])
                levels.append(z)
    return result


def budgeted_sites(faces, spacing, limit):
    sites = select_sites(faces, spacing)
    if limit is None:
        return sites, spacing
    if not 32 <= limit <= 4096:
        raise ValueError("invalid gallery site budget")
    while len(sites) > limit and spacing < 512:
        spacing = min(512, max(spacing + 1, math.ceil(spacing * math.sqrt(len(sites) / limit))))
        sites = select_sites(faces, spacing)
    if len(sites) > limit:
        raise ValueError("gallery site budget cannot represent all levels")
    return sites, spacing


def focused_sites(faces, seeds, outer_sites, limit):
    """Use real walking faces near every candidate before sampling its surroundings."""
    count = faces["vertices"]
    mask = np.arange(faces["xyz"].shape[1]) < count[:, None]
    centers = np.where(mask[..., None], faces["xyz"], 0).sum(axis=1) / count[:, None]
    selected = []
    # A roughly 128 m overview cell can rank the right region but provide
    # a camera on the other side of the nearest block.
    offsets = [(0.0, 0.0)]
    for distance in (14.0, 28.0, 52.0):
        for angle in np.arange(8) * math.tau / 8:
            offsets.append((distance * math.cos(angle), distance * math.sin(angle)))
    nearby = []
    for seed in seeds:
        keep = (np.linalg.norm(centers[:, :2] - seed[:2], axis=1) <= 80) & (
            np.abs(centers[:, 2] + 1.45 - seed[2]) <= 7
        )
        nearby.append(centers[keep])
    central_budget = max(len(seeds), 3 * limit // 4)
    for dx, dy in offsets:
        for seed, positions in zip(seeds, nearby):
            if not len(positions):
                continue
            target = np.array([seed[0] + dx, seed[1] + dy])
            distance = np.linalg.norm(positions[:, :2] - target, axis=1)
            j = int(np.argmin(distance))
            if distance[j] > 13:
                continue
            x, y, z = positions[j]
            eye = [round(x, 3), round(y, 3), round(z + 1.45, 3)]
            if all(math.dist(eye, previous) >= 5 for previous in selected):
                selected.append(eye)
            if len(selected) >= central_budget:
                break
        if len(selected) >= central_budget:
            break
    for eye in outer_sites:
        if all(math.dist(eye, previous) >= 5 for previous in selected):
            selected.append(eye)
        if len(selected) == limit:
            break
    return selected


def spatial_render_order(sites):
    """Keep adjacent cameras on the same loaded tiles without changing their indices."""
    remaining = set(range(len(sites)))
    current = 0
    while remaining:
        remaining.remove(current)
        yield current
        if remaining:
            current = min(remaining, key=lambda i: (math.dist(sites[current][:2], sites[i][:2]), i))


CAPTURE = """async ({width,height})=>{
const {createWorld}=await import('/journey/scene.mjs');
const config=await (await fetch('/journey/route.json')).json();
const canvas=document.querySelector('canvas');
const world=await createWorld(canvas,config);
world.size(width,height);world.vehicle(null,0,false);
const strip=document.createElement('canvas');strip.width=4*width;strip.height=2*height;
const c=strip.getContext('2d');window.searchViews=async eye=>{
 await world.ensure(...eye);
 for(let i=0;i<8;i++){
  world.pose([...eye,i*Math.PI/4,-.015]);
  world.renderer.render(world.scene,world.camera);
  c.drawImage(canvas,i%4*width,Math.floor(i/4)*height,width,height);
 }
 return strip.toDataURL('image/jpeg',.9).split(',')[1]
};
return {vfov:world.camera.fov,aspect:world.camera.aspect};
}"""


def agreed_regions(groups):
    # The whole-map gallery samples at roughly 128 m. Adjacent views can
    # retrieve different gallery cameras on the same block.
    radius = 150
    ranked = [
        [item["eye"] for item in group["candidates"] if not item.get("source")][:6]
        for group in groups
    ]

    def nearby(a, b):
        return math.dist(a[:2], b[:2]) < radius and abs(a[2] - b[2]) < 7

    def agreement(eye):
        # Each independently rotated group gets one vote per neighborhood.
        evidence = []
        for group in ranked:
            match = next(((rank, other) for rank, other in enumerate(group) if nearby(eye, other)), None)
            if match is not None:
                rank, other = match
                evidence.append((1 / (rank + 1), math.dist(eye[:2], other[:2])))
        return len(evidence), sum(weight for weight, _ in evidence), -sum(
            distance * weight for weight, distance in evidence
        )

    supported = []
    for eye in (eye for group in ranked for eye in group):
        score = agreement(eye)
        if score[0] >= 2:
            supported.append((score, eye))
    selected = []
    for _, eye in sorted(supported, key=lambda match: match[0], reverse=True):
        if all(not nearby(eye, other) for other in selected):
            selected.append(eye)
    return selected


def candidate_regions(search, limit, *, prefer_recent=False):
    """Share a bounded rendering budget between independently rotated query groups."""
    groups = sorted(
        search["results"], key=lambda g: (g["distinctDirections"], len(g["frames"])), reverse=True
    )
    if not groups or limit <= 0:
        return []
    newest = max(groups, key=lambda group: max(group["frames"], default=-1))
    seeds = agreed_regions(groups)[:limit] if prefer_recent else []
    if len(seeds) == limit:
        return seeds
    if prefer_recent and newest is not groups[0] and newest["candidates"] and not seeds:
        # A different room or teleported player can arrive as a lone view.
        # Reserve one region without giving its retrieval score pose authority.
        seeds.append(newest["candidates"][0]["eye"])
        if limit == 1:
            return seeds
    if groups[0]["distinctDirections"] >= 3:
        groups = [group for group in groups if group["distinctDirections"] >= 2]
    for rank in range(max((len(g["candidates"]) for g in groups), default=0)):
        for group in groups:
            if rank >= len(group["candidates"]):
                continue
            eye = group["candidates"][rank]["eye"]
            if any(
                np.linalg.norm(np.subtract(eye[:2], old[:2])) < 45 and abs(eye[2] - old[2]) < 5
                for old in seeds
            ):
                continue
            seeds.append(eye)
            if len(seeds) == limit:
                return seeds
    return seeds


def build(args):
    if not 4 <= args.spacing <= 512:
        raise ValueError("invalid survey spacing")
    focal = getattr(args, "focal_at_640", None)
    if focal is not None and (not math.isfinite(focal) or not 80 <= focal <= 1200):
        raise ValueError("invalid survey lens")
    road = RoadMap(args.planner)
    surface = getattr(args, "surface", "drive")
    face_folder = getattr(args, "face_folder", None) or args.folder
    with np.load(face_folder / f"{surface}-faces.npz", allow_pickle=False) as archive:
        if str(archive["geometry"]) != road.meta["geometrySha256"]:
            raise ValueError("road source mismatch")
        faces = archive["faces"]
        seeds = []
        if args.candidates:
            search = json.loads(args.candidates.read_bytes())
            if search["revision"] != road.meta["placementRevision"]:
                raise ValueError("search candidates belong to a different map")
            if not (1 <= args.regions <= 12 and 8 <= args.radius <= 256):
                raise ValueError("invalid candidate search area")
            offset = getattr(args, "region_offset", 0)
            if not 0 <= offset <= 9:
                raise ValueError("invalid region offset")
            seeds = candidate_regions(
                search, offset + args.regions,
                prefer_recent=surface == "walk" and getattr(args, "focus_seeds", False),
            )[offset:]
            if not seeds:
                raise ValueError("no world search candidates")
            nearby = []
            for start in range(0, len(faces), 32768):
                part = faces[start : start + 32768]
                # The exported face buffer is zero-padded after the final vertex.
                centers = part["xyz"][:, :, :2].sum(1) / part["vertices"][:, None]
                eligible = np.zeros(len(part), dtype=bool)
                for eye in seeds:
                    eligible |= np.sum((centers - eye[:2]) ** 2, axis=1) <= args.radius**2
                if eligible.any():
                    nearby.append(part[eligible])
            faces = np.concatenate(nearby) if nearby else faces[:0]
        limit = getattr(args, "max_sites", None)
        sites, effective_spacing = budgeted_sites(faces, args.spacing, limit)
        if seeds and limit and getattr(args, "focus_seeds", False):
            sites = focused_sites(faces, seeds, sites, limit)
        if not sites:
            raise ValueError("no road surfaces in the search area")
    cfg = (args.folder / "journey/route.json").read_bytes()
    if json.loads(cfg)["revision"] != road.meta["placementRevision"]:
        raise ValueError("scene revision mismatch")
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    capture = CAPTURE
    pitch = None
    if surface == "walk" and args.candidates:
        estimates = [p for p in search.get("framePitchRadians", [])
                     if isinstance(p, (int, float)) and math.isfinite(p) and abs(p) <= .70]
        if len(estimates) >= 2 and max(estimates) - min(estimates) <= .15:
            pitch = float(np.median(estimates))
            capture = capture.replace("i*Math.PI/4,-.015", f"i*Math.PI/4,{pitch:.8f}")
    if focal is not None:
        capture = capture.replace("({width,height})", "({width,height,focal})").replace(
            "world.size(width,height);",
            "world.size(width,height);world.camera.fov=360/Math.PI*Math.atan(180/focal);"
            "world.camera.updateProjectionMatrix();",
        )
    manifest = dict(
        revision=road.meta["placementRevision"],
        geometry=road.meta["geometrySha256"],
        spacing=effective_spacing,
        directions=8,
        width=256,
        height=144,
        eyes=sites,
        renderer=hashlib.sha256(capture.encode()).hexdigest(),
    )
    if surface == "walk":
        manifest["surface"] = surface
    if focal is not None:
        manifest["focalAt640"] = focal
    if pitch is not None:
        manifest["pitchRadians"] = pitch
    if seeds and limit and getattr(args, "focus_seeds", False):
        manifest["candidateSeparation"] = 5.0
    if args.candidates:
        manifest["parentSearch"] = hashlib.sha256(args.candidates.read_bytes()).hexdigest()
        manifest["candidateRadius"] = args.radius
        manifest["regionBudget"] = args.regions
    metadata = output / "survey.json"
    if metadata.exists() and json.loads(metadata.read_bytes()) != manifest:
        raise ValueError("output already contains a different survey")
    metadata.write_text(json.dumps(manifest), encoding="utf8")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--enable-gpu", "--use-angle=d3d11"])
        page = browser.new_page()
        page.route(
            "**/world-search-gallery",
            lambda route: route.fulfill(
                content_type="text/html",
                body='<canvas></canvas><script type="importmap">{"imports":{"three":"/detail/js/three.module.js"}}</script>',
            ),
        )
        page.route(
            "**/journey/route.json",
            lambda route: route.fulfill(content_type="application/json", body=cfg),
        )
        page.goto(road.base + "/world-search-gallery")
        lens = page.evaluate(capture, dict(width=manifest["width"], height=manifest["height"], focal=focal))
        print("Sites", len(sites), "lens", lens, flush=True)
        order = spatial_render_order(sites) if manifest.get("candidateSeparation") else range(len(sites))
        for done, i in enumerate(order, start=1):
            eye = sites[i]
            dst = output / f"{i:05}.jpg"
            if dst.is_file():
                existing = cv2.imread(str(dst), cv2.IMREAD_REDUCED_GRAYSCALE_4)
                if existing is not None and existing.shape == (72, 256):
                    continue
            data = base64.b64decode(page.evaluate("eye=>searchViews(eye)", eye), validate=True)
            im = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
            if im is None or im.shape != (288, 1024):
                raise ValueError("incomplete panorama")
            tmp = dst.with_suffix(".partial")
            tmp.write_bytes(data)
            tmp.replace(dst)
            if done % 100 == 0:
                print(done, "/", len(sites), flush=True)
        browser.close()
    print("Complete", len(sites) * 8, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--surface", choices=("drive", "walk"), default="drive")
    parser.add_argument("--face-folder", type=Path, help="Published surface pack for the same map")
    parser.add_argument("--spacing", type=int, default=128)
    parser.add_argument("--planner", default="http://127.0.0.1:8817")
    parser.add_argument(
        "--candidates", type=Path, help="refine automatically retrieved world areas"
    )
    parser.add_argument("--regions", type=int, default=3)
    parser.add_argument("--region-offset", type=int, default=0)
    parser.add_argument("--focus-seeds", action="store_true")
    parser.add_argument("--radius", type=float, default=105)
    parser.add_argument("--max-sites", type=int, help="Coarsen the grid to fit a bounded visual search")
    parser.add_argument("--focal-at-640", type=float, help="Use the calibrated stream lens for refinement")
    build(parser.parse_args())

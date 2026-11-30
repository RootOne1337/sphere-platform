"""Generate bounded camera hypotheses from matched source textures and map meshes."""

import gzip
import json
import math
import sqlite3
from collections import defaultdict
from contextlib import closing

import cv2
import numpy as np
from scipy.spatial.transform import Rotation

from scripts.pilot.world_map_lab.destination_detail import mesh_primitives


def lift_material_points(vertices, uvs, triangles, observations):
    corners = uvs[triangles].astype(np.float64)
    corner = corners[:, 0]
    first, second = corners[:, 1] - corner, corners[:, 2] - corner
    determinant = first[:, 0] * second[:, 1] - first[:, 1] * second[:, 0]
    normal = np.abs(determinant) > 1e-10
    choices = []
    for point in observations:
        delta = point - corner
        a, b = np.full(len(corners), -1.0), np.full(len(corners), -1.0)
        a[normal] = (delta[:, 0] * second[:, 1] - delta[:, 1] * second[:, 0])[normal] / determinant[normal]
        b[normal] = (first[:, 0] * delta[:, 1] - first[:, 1] * delta[:, 0])[normal] / determinant[normal]
        matches = np.flatnonzero((a >= -0.003) & (b >= -0.003) & (a + b <= 1.003))
        weights = np.column_stack((1 - a[matches] - b[matches], a[matches], b[matches]))
        points = np.sum(vertices[triangles[matches]] * weights[..., None], axis=1)
        choices.append(np.unique(points.round(3), axis=0)[:16])
    return choices


def local_pose(part, material, size, focal):
    vertices, uvs, triangles, _ = part
    scale = np.array([640, 360]) / size
    pixels = ((np.asarray(material["pixels"]) + 0.5) * scale - 0.5).astype(np.float32)
    uv = np.asarray(material["uv"])
    camera = np.float64([[focal, 0, 319.5], [0, focal, 179.5], [0, 0, 1]])
    rng = np.random.default_rng(853)
    best = None
    for v in (uv[:, 1], 1 - uv[:, 1], -uv[:, 1], uv[:, 1] - 1):
        choices = lift_material_points(vertices, uvs, triangles, np.column_stack((uv[:, 0], v)))
        keep = [i for i, points in enumerate(choices) if len(points)]
        if len(keep) < 7:
            continue
        image = pixels[keep]
        for _ in range(28):
            points = np.stack([choices[i][rng.integers(len(choices[i]))] for i in keep])
            ok, rotation, shift, idx = cv2.solvePnPRansac(
                points, image, camera, None, iterationsCount=100,
                reprojectionError=2.0, flags=cv2.SOLVEPNP_AP3P,
            )
            if not ok or idx is None or len(idx) < max(6, math.ceil(0.55 * len(image))):
                continue
            matrix = cv2.Rodrigues(rotation)[0]
            eye = -matrix.T @ shift[:, 0]
            if matrix[1, 2] > -0.85 or not 2 <= math.hypot(*eye[:2]) <= 48 or abs(eye[2]) > 5.5:
                continue
            proj = cv2.projectPoints(points[idx.ravel()], rotation, shift, camera, None)[0][:, 0]
            error = float(np.median(np.linalg.norm(proj - image[idx.ravel()], axis=1)))
            score = (len(idx), -error)
            if best is None or score > best[0]:
                selected = idx.ravel()
                best = score, eye, matrix[2], points[selected], image[selected]
    return None if best is None else best[1:]


def material_camera_hints(index, scene, cues, focal):
    manifest = json.loads((index / "manifest.json").read_bytes())
    if cues["revision"] != manifest["revision"]:
        raise ValueError("material observations and index use different map revisions")
    models = defaultdict(list)
    for model, materials in manifest["modelMaterials"].items():
        for key in materials:
            models[key].append(int(model))
    groups = []
    uri = scene.resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        revision = json.loads(db.execute("select value from meta").fetchone()[0])["revision"]
        if revision != cues["revision"]:
            raise ValueError("material observations and source mesh use different map revisions")
        for i, frame in enumerate(cues["frames"]):
            proposals = []
            materials = sorted(frame["materials"].items(), key=lambda entry: -entry[1]["inliers"])
            for key, match in materials:
                ids = models[int(key)]
                if match["inliers"] < 8 or len(ids) != 1:
                    continue
                model = ids[0]
                instances = db.execute(
                    "select x,y,z,qx,qy,qz,qw from instance where model=? order by id limit 9", (model,),
                ).fetchall()
                if not 1 <= len(instances) <= 8:
                    continue
                blob = db.execute("select glb from model where id=?", (model,)).fetchone()[0]
                part = next(
                    (part for part in mesh_primitives(gzip.decompress(blob))
                     if part[3] == manifest["textures"][int(key)]),
                    None,
                )
                if part is None:
                    continue
                fit = local_pose(part, match, frame["imageSize"], focal)
                if fit is None:
                    continue
                for instance in instances:
                    rotation = Rotation.from_quat(instance[3:])
                    eye = rotation.apply(fit[0]) + instance[:3]
                    direction = rotation.apply(fit[1])
                    yaw = math.atan2(direction[1], direction[0])
                    pitch = math.atan2(direction[2], math.hypot(*direction[:2]))
                    forward = np.array([math.cos(yaw), math.sin(yaw)])
                    side = np.array([-forward[1], forward[0]])
                    hint = [*eye.tolist(), yaw, pitch]
                    landmarks = rotation.apply(fit[2]) + instance[:3]
                    for offset in (0, -4.5, 4.5):
                        look = 18 * forward - offset * side
                        xyz = [*(eye[:2] + offset * side).tolist(), float(eye[2])]
                        proposals.append(dict(
                            eye=xyz, yaw=math.atan2(look[1], look[0]), pitch=pitch,
                            materialCameraHint=hint, materialWorld=landmarks.tolist(),
                            materialPixels=fit[3].tolist(),
                        ))
                break
            if proposals:
                groups.append(dict(
                    frames=[i], relativeYaw={str(i): 0},
                    candidates=[dict(site=j, **p) for j, p in enumerate(proposals)],
                ))
    return dict(
        focalAt640=focal, revision=cues["revision"],
        frameDigests=[f["sha256"] for f in cues["frames"]], results=groups,
    )

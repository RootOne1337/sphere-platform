"""Synthetic collision fixtures. Tests never need client files, images or a device."""

from __future__ import annotations

import json
import math
import struct
from zipfile import ZipFile

import numpy as np
import pytest

from scripts.pilot.black_russia_interior import Walker, digitize, support_heights
from scripts.pilot.black_russia_interior_atlas import (
    ROOMS,
    Site,
    _legend_point,
    bedside_stops,
    load_bundle,
    main,
    plan_segments,
    transitions,
)
from scripts.pilot.black_russia_interior_geometry import (
    Collision,
    Placement,
    placements,
    read_collision,
    read_scene,
)


def record():
    # A complete small CED2, including one face group between vertices and faces.
    raw = bytearray(120)
    raw[:4], raw[8:12], raw[28:32] = b"CLST", b"tile", b"CED2"
    struct.pack_into("<10f", raw, 32, 0, 0, 0, 10, -4, -4, -4, 4, 4, 4)
    raw.extend(struct.pack("<4f4x", 0, 1, 2, 0.5))
    raw.extend(struct.pack("<6f4x", -3, -3, -1, 3, 3, 0))
    raw.extend(struct.pack("<9h2x", 0, 0, 0, 0, 128, 0, 128, 0, 64))
    raw.extend(bytes(28) + struct.pack("<I", 1))
    faces = len(raw) - 4
    raw.extend(struct.pack("<3H2x", 0, 1, 2))
    struct.pack_into("<4H10I", raw, 72, 1, 1, 1, 0, 10, 116, 136, 0, 164, faces, 0, 0, 0, 0)
    struct.pack_into("<I", raw, 4, len(raw) - 8)
    return bytes(raw)


def piece(name="floor", *, boxes=(), triangles=(), spheres=(), z=0.0, area=1, quat=(0, 0, 0, 1)):
    place = Placement(name, area, (0, 0, z), quat)
    model = Collision(
        name,
        np.array(boxes, float).reshape(-1, 2, 3),
        np.array(spheres, float).reshape(-1, 4),
        np.array(triangles, float).reshape(-1, 3, 3),
    )
    return place, model


SLAB = ((0, 0, -0.10), (10, 8, 0))
WINDOW = ((0, 0, -0.2), (10, 8, 0.4))
WALK = Walker(cell=0.2, radius=0.3)


def test_exact_support_ramp_position_and_overlapping_levels():
    slope = piece(
        "ramp",
        triangles=[[(0, 0, 0), (0, 4, 0), (4, 0, 2)]],
        z=8,
        quat=(0, 0, math.sqrt(0.5), math.sqrt(0.5)),
    )
    flat = piece("floor", boxes=[((0, -4, 0), (4, 0, 1))])
    hits = support_heights([slope, flat], (1, -1.7))
    assert hits[0][1] == "ramp" and hits[0][0] == pytest.approx(8.85)
    assert hits[1] == (1, "floor")
    assert support_heights([slope, flat], (-3, -8)) == []
    with pytest.raises(ValueError):
        support_heights([slope, flat], (0, float("nan")))


def test_missing_support_cannot_be_bridged_by_the_clearance_score():
    islands = [((0, 0, -0.2), (4.5, 8, 0)), ((5.5, 0, -0.2), (10, 8, 0))]
    nav = digitize([piece(boxes=islands)], WINDOW, WALK)
    with pytest.raises(ValueError, match="Disconnected"):
        nav.route((2, 4, 0), (8, 4, 0))
    with pytest.raises(ValueError, match="Insufficient"):
        nav.route((0.5, 0.5, 0), (2, 2, 0), min_clearance=0.8)


def test_cli_round_trip_validation(tmp_path, monkeypatch):
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    (legacy / "tile.cls").write_bytes(record())
    archive = tmp_path / "geometry.zip"
    with ZipFile(archive, "w") as dst:
        dst.writestr("tile.cls", record())
    (tmp_path / "tiny.ipl").write_text("inst\n1,tile,1, 0,0,0,0,0,0,1,-1\nend\n")
    monkeypatch.setitem(ROOMS, "tiny", Site("tiny.ipl", ((-4, -4, -1), (4, 4, 0.2)), 1))
    monkeypatch.setattr(
        "sys.argv",
        [
            "atlas",
            "tiny",
            "--collision",
            str(archive),
            "--maps",
            str(tmp_path),
            "--reference",
            str(legacy),
            "--out",
            str(tmp_path),
        ],
    )
    main()
    nav, report = load_bundle(tmp_path / "tiny")
    assert report["reference_bytes_checked"]
    assert report["triangles"] == report["boxes"] == report["spheres"] == 1
    assert len(nav.route((-1, -1, 0), (2, -1, 0))) > 2
    report["site"] = "stale"
    (tmp_path / "tiny.json").write_text(json.dumps(report))
    with pytest.raises(ValueError, match="Mismatched"):
        load_bundle(tmp_path / "tiny")


def test_packed_collision_spheres_boxes_groups_and_winding():
    model = read_collision(record())
    assert model.name == "tile"
    np.testing.assert_allclose(model.spheres, [[0, 1, 2, 0.5]])
    np.testing.assert_allclose(model.boxes, [[[-3, -3, -1], [3, 3, 0]]])
    np.testing.assert_allclose(model.triangles, [[[0, 0, 0], [0, 1, 0], [1, 0, 0.5]]])


@pytest.mark.parametrize(
    "offset,broken",
    [
        (0, b"CLSG"),
        (4, b"\x00" * 4),
        (28, b"COL2"),
        (84, b"\0" * 4),
        (104, b"\xff" * 4),
        (120, struct.pack("<f", float("nan"))),
        (140, struct.pack("<f", 25)),
        (-8, struct.pack("<H", 3)),
    ],
)
def test_bad_structure_refused(offset, broken):
    raw = bytearray(record())
    raw[offset : offset + len(broken)] = broken
    with pytest.raises(ValueError):
        read_collision(bytes(raw))


def test_ipl_keeps_real_rotation_and_excludes_lods_before_area_filter(tmp_path):
    source = tmp_path / "room.ipl"
    source.write_text(
        "inst\n# inactive\n1, outside, 0, 0,0,0,0,0,0,1,-1\n"
        "2, tile, 1, 100,110,200,0,0,0.707107,0.707107,2 // coarse model\n"
        "3, proxy, 1, 0,0,0,0,0,0,1,-1\nend\n",
        encoding="utf-8",
    )
    assert [p.model for p in placements(source, 0)] == ["outside"]
    (p,) = placements(source)
    assert p.model == "tile" and p.xyz == (100, 110, 200)
    np.testing.assert_allclose([1, 0, 0] @ p.axes(), [0, -1, 0], atol=1e-6)
    with pytest.raises(ValueError, match="upright"):
        piece(quat=(1, 0, 0, 0))[0].axes()
    source.write_text("inst\n1, tile, 1, 0,0,0,0,0,0,1,7\nend\n")
    with pytest.raises(ValueError):
        placements(source)


def test_zip_matching_reference_and_ambiguity(tmp_path):
    archive = tmp_path / "sample.bpc"
    ref = tmp_path / "legacy"
    (ref / "set").mkdir(parents=True)
    file = ref / "set" / "tile.cls"
    file.write_bytes(record())
    with ZipFile(archive, "w") as dst:
        dst.writestr("set/tile.cls", record())
        dst.writestr("ignored.txt", "ignored")
    p = piece("TILE")[0]
    scene, sig = read_scene(archive, [p], ref)
    assert len(scene) == 1 and len(sig) == 64
    _, changed = read_scene(archive, [piece("TILE", z=1)[0]], ref)
    assert sig != changed
    file.write_bytes(bytes(len(record())))
    with pytest.raises(ValueError, match="differs"):
        read_scene(archive, [p], ref)
    with pytest.raises(ValueError, match="Missing"):
        read_scene(archive, [piece("missing")[0]])
    with ZipFile(archive, "a") as dst:
        dst.writestr("also/tile.cls", record())
    with pytest.raises(ValueError, match="ambiguous"):
        read_scene(archive, [p])


def test_layer_separation_ceiling_sphere_and_footprint():
    slab = piece(boxes=[SLAB])
    roof = piece(boxes=[SLAB], z=3)
    obstructions = piece(boxes=[((3, 1.6, 1.3), (4, 6.4, 1.6))], spheres=[(7, 4, 1, 0.6)])
    nav = digitize([slab, roof, obstructions], ((0, 0, -0.1), (10, 8, 3.2)), WALK)
    assert len(np.unique(nav.components())) == 2
    with pytest.raises(ValueError, match="Disconnected"):
        nav.route((2, 2, 0), (2, 2, 3))
    with pytest.raises(ValueError):
        nav.nearest((2, 2))
    for blocked in [(3.5, 4, 0), (7, 4, 0), (0.1, 2, 0)]:
        with pytest.raises(ValueError):
            nav.nearest(blocked)
    path = nav.route((1, 4, 0), (9, 4, 0))
    assert np.all(path[:, 2] == 0)
    assert np.linalg.norm(path[:, :2] - [7, 4], axis=1).min() > 0.85
    assert np.ptp(path[:, 1]) > 2.5
    assert np.allclose(nav.route((1, 4, 3), (9, 4, 3))[:, 2], 3)


def test_vertical_face_cuts_all_cross_floor_links():
    # Zero area in XY, not aligned with cell centres.
    wall = [[(4.97, 0, 0), (4.97, 8, 0), (4.97, 8, 2)], [(4.97, 0, 0), (4.97, 8, 2), (4.97, 0, 2)]]
    nav = digitize([piece(boxes=[SLAB], triangles=wall)], WINDOW, WALK)
    with pytest.raises(ValueError, match="Disconnected"):
        nav.route((2, 4, 0), (8, 4, 0))
    for j, k in enumerate((2, 3, 0, 1, 6, 7, 4, 5)):
        links = nav.links[:, j]
        starts = np.flatnonzero(links >= 0)
        np.testing.assert_array_equal(nav.links[links[starts], k], starts)


def test_sloping_triangles_link_levels_and_do_not_create_a_ceiling_floor():
    ramp = [[(2, 0, 0), (2, 8, 0), (8, 8, 2)], [(2, 0, 0), (8, 8, 2), (8, 0, 2)]]
    ledges = [((0, 0, -0.1), (2, 8, 0)), ((8, 0, 1.9), (10, 8, 2))]
    window = ((0, 0, -0.2), (10, 8, 2.1))
    nav = digitize([piece(boxes=ledges, triangles=ramp)], window, WALK)
    path = nav.route((1, 4, 0), (9, 4, 2))
    assert np.max(np.abs(np.diff(path[:, 2]))) < 0.1
    assert np.allclose(path[len(path) // 2, 2], 1, atol=0.05)
    with pytest.raises(ValueError, match="Disconnected"):
        digitize([piece(boxes=ledges, triangles=np.array(ramp)[:, ::-1])], window, WALK).route(
            (1, 4, 0), (9, 4, 2)
        )
    with pytest.raises(ValueError, match="Disconnected"):
        digitize([piece(boxes=ledges, triangles=ramp)], window, Walker(slope=10)).route(
            (1, 4, 0), (9, 4, 2)
        )


def test_repeated_door_approach_is_never_an_open_walk():
    wall = [SLAB, ((4.95, 0, 0), (5.05, 3.4, 2.5)), ((4.95, 4.6, 0), (5.05, 8, 2.5))]
    leaf = piece("SM_L_Door_A", boxes=[((4.96, 3.4, 0.01), (5.04, 4.6, 2.1))])
    scene = [piece(boxes=wall), leaf]
    nav = digitize(scene, WINDOW, WALK)
    doors = transitions(scene, nav)
    assert len(doors) == 1
    start, end = (1, 4, 0), (9, 4, 0)
    with pytest.raises(ValueError, match="Disconnected"):
        nav.route(start, end)
    with pytest.raises(ValueError, match="No matching"):
        plan_segments(nav, start, end, [])
    for a, b in [(start, end), (end, start)]:
        first, last = plan_segments(nav, a, b, doors)
        assert first["inspect_door"] == 0 and "inspect_door" not in last
        assert np.array_equal(last["walk"][0], first["reacquire"])
        assert math.dist(first["walk"][-1], last["walk"][0]) > 1.5


def test_bed_candidate_is_in_aisle_not_on_top():
    bed = ((7, 4, 0), (8.21, 6.01, 0.58))
    scene = [piece(boxes=[SLAB]), piece("SM_L_Room_A", boxes=[bed])]
    nav = digitize(scene, WINDOW, WALK)
    (spot,) = bedside_stops(scene, nav)
    pos = nav.xyz[spot["stop"]]
    np.testing.assert_allclose(pos, [6.355, 5.005, 0], atol=0.11)
    assert spot["center"][0] > pos[0]


def test_empty_huge_and_mixed_areas_fail_closed():
    with pytest.raises(ValueError, match="single|one placement"):
        digitize([piece(), piece(area=0)], WINDOW)
    with pytest.raises(ValueError, match="smaller window"):
        digitize([piece()], ((0, 0, 0), (1000, 1000, 2)))
    with pytest.raises(ValueError, match="No supported"):
        digitize([piece()], WINDOW)
    with pytest.raises(ValueError):
        Walker(cell=0)
    with pytest.raises(ValueError):
        Walker(height=float("nan"))


def test_map_marker_is_unique_and_category_checked(tmp_path):
    f = tmp_path / "map.zip"
    item = {"uid": 2, "legendId": 2, "coords": [10, 20, 5]}
    with ZipFile(f, "w") as dst:
        dst.writestr("map-legend.json", json.dumps({"objects": [item]}))
    np.testing.assert_array_equal(_legend_point(f, 2, 2), [10, 20, 5])
    with pytest.raises(ValueError):
        _legend_point(f, 2, 3)
    with ZipFile(f, "w") as dst:
        dst.writestr("map-legend.json", json.dumps({"objects": [item, item]}))
    with pytest.raises(ValueError):
        _legend_point(f, 2, 2)

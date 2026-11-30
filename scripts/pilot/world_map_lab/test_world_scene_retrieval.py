import json
import math
import threading
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from scripts.pilot.world_map_lab import world_scene_acquisition as acquisition
from scripts.pilot.world_map_lab.render_world_search_views import (
    budgeted_sites, candidate_regions, focused_sites, select_sites, spatial_render_order,
)
from scripts.pilot.world_map_lab.verify_world_scene_candidates import (
    consistent_views,
    consistent_with_material_hint,
    geometric_consensus,
    latest_confirmed_view,
    match_reference_views,
    write_tracking_atlas,
)
from scripts.pilot.world_map_lab.verify_world_scene_sparse import confirm_pair, independent_pair
from scripts.pilot.world_map_lab.world_material_pose import lift_material_points
from scripts.pilot.world_map_lab.world_scene_acquisition import (
    WorldAcquisition,
    material_regions,
    material_render_hypotheses,
    same_view,
    walking_material_hints,
)
from scripts.pilot.world_map_lab.world_scene_retrieval import infer_rotations


def test_independent_pair_needs_two_views_of_the_same_site_from_different_directions():
    first = dict(site=0, frame=0, pose=dict(eye=[2, 3, 4], heading=0.1, supports=58))
    second = dict(site=0, frame=1, pose=dict(eye=[2.1, 3.2, 4], heading=-1.2, supports=52))
    assert list(independent_pair([first, second])) == [first["pose"], second["pose"]]
    assert not list(independent_pair([first, {**second, "site": 1}]))
    assert not list(independent_pair([first, {**second, "frame": 0}]))
    assert not list(independent_pair([first, {**second, "pose": {**second["pose"], "heading": 0.12}}]))
    assert not list(independent_pair([first, {**second, "pose": {**second["pose"], "eye": [6, 3, 4]}}]))


def test_a_copied_scene_needs_independent_context_from_the_other_frame():
    first = dict(site=0, frame=0, pose=dict(eye=[2, 3, 4], heading=0.1, supports=58))
    second = dict(site=0, frame=1, pose=dict(eye=[2.1, 3.2, 4], heading=-1.2, supports=52),
                  ambiguousCopy=[220., 0., 6.])
    assert list(confirm_pair([first, second], independent=True)) == [first["pose"], second["pose"]]
    assert not list(confirm_pair([{**first, "ambiguousCopy": [220., 0., 6.]}, second], independent=True))
    assert not list(confirm_pair([{**first, "pose": {**first["pose"], "eye": [220., 0., 6.]}}, second],
                                 independent=True))


def test_stationary_pair_requires_strong_unaliased_geometry_in_each_image():
    first = dict(site=0, frame=0, delta=0., pose=dict(eye=[2., 3., 4.], heading=0.1, supports=240))
    second = dict(site=0, frame=1, delta=.02, pose=dict(eye=[2.02, 3.02, 4.], heading=.11, supports=210))
    assert list(confirm_pair([first, second], independent=False)) == [first["pose"], second["pose"]]
    assert not list(confirm_pair([first, {**second, "pose": {**second["pose"], "supports": 35}}], independent=False))
    assert not list(confirm_pair([first, {**second, "ambiguousCopy": [140, 0, 4]}], independent=False))


def test_two_walk_images_cannot_repeat_the_same_frame(tmp_path):
    first, second = tmp_path / "one.jpg", tmp_path / "two.jpg"
    for image in (first, second):
        image.write_bytes(b"same frame")
    result = acquisition.acquire({}, [first, second], tmp_path / "search", None, None,
                                 walk_folder=tmp_path)
    assert result["reason"] == "duplicate_views" and result["pose"] is None



def test_resident_scene_search_drops_cancelled_result_and_keeps_encoder(monkeypatch, tmp_path):
    from scripts.pilot.world_map_lab import world_scene_retrieval

    cancelled = threading.Event()
    search = acquisition.ResidentSceneSearch.__new__(acquisition.ResidentSceneSearch)
    encoder = search.encoder = object()

    def cancel_during_search(args, active_encoder, *, check_cancelled):
        assert active_encoder is encoder
        cancelled.set()
        check_cancelled()

    monkeypatch.setattr(world_scene_retrieval, "retrieve", cancel_during_search)
    result = tmp_path / "candidates.json"
    with pytest.raises(acquisition.SearchCancelled):
        search.run(tmp_path, "search", tmp_path/"index.npy", result, [], 201,
                   calibrated=True, cancelled=cancelled)
    assert search.encoder is encoder and not result.exists()


def test_resident_scene_search_falls_back_after_device_loss(monkeypatch, tmp_path):
    from scripts.pilot.world_map_lab import world_scene_retrieval

    search = acquisition.ResidentSceneSearch.__new__(acquisition.ResidentSceneSearch)
    search.encoder = object()

    def lose_gpu(*args, **kwargs):
        raise RuntimeError("device unavailable")

    monkeypatch.setattr(world_scene_retrieval, "retrieve", lose_gpu)
    assert not search.run(tmp_path, "search", tmp_path/"index.npy", tmp_path/"out.json", [],
                          201, calibrated=True)
    assert search.encoder is None


def test_matching_prefetch_keeps_correspondences_on_their_own_frame():
    events = []

    class Matcher:
        status = "ready"

        def submit(self, query, refs):
            frame, rgb, pixels = refs[0]
            self.reply = {0: (query, [rgb, pixels])}
            self.status = "matching"
            events.append(("submit", frame))
            return True

        def poll(self):
            self.status = "ready"
            return self.reply

    def observations():
        for frame in (1, 3):
            events.append(("render", frame))
            yield frame, 0.1, 0.2, f"rgb{frame}", f"pixels{frame}", f"world{frame}"

    matches = match_reference_views(Matcher(), [0, 10, 20, 30], observations())
    assert next(matches) == (1, 0.1, 0.2, "pixels1", "world1", 10, ["rgb1", "pixels1"])
    assert events == [("render", 1), ("submit", 1), ("render", 3)]
    assert next(matches) == (3, 0.1, 0.2, "pixels3", "world3", 30, ["rgb3", "pixels3"])
    assert not list(matches)


@pytest.mark.parametrize(("phase", "foreground"), [
    ("global_search", "collecting_views"), ("verifying_geometry", "verifying_geometry"),
    ("tracking", "collecting_views"),
])
def test_camera_pauses_during_geometry_but_can_collect_during_retrieval(phase, foreground):
    search = WorldAcquisition.__new__(WorldAcquisition)
    search.lock = threading.Lock()
    search.phase = phase
    search.bank = object()
    search.collecting_walk = False
    search.samples = []
    search.in_flight = []
    search.busy = phase != "tracking"
    search.last_batch = None

    assert search.status()["phase"] == phase
    awaiting = search.status(seeking_view=True)
    assert awaiting["phase"] == foreground
    assert awaiting["computePhase"] == phase
    assert awaiting["tracking"]
    assert awaiting["acceptingViews"] == (foreground == "collecting_views")
    search.in_flight = [None] * 4
    assert search.status(seeking_view=True)["phase"] == phase
    search.collecting_walk = True
    assert search.status(seeking_view=True)["phase"] == ("collecting_views" if phase == "global_search" else phase)
    search.busy = True
    search.samples = [None] * 8
    queued = search.status(seeking_view=True)
    assert not queued["acceptingViews"]
    assert queued["inFlightViews"] == 4 and queued["samples"] == 8
    search.samples = [None] * 10
    assert search.status(seeking_view=True)["phase"] == phase


def test_survey_selects_real_road_faces_on_both_decks():
    faces = np.zeros(3, dtype=[("vertices", "i4"), ("xyz", "f4", (6, 3))])
    for f, (x, z) in zip(faces, [(2, 0), (35, 0), (35, 8)], strict=True):
        f["vertices"] = 3
        f["xyz"][:3] = [[x, 30, z], [x + 2, 30, z], [x + 1, 33, z]]
        f["xyz"][3:] = 1000
    assert select_sites(faces, 64) == [[36, 31, 1.45], [36, 31, 9.45]]


def test_budgeted_refinement_keeps_distinct_decks():
    faces = np.zeros(160, dtype=[("vertices", "i4"), ("xyz", "f4", (3, 3))])
    faces["vertices"] = 3
    for i, face in enumerate(faces):
        x = (i // 2) * 10
        z = i % 2 * 8
        face["xyz"] = [[x, 0, z], [x + 2, 0, z], [x + 1, 3, z]]
    sites, spacing = budgeted_sites(faces, 10, 32)
    assert len(sites) <= 32 and spacing > 10
    assert {site[2] for site in sites} == {1.45, 9.45}
    assert budgeted_sites(faces, 10, None) == (select_sites(faces, 10), 10)


def test_focused_refinement_keeps_walkable_anchors_near_each_ranked_area():
    centers = [(x, y) for x in range(0, 201, 7) for y in range(-35, 36, 7)]
    faces = np.zeros(len(centers), dtype=[("vertices", "i4"), ("xyz", "f4", (4, 3))])
    for face, (x, y) in zip(faces, centers, strict=True):
        face["vertices"] = 3
        face["xyz"] = [[x, y, 0], [x + 2, y, 0], [x + 1, y + 3, 0], [9999, 0, 0]]
    outer, _ = budgeted_sites(faces, 12, 32)
    seeds = [[22, 1, 1.45], [176, 1, 1.45]]
    result = focused_sites(faces, seeds, outer, 32)
    assert len(result) == 32
    assert all(math.dist(a, b) >= 5 for i, a in enumerate(result) for b in result[i + 1:])
    for seed in seeds:
        assert sum(math.dist(p, seed) < 19 for p in result) >= 5
        assert min(math.dist(p, seed) for p in result) < 2


def test_panorama_render_order_reuses_loaded_neighborhood_without_renumbering_views():
    sites = [[0, 0], [600, 0], [2, 0], [610, 0], [1300, 0], [20, 0]]
    assert list(spatial_render_order(sites)) == [0, 2, 5, 1, 3, 4]
    assert list(spatial_render_order([])) == []


def test_camera_sweep_recovers_lens_and_relative_bearing_without_a_world_position():
    rng = np.random.default_rng(603)
    im = rng.integers(0, 255, (360, 640), dtype=np.uint8)
    im = cv2.cvtColor(cv2.GaussianBlur(im, (3, 3), 0.7), cv2.COLOR_GRAY2BGR)
    intrinsic = np.array([[204, 0, 319.5], [0, 204, 179.5], [0, 0, 1.0]])
    views = []
    for angle in (0, 0.28, 0.52):
        c, s = math.cos(angle), math.sin(angle)
        rotation = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
        views.append(
            cv2.warpPerspective(im, intrinsic @ rotation @ np.linalg.inv(intrinsic), (640, 360))
        )
    groups, focal = infer_rotations(views)
    assert focal == pytest.approx(204, abs=8)
    assert len(groups) == 1 and groups[0][2] == pytest.approx(0.52, abs=0.025)
    groups, focal = infer_rotations(views, calibrated_focal=204.0)
    assert focal == 204.0
    assert len(groups) == 1 and groups[0][2] == pytest.approx(0.52, abs=0.025)


def test_parked_stream_needs_independent_source_baselines_and_agreement():
    a = dict(
        frame=0,
        delta=0,
        site=7,
        sourceEye=[1, 2, 3],
        pose=dict(eye=[4, 5, 6], supports=100, heading=0.2),
    )
    b = dict(a, site=8, sourceEye=[12, 2, 3])
    assert consistent_views([a, b]) == [a["pose"], b["pose"]]
    assert not consistent_views([a, dict(b, sourceEye=[3, 2, 3])])
    assert not consistent_views([a, dict(b, pose=dict(b["pose"], eye=[5, 5, 6]))])
    assert not consistent_views([a, dict(b, pose=dict(b["pose"], supports=38))])


def test_material_hints_lift_source_triangles_and_filter_implausible_matches():
    vertices = np.array([[8, 0, 0], [8, 2, 0], [8, 0, 2]], dtype=float)
    uv = np.array([[0, 0], [1, 0], [0, 1]], dtype=float)
    xyz, outside = lift_material_points(vertices, uv, np.array([[0, 1, 2]]), [[0.2, 0.3], [1, 1]])
    np.testing.assert_allclose(xyz, [[8, 0.4, 0.6]])
    assert not len(outside)
    points = np.array([[12, 0, 1], [20, 0, 1], [-12, 0, 1]])
    pixels = [[319.5, 179.5], [520, 330], [319.5, 179.5]]
    assert consistent_with_material_hint(points, pixels, [0, 0, 1, 0, 0], 340).tolist() == [True, False, False]


def test_handoff_uses_latest_agreed_view_even_when_the_first_has_more_matches():
    a = dict(frame=0, delta=0, pose=dict(eye=[4, 5, 6], heading=0.2, supports=100))
    b = dict(frame=3, delta=0.8, pose=dict(eye=[4, 5, 6], heading=1.0, supports=42))
    outlier = dict(frame=4, delta=0.5, pose=dict(eye=[4, 15, 6], heading=0.7, supports=210))
    rows = [a, b, outlier]
    assert latest_confirmed_view(rows, consistent_views(rows)) == b["pose"]
    assert latest_confirmed_view(rows, []) is None


def test_tracking_atlas_keeps_verified_view_when_unconfirmed_fit_has_more_matches(tmp_path, monkeypatch):
    from scripts.pilot.world_map_lab import verify_world_scene_candidates as verifier

    pixels = np.arange(24, dtype=np.float32).reshape(12, 2)
    points = np.column_stack((pixels, np.zeros(len(pixels), dtype=np.float32)))
    features = np.ones((len(pixels), 128), dtype=np.float32)
    monkeypatch.setattr(verifier, "features", lambda *_: (pixels, features))
    confirmed = {"eye": [1, 2, 3], "supports": 120}
    unconfirmed = {"eye": [1, 2, 3], "supports": 300}
    anchors = {0: {"pixels": pixels, "world": points}, 1: {"pixels": pixels, "world": points + 1}}
    rows = [{"frame": 0, "pose": pose} for pose in (confirmed, unconfirmed)]
    path = tmp_path / "tracking.npz"
    assert write_tracking_atlas(path, [np.zeros((360, 640, 3), np.uint8)], anchors, rows,
                                confirmed, 201, "map", confirmed=[confirmed])
    with np.load(path, allow_pickle=False) as atlas:
        assert json.loads(atlas["meta"].item())["verifiedViews"] == [confirmed]
        np.testing.assert_array_equal(atlas["xyz"], points)


def test_three_directions_resolve_a_compact_cluster_but_not_two_locations():
    rows = [
        dict(group=0, frame=i, delta=yaw, pose=dict(eye=[x, 0, 1.55], heading=yaw, supports=support))
        for i, (x, yaw, support) in enumerate(
            [(0.0, 0.0, 120), (0.02, 0.6, 110), (-0.04, 1.2, 105), (-0.8, 0.0, 50), (0.8, 0.6, 60)]
        )
    ]
    confirmed = [row["pose"] for row in rows]
    assert geometric_consensus(rows, confirmed) == (rows[0]["pose"], False)
    assert geometric_consensus(rows, confirmed[:2] + confirmed[3:]) == (None, True)
    rows[-1]["pose"]["eye"] = [3.0, 0, 1.55]
    assert geometric_consensus(rows, confirmed) == (None, True)


def test_global_worker_never_exposes_a_cached_fix_on_an_unrecognized_frame():
    worker = WorldAcquisition.__new__(WorldAcquisition)
    worker.lock = threading.Lock()
    worker.walk_banks = {}
    worker.collect = lambda *_, **__: None
    worker.bank = SimpleNamespace(locate_features=lambda *_: None, locate_near_verified_view=lambda *_: None)
    frame = np.zeros((360, 640), np.uint8)
    assert worker.observe(b"frame", frame, (None, None)) is None
    pose = dict(eye=[1, 2, 3], heading=0, supports=80)
    worker.bank = SimpleNamespace(locate_features=lambda *_: pose, covers=lambda _: False)
    assert worker.observe(b"frame", frame, (None, None)) is None
    worker.bank.covers = lambda _: True
    assert worker.observe(b"frame", frame, (None, None)) == pose

    # A dense, geometrically confirmed reference still requires a fresh camera match.
    worker.bank.locate_features = lambda *_: None
    worker.bank.locate_near_verified_view = lambda current: pose if current is frame else None
    assert worker.match_verified_view(frame) == pose
    assert worker.match_verified_view(frame.copy()) is None


def test_verified_walking_cache_recognizes_old_sectors_and_rejects_conflicts(tmp_path):
    worker = WorldAcquisition.__new__(WorldAcquisition)
    worker.lock = threading.Lock()
    worker.walk_cache = tmp_path / "walk"
    worker.walk_banks = {}
    worker.WALK_CACHE_LIMIT = 2
    source = tmp_path / "track.npz"
    source.write_bytes(b"verified example")

    def bank(key, x, score):
        return SimpleNamespace(
            covers=lambda _: True,
            locate_near_verified_view=lambda gray, **_: (
                dict(eye=[x, 0, 1.5], supports=score, heading=0.1) if gray == key else None
            ),
        )

    old, current = bank("west", -100, 61), bank("north", 100, 78)
    worker.store_walk_bank(source, old, [-100, 0, 1.5])
    worker.store_walk_bank(source, current, [100, 0, 1.5])
    worker.bank = current
    points = {}
    assert worker.match_verified_view("west", inliers=points)["eye"][0] == -100
    assert points["bank"] is old
    worker.bank = bank("west", 500, 130)
    assert worker.match_verified_view("west") is None
    assert worker.match_verified_view("empty scene") is None
    worker.store_walk_bank(source, bank("east", 500, 70), [500, 0, 1.5])
    assert len(list(worker.walk_cache.glob("*.npz"))) == 2
    assert old not in worker.walk_banks.values()


def test_walking_cache_keeps_different_views_in_one_sector(tmp_path):
    worker = WorldAcquisition.__new__(WorldAcquisition)
    worker.walk_cache = tmp_path / "walk"
    worker.walk_banks = {}
    source = tmp_path / "tracking.npz"
    eye = [2525, -2517, 22.7]
    for contents in (b"previous verified views", b"new camera view", b"new camera view"):
        source.write_bytes(contents)
        worker.store_walk_bank(source, object(), eye)
    assert len(worker.walk_banks) == 2
    assert {entry.read_bytes() for entry in worker.walk_banks} == {
        b"previous verified views", b"new camera view",
    }


def test_local_animation_and_uniform_lighting_do_not_count_as_camera_rotation():
    rng = np.random.default_rng(11)
    before = rng.integers(15, 220, size=(36, 64), dtype=np.int16)
    after = before + 12
    after[:, :16] = 0
    assert same_view(before, after)
    assert not same_view(before, np.roll(before, 7, axis=1))


def test_shift_across_a_thin_horizon_is_a_distinct_view():
    first = np.full((36, 64), 100, dtype=np.int16)
    second = first.copy()
    second[12:24, 8:40] += 15
    assert not same_view(first, second)

    second = first.copy()
    second[12:24, 8:24] += 15
    assert same_view(first, second)


def test_single_view_search_starts_early_and_keeps_new_views_during_a_job(tmp_path, monkeypatch):
    gallery = tmp_path / "gallery"
    gallery.mkdir()
    (gallery / "survey.json").write_text('{"revision":"test"}')
    config = tmp_path / "config.json"
    config.write_text("{}")
    monkeypatch.setattr(acquisition, "read_config", lambda _: {"gallery": gallery})
    now = [0.0]
    monkeypatch.setattr(acquisition.time, "monotonic", lambda: now[0])
    jobs = []
    monkeypatch.setattr(
        acquisition.threading,
        "Thread",
        lambda *, target, args, daemon: SimpleNamespace(start=lambda: jobs.append(args)),
    )
    worker = WorldAcquisition(config, tmp_path, "unused", "test")
    raw_first = np.random.default_rng(15).integers(0, 255, (36, 64), dtype=np.uint8)
    before = cv2.resize(raw_first, (1920, 1080), interpolation=cv2.INTER_NEAREST)
    after = np.roll(before, 205, axis=1)

    def frame(t, pixels, *, walking=False, anchor=None, proposals=()):
        now[0] = t
        _, jpeg = cv2.imencode(".jpg", pixels)
        worker.collect(jpeg.tobytes(), pixels, walking=walking, walk_anchor=anchor, proposals=proposals)

    frame(0, before)
    frame(3, before)
    assert not jobs
    frame(4, before)
    assert len(jobs) == 1 and len(jobs[0][0]) == 1 and jobs[0][1] is False
    frame(5, after, walking=True)
    frame(6, before, walking=True)
    assert len(worker.samples) == 1 and len(jobs) == 1
    worker.searched = worker.in_flight
    worker.in_flight = []
    worker.busy = False
    anchor = (12.0, 19.0, 2.0)
    frame(9, before, walking=True, anchor=anchor)
    assert len(jobs) == 1
    # A dark incoming frame cannot become a candidate but must not block
    # dispatch of an already collected view after the previous job finishes.
    dark = np.uint8(before // 16)
    frame(14, dark, walking=True, anchor=anchor)
    assert len(jobs) == 2 and len(jobs[1][0]) == 1 and jobs[1][1] is True
    assert jobs[0][0][0][1] != jobs[1][0][0][1]
    assert jobs[0][2] is None and jobs[1][2] == anchor

    worker.stop_walk_search()
    assert jobs[1][3].is_set()
    assert worker.status()["phase"] == "collecting_views"
    assert not worker.searched and not worker.in_flight and not worker.samples

    worker.phase, worker.samples, worker.collecting_walk = "verifying_geometry", [None] * 8, False
    worker.start_walk_search()
    assert worker.collecting_walk and not worker.samples
    assert worker.status(seeking_view=True)["acceptingViews"]
    with pytest.raises(acquisition.SearchCancelled):
        worker._phase("rendering_candidates", jobs[1][3])
    frame(15, dark, walking=True)
    assert not worker.samples
    proposal = dict(supports=62)
    frame(16, dark, walking=True, proposals=[proposal])
    assert worker.samples[0][2] == [proposal]


def test_cold_search_checks_second_region_even_with_queued_views(tmp_path, monkeypatch):
    attempts = []
    position = {"eye": [500, 0, 1.5]}

    class Child:
        def __init__(self, command, **_):
            module, *args = command[3:]
            if module.endswith("world_scene_retrieval") and "search" in args:
                coarse = next(path for path in map(Path, args) if path.name == "global.json")
                coarse.write_text(json.dumps({
                    "results": [{
                        "frames": [0, 1], "distinctDirections": 2,
                        "candidates": [{"eye": [n * 150, 0, 1.5]} for n in range(9)],
                    }],
                }), encoding="utf8")
            if module.endswith("verify_world_scene_candidates"):
                path = Path(args[args.index("--output") + 1])
                attempts.append(path.parent.name)
                path.write_text(json.dumps({
                    "candidatesChecked": 24,
                    "framesWithPose": 2 if len(attempts) == 2 else 0,
                    "confirmedFrames": 2 if len(attempts) == 2 else 0,
                    "pose": position if len(attempts) == 2 else None,
                    "ambiguous": False,
                }), encoding="utf8")

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def wait(self, *, timeout):
            return 0

    monkeypatch.setattr(acquisition.subprocess, "Popen", Child)
    config = dict(gpu="python", source=tmp_path, weights=tmp_path, gallery=tmp_path,
                  index=tmp_path, folder=tmp_path, matcher=tmp_path, focalAt640=200)
    output = tmp_path / "search"
    frames = [tmp_path / "a.jpg", tmp_path / "b.jpg"]
    for frame in frames:
        frame.write_bytes(frame.name.encode())
    result = acquisition.acquire(
        config, frames, output, "planner", lambda _: None,
        walk_folder=tmp_path, refresh_ready=lambda minimum: minimum <= 4,
    )
    assert result["pose"] == position
    assert attempts == ["search", "candidates-3"]


def test_full_walking_queue_keeps_new_distinct_frames(tmp_path, monkeypatch):
    gallery = tmp_path / "gallery"
    gallery.mkdir()
    (gallery / "survey.json").write_text('{"revision":"test"}')
    monkeypatch.setattr(acquisition, "read_config", lambda _: {"gallery": gallery})
    config = tmp_path / "config.json"
    config.write_text("{}")
    worker = WorldAcquisition(config, tmp_path, "unused", "test")
    worker.busy = worker.collecting_walk = True
    rng = np.random.default_rng(2535)
    for i in range(10):
        pixels = rng.integers(15, 235, (36, 64), dtype=np.uint8)
        ok, jpeg = cv2.imencode(".jpg", pixels)
        assert ok
        worker._keep_view(jpeg.tobytes(), pixels, [{"supports": i}], i)
    worker._keep_view(jpeg.tobytes(), pixels, [], 10)
    assert [hints[0]["supports"] for _, _, hints in worker.samples] == list(range(2, 10))


def test_material_proposals_keep_world_candidates_and_bind_to_the_image_batch():
    coarse = {
        "revision": "world",
        "frameDigests": ["image-a"],
        "results": [{"frames": [0], "candidates": [{"eye": [31, 42, 8]}]}],
    }
    cues = {
        "revision": "world",
        "frames": [{"sha256": "image-a"}],
        "areas": [
            {"x": 9, "y": 12, "materials": 1},
            {"x": 31, "y": 34, "materials": 2},
        ],
    }
    merged = material_regions(coarse, cues, [[1, 2, 3], [30, 40, 8]])
    assert merged["results"][0]["candidates"] == [
        {"eye": [31, 42, 8]},
        {"eye": [31, 34, 8], "source": "material-correspondences"},
    ]
    assert len(coarse["results"][0]["candidates"]) == 1
    cues["frames"][0]["sha256"] = "image-b"
    with pytest.raises(ValueError, match="image|RGB"):
        material_regions(coarse, cues, [[1, 2, 3]])


def test_walking_material_match_under_eye_height_only_proposes_a_neighborhood():
    low = {"materialCameraHint": [10, 20, 21.35, 0, 0]}
    valid = {"materialCameraHint": [70, 20, 22.6, 0, 0]}
    candidates = {"results": [{"candidates": [low, low, valid], "frames": [0]}]}
    exact, approximate = walking_material_hints(candidates, lambda *_, **__: [21])
    assert exact["results"][0]["candidates"] == [valid]
    assert approximate == [{"eye": [10, 20, 22.55], "source": "material-region"}]


def test_height_biased_material_can_seed_a_render_without_importing_its_raw_matches():
    low = dict(site=0, eye=[30, 60, 10.1], yaw=2.1,
               materialCameraHint=[30, 60, 10.1, 2.1, -.3], materialWorld=[[1, 2, 3]])
    offset = {**low, "site": 1, "eye": [34.5, 60, 10.1]}
    hints = {"results": [{"candidates": [low, offset], "frames": [0]}]}
    admitted, neighborhoods = walking_material_hints(hints, lambda *_, **__: [11.25])
    renders = material_render_hypotheses(hints, admitted, neighborhoods)
    assert renders["results"][0]["candidates"] == [dict(site=0, eye=[30, 60, 12.8], yaw=2.1)]


def test_refinement_budget_goes_to_distinct_supported_regions():
    def group(n, xs):
        return dict(
            frames=list(range(n)),
            distinctDirections=n,
            candidates=[dict(eye=[x, 0, 2]) for x in xs],
        )

    survey = dict(results=[group(1, [5000]), group(3, [10, 240]), group(4, [8, 120])])
    assert candidate_regions(survey, 3) == [[8, 0, 2], [120, 0, 2], [240, 0, 2]]
    assert candidate_regions(dict(results=[group(1, [5000])]), 3) == [[5000, 0, 2]]


def test_walking_refinement_prioritizes_supported_neighborhoods_across_view_groups():
    def group(frames, eyes):
        return dict(frames=frames, distinctDirections=len(frames),
                    candidates=[dict(eye=[x, 0, 2]) for x in eyes])

    search = dict(results=[
        group([0], [2000, 44]),
        group([1], [2000, 3000]),
        group([2, 3], [3000, 2000]),
        group([4], [-84, 5000]),
        group([5], [7000, 8000, 9000, 10000, -84]),
    ])
    assert candidate_regions(search, 3, prefer_recent=True) == [[2000, 0, 2], [-84, 0, 2], [3000, 0, 2]]


def test_walking_refinement_checks_latest_disconnected_view_first():
    search = {"results": [
        {"frames": [0, 1, 2], "distinctDirections": 3,
         "candidates": [{"eye": [x, 0, 2]} for x in [0, 70, 140]]},
        {"frames": [3], "distinctDirections": 1,
         "candidates": [{"eye": [500, 0, 2]}]},
    ]}
    assert candidate_regions(search, 3, prefer_recent=True) == [[500, 0, 2], [0, 0, 2], [70, 0, 2]]

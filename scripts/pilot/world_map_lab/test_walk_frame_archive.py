from concurrent.futures import ThreadPoolExecutor
import json
import zipfile
from io import BytesIO

import numpy as np

from scripts.pilot.world_map_lab.walk_frame_archive import WalkFrameArchive, walking_attempt_bundle, walking_history


def test_attempt_bundle_includes_only_the_matching_log_and_captured_frames(tmp_path):
    run = "1" * 24
    journal = tmp_path / (run + ".jsonl")
    journal.write_bytes(b'{"event":"start"}\n{"event":"stop"}\n')
    with ThreadPoolExecutor(1) as pool:
        store = WalkFrameArchive(journal, "revision", pool)
        store.observe(b"snapshot", np.zeros((32,48), np.uint8), 1, 1, "search", 1)
    with zipfile.ZipFile(BytesIO(walking_attempt_bundle(tmp_path, run))) as bundle:
        assert bundle.read("navigation.jsonl") == journal.read_bytes()
        assert bundle.read("frames/frame-00.jpg") == b"snapshot"
        assert json.loads(bundle.read("report.json"))["attempt"] == run
    assert walking_attempt_bundle(tmp_path, "../" + run) is None
    assert walking_attempt_bundle(tmp_path, "2" * 24) is None


def test_history_keeps_planned_path_separate_from_observed_segment_gaps(tmp_path):
    run = "2" * 24
    path = [[0, 0, 0], [10, 0, 0]]
    rows = [
        dict(event="start", t=1, mode="walk", goal=path[-1]),
        dict(t=2, path=path, remaining=10, pose=dict(eye=[0, 0, 1.55])),
        dict(t=3, remaining=8, pose=dict(eye=[2, 0, 1.55])),
        dict(event="pause", t=4),
        dict(t=5, reason="walking", remaining=4, pose=dict(eye=[6, 0, 1.55])),
        dict(event="stop", t=6),
    ]
    log = tmp_path / (run+".jsonl")
    log.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf8")
    with ThreadPoolExecutor(1) as pool:
        store = WalkFrameArchive(log, "revision", pool)
        store.observe(b"image", np.zeros((32,48), np.uint8), 1, 1, "search", 1)
    result, = walking_history(tmp_path, "revision")
    assert result["path"] == path and result["distance"] == 2
    assert result["trace"] == [[[0, 0, 1.55], [2, 0, 1.55]], [[6, 0, 1.55]]]
    assert walking_history(tmp_path, "stale") == []
    rows[0]["mapRevision"] = "revision"
    log.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf8")
    store.path.unlink()
    assert walking_history(tmp_path, "revision")[0]["path"] == path


def test_history_bounds_and_unhinted_replay(tmp_path):
    with ThreadPoolExecutor(1) as pool:
        for run in range(10):
            store = WalkFrameArchive(tmp_path / f"{run:024x}.jsonl", "revision", pool)
            for i in range(12):
                frame = np.full((32, 48), i * 18, dtype="uint8")
                store.observe(bytes([i]), frame, i, i * .5, "search", i * 6)
                store.job.result()
            store.observe(b"duplicate", frame, 13, 6.5, "search", 90)
    files = sorted(store.path.parent.glob("*.zip"))
    assert len(files) == 8 and files[0].stem.endswith(f"-{2:024x}")
    with zipfile.ZipFile(files[-1]) as archive:
        manifest = json.loads(archive.read("frames.json"))
        assert set(manifest) == {"mapRevision", "frames"}
        records = manifest["frames"]
        sequences = [r["sequence"] for r in records]
        assert len(sequences) == 8 and sequences[0] == 0 and sequences[-1] == 11
        assert {8, 9, 10}.issubset(sequences)
        assert [archive.read(r["file"]) for r in records] == [bytes([r["sequence"]]) for r in records]


def test_archive_keeps_first_transition_frames_when_ring_is_full(tmp_path):
    with ThreadPoolExecutor(1) as pool:
        store = WalkFrameArchive(tmp_path / "123456789abcdef012345678.jsonl", "revision", pool)
        milestones = {6: "confirmed", 9: "walk_requested", 14: "tracking_lost", 18: "confirmed"}
        for i in range(24):
            gray = np.full((32, 48), i * 10, np.uint8)
            store.observe(bytes([i]), gray, i, i * 5, milestones.get(i, "search"), i * 5, pin=i in milestones)
            store.job.result()
    with zipfile.ZipFile(store.path) as archive:
        rows = json.loads(archive.read("frames.json"))["frames"]
        assert len(rows) == 8
        assert {r["stage"]: r["sequence"] for r in rows if r["stage"] != "search"} == {
            "confirmed": 6, "walk_requested": 9, "tracking_lost": 14,
        }
        assert rows[-1]["sequence"] == 23


def test_archive_retains_actual_adjacent_images_on_first_tracking_loss(tmp_path):
    with ThreadPoolExecutor(1) as pool:
        store = WalkFrameArchive(tmp_path / "123456789abcdef012345678.jsonl", "revision", pool)
        for i in range(19):
            gray = np.full((32, 48), i * 10, np.uint8)
            store.observe(bytes([i]), gray, i, 4+i/10, "navigation", 20+i/10)
            store.note_tracking(bytes([i]), gray, i, 4+i/10, 20+i/10, i in (3, 4, 9))
            if store.job:
                store.job.result()
    with zipfile.ZipFile(store.path) as archive:
        rows = json.loads(archive.read("frames.json"))["frames"]
        before, loss = [r for r in rows if r["stage"] != "navigation"]
        assert (before["sequence"], loss["sequence"]) == (4, 5)
        assert loss["receivedMs"] - before["receivedMs"] == 100
        assert [r["receivedMs"] for r in rows] == sorted(r["receivedMs"] for r in rows)


def test_archive_records_first_loss_during_steps_even_after_stationary_loss(tmp_path):
    with ThreadPoolExecutor(1) as pool:
        store = WalkFrameArchive(tmp_path / "123456789abcdef012345678.jsonl", "revision", pool)
        for i in range(24):
            gray = np.full((32,48), i*8, np.uint8)
            raw = bytes([i])
            now = 20 + i/5
            store.observe(raw, gray, i, i/5, "navigation", now)
            if i in (8,9):
                store.observe(raw, gray, i, i/5, "walk_requested", now, pin=True)
            if i == 23:
                store.observe(raw, gray, i, i/5, "arrived", now, pin=True)
            store.note_tracking(raw, gray, i, i/5, now, i not in (3,10,11), step_requested=i in (8,9))
            if store.job:
                store.job.result()
    with zipfile.ZipFile(store.path) as archive:
        rows = json.loads(archive.read("frames.json"))["frames"]
        assert len(rows) <= 8
        events = {stage:row["sequence"] for row in rows for stage in row.get("stages",[row["stage"]])}
        assert [events[s] for s in ("before_tracking_loss","tracking_lost","walk_requested",
                                    "before_step_tracking_loss","step_tracking_lost","arrived")] == [2,3,8,9,10,23]


def test_single_frame_can_capture_step_and_loss_boundary_without_duplicate_jpeg(tmp_path):
    with ThreadPoolExecutor(1) as pool:
        store = WalkFrameArchive(tmp_path / "123456789abcdef012345678.jsonl", "revision", pool)
        gray = np.zeros((32,48), np.uint8)
        store.observe(b"step", gray, 40, 10, "walk_requested", 70, pin=True)
        store.note_tracking(b"step",gray,40,10,70,True,step_requested=True)
        store.note_tracking(b"lost",gray,41,10.1,70.1,False)
    with zipfile.ZipFile(store.path) as archive:
        rows = json.loads(archive.read("frames.json"))["frames"]
        assert len(rows) == 2
        assert rows[0]["stages"] == ["walk_requested","before_tracking_loss","before_step_tracking_loss"]
        assert rows[1]["stages"] == ["tracking_lost","step_tracking_lost"]

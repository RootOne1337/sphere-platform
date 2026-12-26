"""Synthetic BGR panels, independent labels, paired focus and timing checks."""

import json
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np
import pytest

from scripts.pilot import black_russia_job_choice as jc

A = jc.Action
J = jc.Job
ARGS = {"requested": J.PLANT, "healthy": True, "now": 100.5, "deadline": 120.0}
HIDDEN = jc.ParkingClock(False)


def synthetic(focus=0, seconds=1, metres=(1747, 2214, 922)):
    """Fixed random label patterns and connected, deliberately artificial glyphs."""
    f = np.full((1080, 1920, 3), 34, np.uint8)

    def patch(x, y, w, h, seed):
        data = np.random.default_rng(seed).integers(35, 255, (h, w, 1), dtype=np.uint8)
        f[y : y + h, x : x + w] = data

    def glyph(c, x, y, width, height):
        data = np.random.default_rng(int(c) + 140).integers(0, 2, (height, width), dtype=np.uint8)
        data[:, 0] = data[0, :] = data[-1, :] = 1
        data[::4, :] = 1
        f[y : y + height, x : x + width][data > 0] = [0, 255, 255]

    for i, (x, y, u, v) in enumerate(jc.PANEL_TEMPLATE[1:]):
        patch(x, y, u - x, v - y, i)
    for i, (center, top) in enumerate(zip(jc._ROWS, (443, 505, 566), strict=True)):
        f[center - 9 : center + 9, 1020:1204] = 121 if i == focus else 48
        for n, c in enumerate(str(metres[i])):
            glyph(c, 838 + 13 * n, center - 8, 10, 15)
        patch(841 + 13 * len(str(metres[i])), top, 86, 26, 34)
    if seconds is not None:
        for i, (x, y, u, v) in enumerate(jc._CLOCK[:2]):
            patch(x, y, u - x, v - y, i + 81)
        for n, c in enumerate(str(seconds)):
            glyph(c, 1660 + n * 9, 296, 6, 13)
        patch(1660 + 9 * len(str(seconds)), 292, 37, 22, 93)
    return f


@pytest.fixture(scope="module")
def reader(tmp_path_factory):
    import cv2

    folder = tmp_path_factory.mktemp("job-references")
    for stem in {*jc._TIMER_SAMPLES, *jc._DISTANCE_SAMPLES}:
        screen = synthetic(
            seconds=jc._TIMER_SAMPLES.get(stem, 1),
            metres=jc._DISTANCE_SAMPLES.get(stem, (1747, 2214, 922)),
        )
        assert cv2.imwrite(str(folder / (stem + ".png")), screen, [cv2.IMWRITE_PNG_COMPRESSION, 1])
    return jc.JobReader.calibrate(folder, distances=True)


def pair(focus=J.MINE, clock=HIDDEN):
    return [jc.JobObservation(t, focus, clock) for t in (100.0, 100.3)]


@pytest.mark.parametrize("i,job", list(enumerate(J)))
@pytest.mark.parametrize("offset", [(0, 0), (-4, -2), (3, 4)])
def test_valid_selection_states_and_consistent_panel_offsets(reader, i, job, offset):
    f = np.roll(synthetic(i, seconds=27), (offset[1], offset[0]), axis=(0, 1))
    a = reader(f, at=100, screen="unknown", distances=True)
    b = reader(f, at=100.3, screen="nearby_jobs", distances=True)
    assert a.focus is b.focus is job
    assert a.state == "job_choice_" + job.value
    assert a.clock == jc.ParkingClock(True, 27)
    assert a.offset == offset
    assert a.metres == (1747, 2214, 922)
    assert jc.confirmed_metres(a, b, **ARGS) == 2214
    assert jc.decide(a, b, **ARGS).action == (A.CONFIRM if job is J.PLANT else A.SELECT)


@pytest.mark.parametrize(
    "screen",
    [
        "keyboard",
        "scooter_counter",
        "scooter_offer_0",
        "dim_or_transition",
        "disconnected_banner",
        "wrong_window",
        "world_hud",
        "ambiguous_overlay",
        "map",
        "",
        None,
    ],
)
def test_existing_screen_guard_vetoes_even_complete_panel(reader, screen):
    assert reader(synthetic(), at=1.0, screen=screen).focus is None


@pytest.mark.parametrize(
    "box",
    list(jc.PANEL_TEMPLATE[1:])
    + [
        (831, 435, 895, 470),
        (880, 560, 985, 595),
        (1030, 452, 1118, 463),
    ],
)
def test_partial_or_occluded_panel_is_never_a_choice(reader, box):
    f = synthetic()
    jc._crop(f, box)[:] = 0
    assert reader(f, at=1.0, screen="unknown").focus is None


def test_rejects_bad_capture_displacements_and_bad_calibration(reader):
    f = synthetic()
    for bad in (None, f[:-1], f[:, :, 0], f.astype(np.float32), np.roll(f, 5, axis=1)):
        assert reader(bad, at=1.0, screen="nearby_jobs").focus is None
    for bad in (f[:-1], np.zeros_like(f)):
        with pytest.raises(ValueError):
            jc.JobReader(bad)
    f[640:696, 710:910] = np.roll(f[640:696, 710:910], 3, axis=1)
    assert reader(f, at=1.0, screen="unknown").focus is None


def test_dual_or_absent_highlight_and_dim_panel_are_blocked(reader):
    f = synthetic()
    f[507:527, 1020:1204] = 121
    assert reader(f, at=1.0, screen="unknown").focus is None
    for intensity in (30, 50, 82, 150):
        f = synthetic()
        f[446:466, 1020:1204] = intensity
        assert reader(f, at=1.0, screen="nearby_jobs").focus is None
    assert reader(synthetic() // 2, at=1.0, screen="unknown").focus is None


@pytest.mark.parametrize(
    "box",
    [
        jc._CLOCK[0],
        jc._CLOCK[1],
        (1658, 293, 1681, 309),
        (1678, 292, 1715, 314),
        (1480, 264, 1656, 319),
    ],
)
def test_partly_hidden_timer_cannot_be_bypassed_by_external_deadline(reader, box):
    f = synthetic(seconds=27)
    jc._crop(f, box)[:] = 0
    a, b = [reader(f, at=t, screen="unknown") for t in (100.0, 100.3)]
    assert a.focus is J.MINE and a.clock == jc.ParkingClock(True)
    assert jc.decide(a, b, **ARGS).reason == "unreadable_clock"


def test_hidden_timer_requires_independent_absolute_deadline(reader):
    f = synthetic(seconds=None)
    a, b = [reader(f, at=t, screen="unknown") for t in (100.0, 100.3)]
    assert a.clock.visible is False and a.clock == HIDDEN
    assert json.loads(json.dumps(asdict(a)))["clock"] == {"visible": False, "seconds": None}
    assert jc.decide(a, b, **{**ARGS, "deadline": None}).reason == "missing_clock"
    assert jc.decide(a, b, **ARGS).action is A.SELECT
    assert jc.decide(a, b, **{**ARGS, "deadline": 103.49}).reason == "insufficient_time"


@pytest.mark.parametrize("seconds", [0, 1, 2, 3, 4, 31, 99])
def test_low_or_out_of_range_timer_refuses_confirmation(reader, seconds):
    f = synthetic(1, seconds)
    a, b = [reader(f, screen="unknown", at=t) for t in (100.0, 100.3)]
    assert a.focus is J.PLANT
    assert jc.decide(a, b, **ARGS).action is A.HOLD


@pytest.mark.parametrize("first,second", [(12, 13), (13, 11), (0, 30), (True, True), (None, 12)])
def test_bad_timer_sequence_blocks_deadline_override(first, second):
    a = pair(clock=jc.ParkingClock(True, first))[0]
    b = pair(clock=jc.ParkingClock(True, second))[1]
    assert jc.decide(a, b, **ARGS).action is A.HOLD


def test_countdown_can_only_shorten_a_preexisting_deadline():
    a = pair(clock=jc.ParkingClock(True, 9))[0]
    b = pair(clock=jc.ParkingClock(True, 8))[1]
    assert jc.decide(a, b, **ARGS).deadline == 107.3
    assert jc.decide(a, b, **{**ARGS, "deadline": 105.0}).deadline == 105.0
    assert jc.decide(a, b, **{**ARGS, "deadline": None}).deadline == 107.3
    assert jc.decide(a, pair()[1], **ARGS).reason == "clock_transition"


@pytest.mark.parametrize(
    "options",
    [
        {"healthy": False},
        {"healthy": 1},
        {"requested": 1},
        {"requested": "plant"},
        {"now": float("inf")},
        {"deadline": float("nan")},
        {"now": 100.2},
        {"now": 100.9},
        {"deadline": True},
        {"selected_at": float("nan")},
        {"selected_at": 99.9},
    ],
)
def test_stale_or_unverified_request_never_recommends_a_step(options):
    assert jc.decide(*pair(J.PLANT), **{**ARGS, **options}).action is A.HOLD


def test_pair_must_have_one_focus_and_two_distinct_recent_timestamps():
    a, b = pair(J.PLANT)
    for wrong in (
        a,
        replace(a, at=99.0),
        replace(a, at=100.25),
        replace(a, at=100.31),
        replace(a, at=float("nan")),
        replace(a, at=-1),
    ):
        assert jc.decide(wrong, wrong if wrong is a else b, **ARGS).action is A.HOLD
    for wrong in (replace(a, focus=J.MINE), replace(a, focus=None), replace(a, offset=(2, 0))):
        assert jc.decide(wrong, b, **ARGS).reason == "unstable"


def test_confirm_only_new_stable_focus_after_selection():
    a, b = pair(J.PLANT)
    assert jc.decide(*pair(), **ARGS).action is A.SELECT
    assert jc.decide(*pair(), **ARGS, selected_at=99.7).reason == "not_focused"
    assert jc.decide(a, b, **ARGS, selected_at=100.1).reason == "await_focus"
    assert jc.decide(a, b, **ARGS, selected_at=99.7).action is A.CONFIRM


def test_optional_distances_need_two_equal_clear_readings(reader):
    f = synthetic(seconds=27)
    observations = [reader(f, at=t, screen="nearby_jobs", distances=True) for t in (100.0, 100.3)]
    assert jc.confirmed_metres(*observations, **ARGS) == 2214
    a, b = observations
    for other in (None, (1747, 2215, 922)):
        changed = replace(b, metres=other)
        assert jc.confirmed_metres(a, changed, **ARGS) is None
        assert jc.decide(a, changed, **ARGS).reason == "changed_distances"
    assert reader(f, at=100.0, screen="unknown").metres is None
    assert jc.confirmed_metres(*pair(), **ARGS) is None


def test_fused_or_ambiguous_glyphs_are_never_guessed(reader):
    f = synthetic()
    f[509:524, 838:861] = [0, 255, 255]
    assert reader(f, at=100.0, distances=True, screen="unknown").metres is None
    glyph = np.ones((16, 14), np.float32)
    assert jc._read([glyph], {"2": [glyph], "3": [glyph.copy()]}) is None


def test_missing_observation_or_timer_is_unverified():
    a, b = pair()
    for bad in (None, replace(a, clock=None)):
        assert jc.decide(bad, b, **ARGS).reason == "unverified"


def test_private_profile_roundtrip_has_no_full_frames_or_overwrite(reader, tmp_path):
    path = tmp_path / "reader.npz"
    with pytest.raises(ValueError):
        reader.save(Path(__file__))
    with pytest.raises(ValueError):
        jc.JobReader(synthetic()).save(path)
    reader.save(path)
    with pytest.raises(FileExistsError):
        reader.save(path)
    loaded = jc.JobReader.load(path)
    for focus, seconds in ((0, 1), (1, 3), (2, 27), (1, None)):
        f = synthetic(focus, seconds)
        kwargs = {"screen": "unknown", "at": 100.0, "distances": True}
        assert reader(f, **kwargs) == loaded(f, **kwargs)
    with np.load(path, allow_pickle=False) as arrays:
        assert all(arrays[k].size < 25000 for k in arrays.files)
        time_only = {k: arrays[k] for k in arrays.files if not k.startswith("metre")}
    timer = tmp_path / "timer.npz"
    np.savez_compressed(timer, **time_only)
    observed = jc.JobReader.load(timer)(synthetic(), **kwargs)
    assert observed.metres is None and observed.clock.seconds == 1


@pytest.mark.parametrize("key", ["timer_1", "label_2", "unexpected"])
def test_reject_partial_or_malformed_profiles(reader, tmp_path, key):
    path = tmp_path / "reader.npz"
    reader.save(path)
    with np.load(path, allow_pickle=False) as arrays:
        patches = dict(arrays)
    patches[key] = np.zeros((1, 16, 14), np.float32)
    broken = tmp_path / "bad.npz"
    np.savez_compressed(broken, **patches)
    with pytest.raises(ValueError):
        jc.JobReader.load(broken)

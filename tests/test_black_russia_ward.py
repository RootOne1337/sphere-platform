"""Passive ward evaluation using synthetic shapes only."""

from __future__ import annotations

from dataclasses import replace

import cv2
import numpy as np
import pytest

from scripts.pilot.black_russia_ward import (
    Evidence,
    Phase,
    WardReader,
    WardState,
    advance,
    twin_approach,
)


def _frame(arc=0.17):
    frame = np.zeros((1080, 1920, 3), np.uint8)
    if arc:
        cv2.ellipse(frame, (160, 160), (127, 127), 0, 136, 136 + round(60 * arc), (73, 71, 249), 5)
    return frame


def _paint(frame, name, dx=0, dy=0):
    # Independent random binary stencils, with no game pixels or user information.
    row = {
        "title": (640, 319, 670, 55),
        "ack": (921, 711, 78, 56),
        "wait": (511, 841, 237, 50),
        "icu": (1162, 841, 260, 50),
        "near": (560, 460, 200, 104),
        "left": (320, 300, 200, 104),
        "right": (1200, 300, 200, 104),
        "hand": (1377, 915, 68, 71),
        "free": (536, 434, 420, 26),
        "busy": (554, 434, 240, 26),
        "start": (366, 235, 853, 24),
        "release": (366, 235, 638, 24),
    }
    x, y, width, height = row[name]
    x += dx
    y += dy
    rng = np.random.default_rng(list(row).index(name))
    color = (0, 255, 255) if name in ("free", "busy") else (255, 255, 255)
    layer = frame[y : y + height, x : x + width]
    layer[rng.random((height, width)) > 0.6] = color
    return frame


def _scene(*features, arc=0.17):
    frame = _frame(arc)
    for feature in features:
        _paint(frame, feature)
    return frame


@pytest.fixture(scope="module")
def reader(tmp_path_factory):
    folder = tmp_path_factory.mktemp("ward")
    for stem, features in {
        "253-status": ("title", "ack"),
        "254-injured": ("wait", "icu"),
        "255-hospital": ("near", "left", "right"),
        "274-bed": ("hand", "free"),
        "275-bed-choice": ("start",),
        "277-check": ("busy",),
        "280-bed-state": ("release",),
    }.items():
        assert cv2.imwrite(str(folder / (stem + ".png")), _scene(*features))
    path = folder / "test-profile.npz"
    WardReader.calibrate(folder).save(path)
    return WardReader.load(path)


def test_native_episode_and_one_shot_release(reader):
    state = WardState()
    for controls, arc, phase in (
        (("title", "ack", "wait", "icu"), 0, Phase.INJURY),
        (("wait", "icu"), 0, Phase.CHOICE),
        (("near", "left", "right"), 0.17, Phase.WARD),
        (("free",), 0.17, Phase.WARD),
        (("free", "hand"), 0.17, Phase.BED_READY),
        (("busy", "hand", "start"), 0.19, Phase.TREATING),
        (("busy", "hand"), 0.63, Phase.HEALING),
        (("busy", "hand"), 1, Phase.HEALING),
        (("free", "hand"), 1, Phase.AWAIT_NOTICE),
    ):
        observation = reader(_scene(*controls, arc=arc))
        state = advance(state, observation)
        assert state.phase == phase
        assert not state.offer_respawn
    done = _scene("free", "hand", arc=1)
    _paint(done, "release", dy=-100)
    observation = reader(done)
    assert observation.discharge_y == 135
    assert not observation.ready
    state = advance(state, observation)
    assert state.phase == Phase.DISCHARGED and state.offer_respawn
    again = advance(state, observation)
    assert again.phase == Phase.DISCHARGED and not again.offer_respawn
    adjacent_bed = reader(_scene("free", "hand", arc=0.92))
    assert adjacent_bed.ready
    assert advance(again, adjacent_bed) == again


def test_modal_priority_and_partial_controls(reader):
    for missing in ("title", "ack"):
        assert reader(_scene(missing, "wait", "icu", arc=0)) == Evidence()
    for label in ("wait", "icu"):
        assert reader(_scene(label, arc=0)) == Evidence()
    assert reader(_scene("wait", "icu", arc=0)) == Evidence(choice=True)


def test_ward_needs_prior_choice_and_three_landmarks(reader):
    initial = _frame()
    for name in ("near", "left", "right"):
        _paint(initial, name, dx=72, dy=4)
    seen = reader(initial)
    assert seen.ward
    assert advance(WardState(), seen).phase == Phase.UNKNOWN
    assert advance(WardState(Phase.INJURY), seen).phase == Phase.UNKNOWN
    assert advance(WardState(Phase.CHOICE), seen).phase == Phase.WARD
    assert not reader(_scene("left", "right")).ward
    assert not reader(_scene("near", "left", "right", arc=1)).ward
    inconsistent = _scene("left", "right")
    _paint(inconsistent, "near", dx=180)
    assert not reader(inconsistent).ward


def test_conflicting_bed_hints_do_not_select_a_target(reader):
    seen = reader(_scene("free", "hand"))
    assert seen.ready and seen.free == (746, 449)
    assert not reader(_scene("free")).ready
    assert not reader(_scene("hand")).ready
    crowded = _scene("free", "hand")
    _paint(crowded, "free", dx=560)
    assert reader(crowded).free is None
    other = _scene("free", "hand")
    _paint(other, "busy", dx=550, dy=105)
    assert not reader(other).ready


def test_reject_invalid_frames_and_calibration(reader, tmp_path):
    for bad in (None, _frame()[:720], np.empty((1080, 1920, 3), np.float32), _frame()[:, :, 0]):
        assert reader(bad) == Evidence()
    with pytest.raises(ValueError, match="Incomplete"):
        WardReader({})
    bad = tmp_path / "empty.npz"
    np.savez(bad, unrelated=np.ones(10))
    with pytest.raises(ValueError, match="Incomplete"):
        WardReader.load(bad)
    assert cv2.imwrite(str(tmp_path / "253-status.png"), _frame()[:720])
    with pytest.raises(ValueError, match="native"):
        WardReader.calibrate(tmp_path)


_BED = (710, 425)
_READY = Evidence(arc=0.17, free=_BED, hand=True, ready=True)
_TAKEN = Evidence(arc=0.19, occupied=_BED, hand=True, start_y=235)
_DONE = Evidence(arc=0.983, free=_BED, hand=True, discharge_y=135)


def _treating():
    state = advance(WardState(Phase.WARD), _READY)
    return advance(state, _TAKEN)


def test_distant_ward_prompt_and_disappearing_hand_cancel_readiness():
    state = advance(WardState(Phase.WARD), _READY)
    assert state.phase == Phase.BED_READY
    state = advance(state, replace(_READY, hand=False, ready=False))
    assert state.phase == Phase.WARD
    assert advance(state, _TAKEN).phase == Phase.UNKNOWN


@pytest.mark.parametrize(
    "invalid",
    [
        replace(_TAKEN, occupied=None),
        replace(_TAKEN, occupied=(800, 425)),
        replace(_TAKEN, start_y=None),
        replace(_TAKEN, discharge_y=100),
        replace(_TAKEN, free=_BED),
        replace(_TAKEN, hand=False),
        replace(_TAKEN, arc=1.0),
    ],
)
def test_start_requires_fresh_notice_same_bed_and_switch_to_busy(invalid):
    state = advance(WardState(Phase.WARD), _READY)
    state = advance(state, invalid)
    assert state.phase != Phase.TREATING
    assert not advance(state, _DONE).offer_respawn


@pytest.mark.parametrize(
    "invalid",
    [
        replace(_DONE, discharge_y=None),
        replace(_DONE, free=None),
        replace(_DONE, free=(726, 425)),
        replace(_DONE, occupied=_BED),
        replace(_DONE, hand=False),
        replace(_DONE, arc=0.90),
        replace(_DONE, arc=float("nan")),
        Evidence(arc=1),
        Evidence(),
    ],
)
def test_incomplete_or_inconsistent_discharge_is_never_an_offer(invalid):
    assert not advance(_treating(), invalid).offer_respawn


def test_preexisting_release_and_out_of_context_full_arc_do_not_bypass_treatment():
    stale = replace(_READY, discharge_y=10)
    state = advance(WardState(Phase.WARD), stale)
    state = advance(state, _TAKEN)
    assert not advance(state, _DONE).offer_respawn
    for phase in (Phase.UNKNOWN, Phase.CHOICE, Phase.INJURY, Phase.WARD, Phase.BED_READY):
        assert not advance(WardState(phase), _DONE).offer_respawn


def test_delayed_old_start_can_coexist_with_a_new_release():
    state = _treating()
    result = advance(state, replace(_DONE, start_y=101))
    assert result.offer_respawn and result.phase == Phase.DISCHARGED
    assert not advance(result, _DONE).offer_respawn
    assert advance(result, Evidence(injury=True)).phase == Phase.INJURY


def twins(dx=0, dy=0):
    frame = _paint(_frame(), "free", dx=-295, dy=-8)
    return _paint(frame, "free", dx=669 + dx, dy=-10 + dy)


def test_twin_free_beds_confirm_ward_not_treatment(reader):
    a = reader(twins())
    b = reader(twins(3, 1))
    assert a.ward and a.twins and not a.free and not a.occupied
    assert twin_approach(a, b, 0.6) == b.twins[0]
    assert not a.hand and not a.ready
    assert advance(WardState(), a).phase == Phase.UNKNOWN
    st = advance(WardState(Phase.CHOICE), a)
    assert st.phase == Phase.WARD and advance(st, b).phase == Phase.WARD
    for dt in (0, 0.079, 1.51, float("nan")):
        assert twin_approach(a, b, dt) is None
    assert twin_approach(a, reader(twins(13)), 0.1) is None


@pytest.mark.parametrize(
    "event",
    [
        dict(free=(450, 439)),
        dict(occupied=(450, 439)),
        dict(ready=True),
        dict(hand=True),
        dict(arc=0.35),
        dict(arc=0),
        dict(arc=None),
        dict(start_y=225),
        dict(discharge_y=124),
        dict(injury=True),
        dict(choice=True),
        dict(ward=False),
        dict(twins=None),
    ],
)
def test_competing_signal_or_old_prompt_cannot_select_twin(reader, event):
    a = reader(twins())
    for pair in ((a, replace(a, **event)), (replace(a, **event), a)):
        assert twin_approach(*pair, 0.33) is None


def test_twin_layout_requires_consistent_lateral_pair(reader):
    for frame in (
        twins(dy=13),
        twins(dx=-222),
        _paint(twins(), "busy", dy=61),
        _paint(twins(), "free", dy=61),
        _paint(twins(), "hand"),
        _paint(_frame(), "free", dx=-290),
    ):
        assert reader(frame).twins is None


def test_early_notice_or_falling_arc_invalidates_episode():
    premature = advance(_treating(), replace(_TAKEN, discharge_y=201))
    assert not advance(premature, _DONE).offer_respawn
    healing = advance(_treating(), replace(_TAKEN, arc=0.60))
    assert healing.phase == Phase.HEALING
    lost = advance(healing, replace(_TAKEN, arc=0.53))
    assert lost.phase == Phase.UNKNOWN
    assert not advance(lost, _DONE).offer_respawn

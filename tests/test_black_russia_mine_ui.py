"""Synthetic geometric patterns. No captured controls, IDs, glyphs or device connection."""

from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pytest

from scripts.pilot.black_russia_mine_ui import (
    MineUI,
    Observation,
    confirm_phase,
    handoff,
    returned_to_ore,
)

SOURCES = {
    "1019-inside-end": "foreman",
    "1022-tutorial-0-current": "tour_locker",
    "1022-tutorial-1-current": "tour_dig",
    "1022-tutorial-2-current": "tour_belt",
    "1023-foreman-end": "take_shift",
    "1025-locker-end": "locker",
    "1030-outfit-end": "find_ore",
    "1040-spot-end": "digging",
    "1041-metal-end": "meter",
    "1048-tap-end": "carry",
    "1065-receipt-end": "receipt",
}
LABELS = {
    "foreman": "Да",
    "tour_locker": "Далее",
    "tour_dig": "Далее",
    "tour_belt": "Далее",
    "take_shift": "За работу!",
    "receipt": "Хорошо",
}


def pattern(f, box, seed):
    x, y, u, v = box
    blocks = np.random.default_rng(seed).integers(
        0, 2, ((v - y) // 4, (u - x) // 4), dtype=np.uint8
    )
    f[y:v, x:u] = cv2.resize(245 * blocks, (u - x, v - y), interpolation=cv2.INTER_NEAREST)[
        :, :, None
    ]


def counter(f, bars):
    pattern(f, (77, 419, 152, 480), 18)
    for i, side in enumerate(bars):
        x = 176 + i * 17
        f[437:441, x : x + 14] = 240
        left = x if side == "l" else x + 10
        f[437:459, left : left + 4] = 240
    end = 198 + 17 * (len(bars) - 1)
    pattern(f, (end, 430, end + 26, 464), 19)


def frame(phase, bars="l", *, zone=(700, 930), pointer=500):
    f = np.zeros((1080, 1920, 3), np.uint8)
    index = list(SOURCES.values()).index(phase)
    if phase in LABELS:
        pattern(f, (633, 750, 1042, 807), 40)
        pattern(f, (633, 831, 1750, 874 if phase == "receipt" else 950), 50 + index)
        pattern(f, (1424, 969, 1796, 1059), 70 if phase.startswith("tour_") else 71 + index)
    elif phase == "meter":
        pattern(f, (1465, 606, 1626, 814), 20)
        pattern(f, (1796, 38, 1844, 94), 21)
        f[332:390, zone[0] : zone[1]] = (14, 167, 13)
        f[326:395, pointer : pointer + 13] = (19, 40, 211)
    else:
        pattern(f, (1478, 266, 1645, 297), 1)
        task = {"locker": 2, "find_ore": 3, "digging": 3, "carry": 4}[phase]
        pattern(f, (1478, 308, 1739, 363), task)
        if phase == "digging":
            pattern(f, (849, 574, 1070, 608), 6)
        else:
            pattern(f, (80, 550, 144, 642), 5)
    if phase in ("find_ore", "carry", "receipt") and bars:
        counter(f, bars)
    return f


@pytest.fixture(scope="module")
def ui():
    return MineUI(lambda stem: frame(SOURCES[stem]))


def test_rebuild_from_folder_keeps_only_crops(monkeypatch):
    seen = []

    def data(path):
        seen.append(path.name)
        return cv2.imencode(".png", frame(SOURCES[path.stem]))[1].tobytes()

    monkeypatch.setattr(Path, "read_bytes", data)
    profile = MineUI.from_folder(Path("local"))
    assert sorted(seen) == sorted(s + ".png" for s in SOURCES)
    assert profile.read(frame("find_ore"), t=1).phase == "find_ore"
    monkeypatch.setattr(Path, "read_bytes", lambda self: b"")
    with pytest.raises(ValueError):
        MineUI.from_folder(Path("local"))


@pytest.mark.parametrize("phase", SOURCES.values())
def test_confirm_all_phases_and_only_dialogs_have_button_metadata(ui, phase):
    a = ui.read(frame(phase), t=0)
    b = ui.read(frame(phase), t=0.4)
    assert a.phase == b.phase == phase and a.score > 0.99
    assert confirm_phase(a, b) is b
    assert a.label == LABELS.get(phase) and a.xpath is None
    if phase in LABELS:
        x, y, u, v = a.action_roi
        assert 1420 < x < u < 1800 and 964 < y < v < 1065
    else:
        assert a.action_roi is None
    assert (a.meter is not None) == (phase == "meter")


@pytest.mark.parametrize("phase", LABELS)
def test_missing_title_response_or_sentence_end_is_unknown(ui, phase):
    assert ui.read(frame(phase) // 5, t=1).phase == "unknown"
    for area in (
        np.s_[750:807, 633:1042],
        np.s_[969:1060, 1420:1800],
        np.s_[831:950, 1140:1750] if phase != "tour_belt" else np.s_[916:950, 630:775],
    ):
        f = frame(phase)
        f[area] = 0
        q = ui.read(f, t=1)
        assert q.phase == "unknown" and q.label is None and q.action_roi is None


def test_receipt_ignores_all_personalised_lines(ui):
    f = frame("receipt")
    f[874:955, 617:1800] = 255
    assert ui.read(f, t=1).phase == "receipt"
    f[831:874, 635:1723] = 0
    assert ui.read(f, t=2).phase == "unknown"


def test_identical_next_buttons_do_not_confirm_a_different_slide(ui):
    a, b = ui.read(frame("tour_locker"), t=0), ui.read(frame("tour_dig"), t=0.3)
    assert a.label == b.label and a.action_roi == b.action_roi
    assert confirm_phase(a, b) is None


def test_ambiguous_templates_and_overlapping_surfaces_decline(ui):
    ambiguous = MineUI(lambda stem: frame("locker" if stem == "1048-tap-end" else SOURCES[stem]))
    assert ambiguous.read(frame("locker"), t=0).phase == "unknown"
    for other in ("foreman", "meter", "digging"):
        f = np.maximum(frame("find_ore"), frame(other))
        assert ui.read(f, t=0).phase == "unknown"


@pytest.mark.parametrize("phase", ["locker", "carry", "find_ore"])
def test_hidden_controls_dim_overlay_or_wrong_objective_decline(ui, phase):
    f = frame(phase)
    assert ui.read(f // 6, t=1).phase == "unknown"
    f[550:642, 80:144] = 0
    assert ui.read(f, t=1).phase == "unknown"
    f[574:608, 849:1070] = frame("digging")[574:608, 849:1070]
    assert ui.read(f, t=1).phase == ("digging" if phase == "find_ore" else "unknown")


def test_meter_pair_requires_valid_geometry_and_the_same_two_boundaries(ui):
    a = ui.read(frame("meter"), t=0)
    b = ui.read(frame("meter", pointer=840), t=0.5)
    assert a.meter.x != b.meter.x and a.meter.zone == (700, 929)
    assert confirm_phase(a, b) is b
    for changed in (dict(left=930), dict(t=0.1), dict(score=0.6), dict(x=float("nan"))):
        assert confirm_phase(a, replace(b, meter=replace(b.meter, **changed))) is None
    for changed in [(701, 930), (700, 931)]:
        assert confirm_phase(a, ui.read(frame("meter", zone=changed), t=0.5)) is None
    hidden = frame("meter", pointer=700)
    assert ui.read(hidden, t=0.5).phase == "unknown"
    assert ui.read(np.maximum(hidden, frame("find_ore") // 8), t=0.5).phase == "unknown"


def test_malformed_frame_calibration_and_times_do_not_confirm(ui):
    good = frame("locker")
    for f in (None, good[::2], good[:, :, 0], np.float32(good), np.zeros_like(good)):
        assert ui.read(f, t=0).phase == "unknown"
        with pytest.raises(ValueError):
            MineUI(lambda _: f)
    for t in (None, -1, True, float("nan"), float("inf"), 1e180, 2**65):
        assert ui.read(good, t=t).phase == "unknown"
    a = ui.read(good, t=1)
    huge = replace(a, t=2**53)
    assert confirm_phase(huge, huge) is None
    for b in (
        None,
        a,
        replace(a, t=0),
        replace(a, t=1.07),
        replace(a, t=3.1),
        replace(a, t=1.4, score=0.93),
    ):
        assert confirm_phase(a, b) is None
    for t in (1.08, 3.0):
        assert confirm_phase(a, replace(a, t=t))
    assert confirm_phase(Observation("unknown", 0), Observation("unknown", 0.2)) is None


def pair(ui, phase, t, bars):
    return tuple(ui.read(frame(phase, bars), t=t + dt) for dt in (0, 0.25))


@pytest.mark.parametrize("bars", ["r", "rrl", "lrll"])
def test_handoff_needs_counter_change_and_objective_reset(ui, bars):
    initial = pair(ui, "carry", 0, "l")
    final = pair(ui, "find_ore", 2, bars)
    result = handoff(initial, final)
    assert result.kind == "hud_changed" and 0.14 <= result.score <= 1
    assert returned_to_ore(initial, final)
    assert "_hud" not in repr(final)
    assert handoff(initial, pair(ui, "carry", 1, bars)).kind == "unconfirmed"
    assert handoff(initial, pair(ui, "find_ore", 1, "l")).kind == "unconfirmed"


def test_explicit_first_receipt_can_stand_alone_without_an_amount(ui):
    initial = pair(ui, "carry", 0, None)
    result = handoff(initial, pair(ui, "receipt", 2, None))
    assert result.kind == "receipt" and result.score is None
    assert handoff(initial, pair(ui, "find_ore", 2, "r")).kind == "unconfirmed"


def test_context_separates_a_return_from_the_initial_quest_without_double_counting(ui):
    end = pair(ui, "find_ore", 4, "l")
    receipt = pair(ui, "receipt", 0, "l")
    assert returned_to_ore(receipt, end)
    assert handoff(receipt, end).kind == "unconfirmed"
    for phase in ("locker", "carry", "find_ore", "meter", "digging"):
        assert not returned_to_ore(pair(ui, phase, 0, "l"), end)
    assert not returned_to_ore(receipt, pair(ui, "find_ore", 10, "l"))
    assert not returned_to_ore(None, end)
    assert not returned_to_ore(receipt, end[:1])


@pytest.mark.parametrize("cells", [(), (2,), (0,) * 80, (71,) * 80, (float("nan"),) * 80])
def test_bad_counter_descriptor_cannot_supply_a_change(ui, cells):
    start = pair(ui, "carry", 0, "l")
    end = tuple(replace(q, _hud=cells) for q in pair(ui, "find_ore", 1, "r"))
    assert not returned_to_ore(start, end)
    assert handoff(start, end).score is None


def test_handoff_is_conservative_about_corruption_instability_and_order(ui):
    start = pair(ui, "carry", 0, "l")
    end = pair(ui, "find_ore", 2, "r")
    for area in (np.s_[419:480, 77:152], np.s_[430:464, 198:224], np.s_[435:460, 176:191]):
        f = frame("find_ore", "r")
        f[area] = 0
        after = [ui.read(f, t=t) for t in (2, 2.25)]
        assert confirm_phase(*after).phase == "find_ore"
        assert handoff(start, after).score is None
    unstable = ui.read(frame("find_ore", "lll"), t=2.3)
    for bad in (
        None,
        [],
        end[:1],
        end[::-1],
        (end[0], unstable),
        pair(ui, "find_ore", 0.25, "r"),
        pair(ui, "find_ore", 10, "r"),
    ):
        assert handoff(start, bad).kind == "unconfirmed"
    assert handoff(end, start).kind == "unconfirmed"

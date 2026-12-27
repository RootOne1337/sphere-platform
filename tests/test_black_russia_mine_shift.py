"""Synthetic controls only. No local game profiles or capture tools required."""

from dataclasses import replace

import cv2
import numpy as np
import pytest

from scripts.pilot.black_russia_meter import Reading
from scripts.pilot.black_russia_mine_shift import (
    DoorCue,
    LockerCue,
    MineDoor,
    ShiftReader,
    ShiftState,
    Sight,
    advance,
)
from scripts.pilot.black_russia_mine_target import Target
from scripts.pilot.black_russia_mine_ui import MineUI, Observation


def pin(**updates):
    return replace(Target("ore", 985, 542, 20, 0.995, 0.99, False, "pin"), **updates)


def view(phase, t, *, target=None, score=0.995, locker=None):
    if phase == "door":
        return Sight(Observation("unknown", t), door=DoorCue(947, 445, score, 2400))
    meter = Reading(t, 985, 727, 910, score) if phase == "meter" else None
    return Sight(Observation(phase, t, score, meter), target=target, locker=locker)


def pair(state, phase, **kwargs):
    t = 0 if state.last_t is None else state.last_t + 0.25
    a = advance(state, view(phase, t, **kwargs))
    assert a.action is a.action_roi is a.event is None
    return advance(a.state, view(phase, t + 0.25, **kwargs))


def through(*phases):
    state = ShiftState()
    for phase in phases:
        state = pair(state, phase).state
        assert state.phase == phase and not state.review
    return state


def active():
    return through("take_shift", "locker", "find_ore")


def marked():
    return paired_marker(active()).state


def paired_marker(state, a=None, b=None):
    t = state.last_t
    candidate = advance(state, view("find_ore", t + 0.25, target=a or pin())).state
    return advance(candidate, view("find_ore", t + 0.50, target=b or pin()))


def test_tour_acceptance_and_later_extraction_are_distinct():
    state = ShiftState()
    steps = [
        ("door", "door_seen", None),
        ("foreman", "tour_offered", "Да"),
        ("tour_locker", "locker_explained", "Далее"),
        ("tour_dig", "dig_explained", "Далее"),
        ("tour_belt", "belt_explained", "Далее"),
        ("take_shift", "shift_offered", "За работу!"),
        ("locker", "shift_accepted", None),
        ("find_ore", "ore_assigned", None),
    ]
    for phase, event, label in steps:
        result = pair(state, phase)
        assert result.events == (event,)
        assert result.action == label and result.action_roi == Observation(phase, 0).action_roi
        assert result.state.entry_confirmed == (phase != "door")
        repeated = pair(result.state, phase)
        assert repeated.action is repeated.action_roi is repeated.event is None
        assert repeated.events == ()
        state = repeated.state
    assert not state.marker_seen
    first = paired_marker(state)
    assert first.event == "first_marker" and first.target == pin() and first.metres == 20
    repeat = paired_marker(first.state)
    assert repeat.event is None and repeat.target == pin()
    next_step = pair(repeat.state, "digging")
    assert next_step.events == ("dig_ready",) and next_step.action is None
    meter = pair(next_step.state, "meter")
    assert meter.events == ("meter_visible",) and meter.action is None
    stopped = pair(meter.state, "take_shift")
    assert stopped.reason == "finished" and stopped.action is None


def test_offer_can_start_a_trace_without_claiming_entry_or_tour():
    result = pair(ShiftState(), "take_shift")
    assert result.event == "shift_offered" and not result.state.entry_confirmed
    assert result.action_roi == (1505, 992, 1700, 1040)
    assert result.state.phase == "take_shift"
    assert pair(result.state, "unknown").event is None


def test_first_marker_can_arrive_with_assignment():
    result = paired_marker(through("take_shift", "locker"))
    assert result.events == ("ore_assigned", "first_marker")
    assert result.target == pin() and result.state.marker_seen


@pytest.mark.parametrize(
    ("history", "jump"),
    [
        ((), "locker"),
        ((), "find_ore"),
        ((), "digging"),
        ((), "meter"),
        ((), "tour_belt"),
        (("door",), "take_shift"),
        (("foreman",), "take_shift"),
        (("foreman",), "tour_dig"),
        (("foreman", "tour_locker"), "foreman"),
        (("take_shift",), "find_ore"),
        (("take_shift", "locker"), "take_shift"),
        (("take_shift", "locker", "find_ore"), "meter"),
    ],
)
def test_no_skipped_or_reversed_stage_can_issue_an_action(history, jump):
    result = pair(through(*history), jump)
    assert result.reason == "out_of_order"
    assert result.state.review and result.action is result.action_roi is result.target is None
    assert pair(result.state, "foreman").action is None


@pytest.mark.parametrize("phase", ["carry", "receipt", "leave", "refused"])
def test_other_task_is_a_hard_stop(phase):
    result = advance(active(), view(phase, 2))
    assert result.state.review and result.reason == "other_task"
    assert result.event is None


def test_operator_decline_latches_without_an_extra_press():
    state = advance(ShiftState(), view("take_shift", 0)).state
    result = advance(state, view("take_shift", 0.3), declined=True)
    assert result.reason == "declined" and result.action is None
    assert pair(result.state, "locker").event is None
    assert pair(result.state, "take_shift").action is None


@pytest.mark.parametrize("bad", [None, True, -1, float("nan"), float("inf"), "1", 2**54])
def test_bad_clocks_latch_review(bad):
    assert advance(ShiftState(), view("foreman", bad)).state.review


def test_gap_duplicate_stale_and_fast_samples():
    start = advance(ShiftState(), view("foreman", 1)).state
    for t in (0.99, 3.01):
        stopped = advance(start, view("foreman", t))
        assert stopped.reason == "capture_gap" and stopped.action is None
    dup = advance(start, view("foreman", 1))
    assert dup.reason == "duplicate" and advance(dup.state, view("foreman", 1.3)).action is None
    for t in (1.01, 1.04, 1.07):
        fast = advance(start, view("foreman", t))
        assert fast.reason == "too_soon" and fast.action is None
        start = fast.state
    assert advance(start, view("foreman", 1.1)).action == "Да"


@pytest.mark.parametrize(
    "bad",
    [
        view("unknown", 0.25),
        view("take_shift", 0.25, score=0.93),
        view("take_shift", 0.25, score=float("nan")),
        view("take_shift", 0.25, score=True),
    ],
)
def test_bad_frame_breaks_pair_and_never_licenses_a_duplicate(bad):
    s = advance(ShiftState(), view("take_shift", 0)).state
    s = advance(s, bad).state
    assert advance(s, view("take_shift", 0.5)).action is None
    s = advance(s, view("take_shift", 0.5)).state
    s = advance(s, view("take_shift", 0.75)).state
    assert pair(advance(s, view("unknown", 1)).state, "take_shift").action is None


def test_caption_animation_requires_continuous_sampling_and_a_bounded_wait():
    s = through("foreman", "tour_locker", "tour_dig")
    for _ in range(16):
        s = advance(s, view("unknown", s.last_t + 1)).state
        assert not s.review
    assert pair(s, "tour_belt").action == "Далее"
    for _ in range(3):
        s = advance(s, view("unknown", s.last_t + 1)).state
    assert s.review_reason == "lost_scene"
    s = through("take_shift")
    for _ in range(11):
        s = advance(s, view("unknown", s.last_t + 1)).state
    assert s.review_reason == "lost_scene" and pair(s, "locker").event is None


@pytest.mark.parametrize(
    "changes",
    [
        {"metres": None},
        {"metres": 0},
        {"digit_score": 0.93},
        {"score": 0.89},
        {"evidence": "ore_zone", "metres": None},
        {"x": 1860},
        {"clipped": True},
    ],
)
def test_unusable_ore_evidence_does_not_unlock_digging(changes):
    result = paired_marker(active(), pin(**changes), pin(**changes))
    assert result.target is result.metres is None
    assert not result.state.marker_seen
    assert pair(result.state, "digging").reason == "missing_marker"


def test_repeated_edge_distance_is_not_an_on_screen_target():
    result = paired_marker(active(), pin(x=1853, clipped=True), pin(x=1853, clipped=True))
    assert result.reason == "range_only" and result.metres == 20
    assert result.target is None and not result.state.marker_seen
    result = paired_marker(result.state)
    lost = pair(result.state, "find_ore")
    assert lost.target is lost.metres is None and lost.state.marker_seen
    assert pair(lost.state, "digging").event == "dig_ready"


def test_marker_motion_reuse_disagreement_and_conflict():
    same = pin()
    for a, b in ((same, same), (pin(), pin(x=992)), (pin(), pin(metres=19))):
        assert paired_marker(active(), a, b).target is None
    assert paired_marker(active(), pin(kind="belt")).reason == "conflicting_target"
    assert paired_marker(active(), pin(metres=True)).reason == "conflicting_target"
    bad = view("take_shift", 0, target=pin())
    assert advance(ShiftState(), bad).state.review


@pytest.mark.parametrize("middle", [None, pin(digit_score=0.81), pin(x=1024), pin(metres=18)])
def test_fast_intermediate_marker_loss_preserves_assignment_not_target(middle):
    s = through("take_shift", "locker")
    t = s.last_t + 0.1
    s = advance(s, view("find_ore", t, target=pin())).state
    s = advance(s, view("find_ore", t + 0.03, target=middle)).state
    result = advance(s, view("find_ore", t + 0.11, target=pin()))
    assert result.events == ("ore_assigned",) and result.target is None
    assert paired_marker(result.state).event == "first_marker"


def test_meter_zone_change_breaks_meter_pair():
    s = pair(marked(), "digging").state
    t = s.last_t + 0.15
    s = advance(s, view("meter", t)).state
    later = Sight(Observation("meter", t + 0.2, 0.995, Reading(t + 0.2, 815, 390, 535, 0.995)))
    assert advance(s, later).reason == "unstable"


def test_portal_cannot_override_a_live_dialogue_or_jump():
    door = DoorCue(950, 470, 0.98, 2300)
    conflict = replace(view("foreman", 0.2), door=door)
    assert advance(ShiftState(), conflict).reason == "conflicting_door"
    s = advance(ShiftState(), view("door", 0)).state
    assert advance(s, replace(view("door", 0.25), door=replace(door, x=1003))).event is None


def test_locker_badge_needs_two_fresh_similar_observations():
    s = through("take_shift")
    cue = LockerCue(1039, 485, 50)
    s = advance(s, view("locker", 0.5, locker=cue)).state
    good = advance(s, view("locker", 0.75, locker=replace(cue, x=1044)))
    assert good.locker.x == 1044 and good.event == "shift_accepted" and good.action is None
    for other in (None, cue, replace(cue, x=1080), replace(cue, height=70)):
        result = advance(s, view("locker", 0.75, locker=other))
        assert result.locker is None and result.event == "shift_accepted"
    assert advance(s, view("find_ore", 0.75, locker=cue)).reason == "conflicting_locker"


def door_image():
    image = np.zeros((1080, 1920, 3), np.uint8)
    rng = np.random.default_rng(8)
    pattern = np.repeat(np.repeat(rng.integers(0, 2, (5, 18), np.uint8), 4, 0), 4, 1)
    image[435:455, 911:983, 0] = pattern * 155
    image[460:510, 916:978] = (142, 80, 87)
    return image


def test_door_requires_one_known_title_and_portal_below_it():
    image = door_image()
    door = MineDoor.calibrate(image)
    assert door(image).x == 947 and door(image).y == 445
    assert door(image[::-1]) is None and door(image[:720]) is None
    title_only = image.copy()
    title_only[460:] = 0
    assert door(title_only) is None
    with pytest.raises(ValueError):
        MineDoor.calibrate(title_only)
    duplicate = image.copy()
    duplicate[400:530, 1080:1240] = image[400:530, 867:1027]
    assert door(duplicate) is None
    image[430:457] = 0
    assert door(image) is None


@pytest.mark.parametrize("center", [(-1, 500), (940, 900), (True, 400), (900,), None])
def test_invalid_portal_reference(center):
    with pytest.raises(ValueError):
        MineDoor.calibrate(door_image(), center)


def synthetic_reference(stem):
    seed = sum(i * ord(c) for i, c in enumerate(stem))
    return np.random.default_rng(seed).integers(0, 256, (1080, 1920, 3), np.uint8)


def test_native_reader_uses_mine_ui_and_separates_locker_from_ore():
    ui = MineUI(synthetic_reference)
    calls = []

    def targets(frame, expected):
        calls.append(expected)
        return pin()

    reader = ShiftReader(ui, targets, MineDoor.calibrate(door_image()))
    blank = np.zeros((1080, 1920, 3), np.uint8)
    for frame in (None, blank, blank[:720], blank[:, :, 0], blank.astype(np.uint16)):
        assert reader.read(frame, t=0).phase == "unknown"
    assert reader.read(door_image(), t=0.1).phase == "door"
    locker = synthetic_reference("1025-locker-end")
    frame = blank.copy()
    frame[266:365, 1478:1739] = locker[266:365, 1478:1739]
    frame[550:642, 80:144] = locker[550:642, 80:144]
    cv2.ellipse(frame, (990, 490), (39, 50), 0, 0, 360, (230, 99, 15), -1)
    frame[462:520, 972:1008] = (239, 185, 188)
    frame[465:481, 964:1016] = (239, 185, 188)
    assert reader.read(frame, t=0.2).locker == LockerCue(990, 490, 101)
    frame[430:560, 1100:1200] = frame[430:560, 940:1040]
    assert reader.read(frame, t=0.4).locker is None and not calls
    ore = synthetic_reference("1030-outfit-end")
    frame[308:363, 1478:1739] = ore[308:363, 1478:1739]
    result = reader.read(frame, t=0.6)
    assert result.target == pin() and result.locker is None and calls == ["ore"]


def test_native_offer_needs_the_title_whole_text_and_button_in_two_frames():
    reader = ShiftReader(MineUI(synthetic_reference), None)
    title = synthetic_reference("1019-inside-end")
    offer = synthetic_reference("1023-foreman-end")
    offer[750:807, 633:1042] = title[750:807, 633:1042]
    assert reader.read(offer, t=0).phase == "take_shift"
    for region in [(750, 807, 633, 1042), (877, 916, 1050, 1240), (992, 1040, 1505, 1700)]:
        partial = offer.copy()
        y1, y2, x1, x2 = region
        partial[y1:y2, x1:x2] = 0
        first = advance(ShiftState(), reader.read(offer, t=0)).state
        unknown = advance(first, reader.read(partial, t=0.3))
        assert unknown.reason == "unknown" and unknown.action is None
        fresh = advance(unknown.state, reader.read(offer, t=0.6))
        assert fresh.action is None and fresh.event is None

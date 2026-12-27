"""Offline ward planner tests using artificial stencils and deterministic clocks."""

from dataclasses import replace

import cv2
import numpy as np
import pytest

from scripts.pilot.black_russia_ward import _REFERENCES, Evidence, Phase, WardReader, _features
from scripts.pilot.black_russia_ward_plan import (
    Action,
    Gesture,
    Observation,
    PlanState,
    WardPlanner,
    observe,
    step,
)

A, B = b"left", b"right"
ROOM = Evidence(arc=0.17, ward=True)
TWINS = Evidence(arc=0.17, ward=True, twins=((451, 441), (1415, 437)))
FREE = Evidence(arc=0.17, free=(1040, 438))
READY = Evidence(arc=0.17, free=(756, 455), hand=True, ready=True)
BUSY = Evidence(arc=0.19, occupied=(756, 455), hand=True, start_y=235)
HEAL = replace(BUSY, arc=0.6, start_y=None)
DONE = Evidence(arc=1.0, free=(756, 455), hand=True, discharge_y=235)


def pair(v, state=None, marks=(A,), dt=0.5):
    state = state or PlanState()
    t = 0 if state.last is None else state.last + 0.5
    first = step(state, Observation(t, v, marks))
    assert first.action is None
    return step(first.state, Observation(t + dt, v, marks))


def one(state, v, marks=(A,), dt=0.5):
    return step(state, Observation(state.last + dt, v, marks))


def test_two_clean_twins_choose_left_once_then_reacquire_single_before_treatment():
    left = pair(TWINS, marks=(A, B))
    assert left.action == Action.LEFT and left.bed == (451, 441)
    assert left.gesture == Gesture((296, 850), (180, 745), 564)
    waiting = pair(TWINS, left.state, (A, B))
    assert not waiting.action and not waiting.state.review
    request = pair(READY, waiting.state)
    assert request.action == Action.TREAT and request.bed == READY.free
    assert request.gesture == Gesture((1406, 948))
    stale = pair(READY, request.state)
    assert stale.action is None and stale.reason == "await_start"
    assert stale.state.emitted == (Action.LEFT, Action.TREAT)


def test_same_screen_position_cannot_switch_to_other_bed():
    selected = pair(TWINS, marks=(A, B))
    result = one(selected.state, READY, (B,))
    assert result.reason == "changed_bed" and not result.gesture and result.bed is None
    assert pair(READY, result.state).state.review == "changed_bed"


@pytest.mark.parametrize(
    "event",
    [
        replace(TWINS, hand=True),
        replace(TWINS, free=(821, 447)),
        replace(TWINS, arc=0.35),
        replace(TWINS, arc=None),
        replace(TWINS, arc=float("nan")),
        replace(TWINS, twins=((451, 444), (1415, 437))),
        replace(TWINS, twins=((700, 441), (1415, 437))),
        replace(TWINS, ward=False),
        replace(TWINS, start_y=0),
        replace(TWINS, discharge_y=235),
        replace(TWINS, injury=True),
        replace(TWINS, occupied=(844, 433)),
    ],
)
def test_conflicting_twin_evidence_refuses(event):
    assert pair(event, marks=(A, B)).state.review


@pytest.mark.parametrize("marks", [(), (A,), (A, A), (B, A)])
def test_twins_need_both_distinct_ordered_identifiers(marks):
    first = step(PlanState(), Observation(0, TWINS, (A, B)))
    assert one(first.state, TWINS, marks).state.review


def test_both_twin_positions_are_required_within_eight_pixels():
    first = step(PlanState(), Observation(0, TWINS, (A, B)))
    for i in range(2):
        pts = list(TWINS.twins)
        x, y = pts[i]
        pts[i] = (x + 9, y)
        assert one(first.state, replace(TWINS, twins=tuple(pts)), (A, B)).state.review
        pts[i] = (x + 8, y)
        assert one(first.state, replace(TWINS, twins=tuple(pts)), (A, B)).action == Action.LEFT


def test_single_room_motion_is_bounded_and_static_frames_never_repeat_it():
    lateral = pair(ROOM, marks=())
    assert lateral.gesture == Gesture((296, 850), (405, 739), 575)
    idle = pair(ROOM, lateral.state, ())
    assert idle.action is None
    nudge = pair(FREE, idle.state)
    assert nudge.gesture == Gesture((296, 850), (309, 700), 201)
    stale = pair(FREE, nudge.state)
    assert stale.reason == "await_progress" and stale.action is None
    nudge2 = pair(replace(FREE, free=(1026, 441)), stale.state)
    assert nudge2.action == Action.NUDGE
    limit = pair(replace(FREE, free=(1012, 444)), nudge2.state)
    assert limit.action is None and limit.reason == "nudge_limit"
    ready = pair(replace(READY, free=(1010, 450)), limit.state)
    assert ready.action == Action.TREAT
    assert ready.state.emitted == (Action.LATERAL, Action.NUDGE, Action.NUDGE, Action.TREAT)


def test_no_stale_pair_after_motion_and_no_reversal_to_twins():
    left = pair(TWINS, marks=(A, B))
    first = one(left.state, READY)
    assert first.action is None and first.gesture is None
    assert one(first.state, READY).action == Action.TREAT
    nudge = pair(FREE)
    assert one(nudge.state, TWINS, (A, B)).state.review


@pytest.mark.parametrize(
    "bad",
    [
        replace(READY, arc=1.0),
        replace(READY, arc=0.35),
        replace(READY, arc=0),
        replace(READY, ready=False),
        replace(READY, hand=False),
        replace(READY, ward=True, start_y=235),
        replace(READY, discharge_y=20),
        replace(READY, choice=True),
        replace(READY, free=(366, 455)),
    ],
)
def test_unsafe_single_prompt_stops(bad):
    assert pair(bad).state.review


def test_hand_must_be_continuously_present_and_health_stable():
    start = step(PlanState(), Observation(0, replace(FREE, free=(762, 455)), (A,)))
    hand = one(start.state, READY)
    assert hand.action is None
    assert one(hand.state, READY).action == Action.TREAT
    assert one(hand.state, replace(READY, free=(770, 455))).action is None
    assert one(hand.state, replace(READY, arc=0.22)).action is None


def test_nudge_bounds_hold_for_both_frames_but_pair_approach_is_wider():
    first = step(PlanState(), Observation(0, replace(FREE, free=(758, 455)), (A,)))
    assert first.state.review == "outside_approach"
    assert not one(first.state, replace(FREE, free=(762, 455))).action
    after_left = pair(TWINS, marks=(A, B))
    result = pair(replace(FREE, free=(756, 455)), after_left.state)
    assert result.action == Action.NUDGE


@pytest.mark.parametrize("delta", [0.01, 0.079, 1.51, 2.1, 4.5])
def test_action_pairs_expire(delta):
    assert pair(READY, dt=delta).action is None


@pytest.mark.parametrize("at", [-1, False, float("nan"), float("inf"), 5.0, 0.0])
def test_invalid_clock_replay_or_gap_requires_review(at):
    first = step(PlanState(), Observation(0, READY, (A,)))
    bad = step(first.state, Observation(at, READY, (A,)))
    assert bad.state.review and bad.action is None


def test_early_and_late_timeouts_stop_the_episode():
    result = pair(ROOM, marks=())
    for _ in range(7):
        result = one(result.state, ROOM, (), dt=4)
    assert result.state.review == "episode_timeout"
    result = one(pair(READY).state, BUSY)
    for _ in range(37):
        result = one(result.state, HEAL, dt=4)
    assert result.state.review == "episode_timeout"


def test_only_growing_busy_bed_then_two_discharge_messages_produce_one_offer():
    request = pair(READY)
    start = one(request.state, BUSY)
    assert start.phase == Phase.TREATING
    healing = one(start.state, HEAL, dt=3.78)
    assert healing.phase == Phase.HEALING
    still_busy = one(healing.state, replace(HEAL, arc=1.0))
    assert not still_busy.offer_respawn and not still_busy.action
    released = one(still_busy.state, replace(DONE, discharge_y=None))
    assert released.phase == Phase.AWAIT_NOTICE and not released.offer_respawn
    first = one(released.state, DONE)
    assert not first.offer_respawn
    result = one(first.state, replace(DONE, discharge_y=202), dt=1.547)
    assert result.phase == Phase.DISCHARGED and result.offer_respawn
    assert result.action is None and not result.gesture
    assert not one(result.state, DONE).offer_respawn


def test_discharge_confirmation_must_itself_be_a_pair():
    busy = one(pair(READY).state, BUSY)
    heal = one(busy.state, HEAL)
    first = one(heal.state, DONE)
    delayed = one(first.state, DONE, dt=1.56)
    assert not delayed.offer_respawn
    assert one(delayed.state, DONE).offer_respawn
    no_notice = one(first.state, replace(DONE, discharge_y=None))
    assert not one(no_notice.state, DONE).offer_respawn


@pytest.mark.parametrize(
    "event",
    [
        replace(HEAL, arc=0.15),
        replace(HEAL, hand=False),
        replace(HEAL, occupied=(774, 455)),
        replace(HEAL, discharge_y=235),
        replace(DONE, start_y=235, discharge_y=202),
        replace(DONE, arc=0.945),
        replace(DONE, occupied=(756, 455)),
        Evidence(),
    ],
)
def test_unrelated_or_contradictory_evidence_latches_review(event):
    start = one(pair(READY).state, BUSY)
    current = one(start.state, HEAL)
    blocked = one(current.state, event)
    assert blocked.state.review
    assert not pair(DONE, blocked.state).offer_respawn


def test_lost_start_absent_healing_or_missing_identity_cannot_offer_respawn():
    request = pair(READY)
    late = one(request.state, replace(BUSY, start_y=None), dt=3.0)
    assert late.reason == "await_start"
    assert one(late.state, BUSY, dt=2.1).state.review == "no_fresh_start"
    start = one(request.state, BUSY)
    assert one(start.state, DONE).reason == "missing_healing"
    assert one(start.state, replace(DONE, discharge_y=None)).state.review == "missing_healing"
    assert one(start.state, HEAL, (B,)).state.review == "lost_treatment_bed"


def test_injury_and_enabled_choice_are_separately_debounced():
    ack = pair(Evidence(injury=True), marks=())
    assert ack.gesture == Gesture((954, 732))
    assert pair(Evidence(injury=True), ack.state, ()).action is None
    blocked = pair(Evidence(choice=True), ack.state, ())
    assert not blocked.action
    v = Evidence(choice=True)
    enabled = step(blocked.state, Observation(2, v, unlocked=True))
    assert enabled.action is None
    ready = step(enabled.state, Observation(2.5, v, unlocked=True))
    assert ready.action == Action.ICU and ready.gesture == Gesture((1290, 864))
    assert pair(v, ready.state, ()).action is None
    left = pair(TWINS, ready.state, (A, B))
    assert left.action == Action.LEFT
    assert pair(v, marks=()).state.review
    assert pair(ROOM, blocked.state, ()).state.review == "missing_icu"


def _frame():
    frame = np.zeros((1080, 1920, 3), np.uint8)
    cv2.ellipse(frame, (160, 160), (127, 127), 0, 136, 146, (73, 71, 249), 5)
    return frame


def _draw(frame, key, dx=0):
    x, y, x2, y2 = _REFERENCES[key][1]
    h = y2 - y
    if key in ("free", "busy"):
        h = 26
        color = (0, 255, 255)
    else:
        color = (255, 255, 255)
    area = frame[y : y + h, x + dx : x2 + dx]
    rng = np.random.default_rng(list(_REFERENCES).index(key))
    area[rng.random(area.shape[:2]) > 0.60] = color


def _label(frame, x, which):
    _draw(frame, "free", x - 746)
    if which:
        frame[498:516, x + 89 : x + 89 + which] = (0, 255, 255)


@pytest.fixture(scope="module")
def reader():
    # Build artificial calibrations in memory. No game assets or files.
    templates = {}
    for key, (_, rect) in _REFERENCES.items():
        frame = _frame()
        _draw(frame, "free" if key == "word" else key)
        x, y, X, Y = rect
        templates[key] = _features(key, frame[y:Y, x:X])
    return WardReader(templates)


def test_native_pair_tracks_left_id_across_motion(reader):
    twins = _frame()
    _label(twins, 450, 9)
    _label(twins, 1414, 11)
    close = _frame()
    _label(close, 756, 9)
    _draw(close, "hand")
    planner = WardPlanner(reader)
    assert planner.observe(twins, 0).action is None
    assert planner.observe(twins.copy(), 0.61).action == Action.LEFT
    assert not planner.observe(close, 1.3).action
    assert planner.observe(close.copy(), 2).action == Action.TREAT
    other = _frame()
    _label(other, 756, 11)
    _draw(other, "hand")
    assert planner.observe(other, 2.4).state.review == "lost_treatment_bed"


def test_single_reader_rejects_an_extra_label_outside_the_ordinary_band(reader):
    frame = _frame()
    _label(frame, 746, 9)
    _draw(frame, "hand")
    assert reader(frame).ready and not observe(reader, frame, 0).rejection
    _label(frame, 1530, 11)
    assert reader(frame).ready
    assert observe(reader, frame, 0).rejection == "competing_label"


def test_duplicate_bed_numbers_and_missing_digit_stop_selection(reader):
    twins = _frame()
    _label(twins, 450, 9)
    _label(twins, 1414, 9)
    assert observe(reader, twins, 0).rejection == "unreadable_or_duplicate_bed"
    no_number = _frame()
    _label(no_number, 750, None)
    assert observe(reader, no_number, 0).rejection
    assert observe(reader, np.zeros((720, 1280, 3), np.uint8), 0).rejection == "invalid_frame"


def test_choice_red_button_is_independent_of_two_white_captions(reader):
    frame = _frame()
    for key in ("icu", "wait"):
        _draw(frame, key)
    for color, enabled in [((4, 15, 67), False), ((228, 228, 228), False), ((12, 49, 226), True)]:
        frame[846:883, 1112:1143] = color
        v = observe(reader, frame, 0.0)
        assert v.seen.choice and v.unlocked is enabled

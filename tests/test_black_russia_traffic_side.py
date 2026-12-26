from dataclasses import replace

import pytest

from scripts.pilot.black_russia_clearance import Clearance, ObjectBox
from scripts.pilot.black_russia_traffic_side import SideEvidence, SideFrame, assess_side


def make_track(*, side=-1, receding=False):
    if receding:
        geometry = [(150, 250, 600), (108, 182, 552), (78, 131, 524), (57, 96, 500)]
    else:
        geometry = [(19, 78, 470), (31, 88, 480), (45, 102, 490), (68, 128, 505)]
    frames = []
    for i, (gap, width, bottom) in enumerate(geometry):
        x1 = 960 + side * gap
        x2 = x1 + side * width
        label = 2 if receding else (5, 5, 7, 5)[i]
        b = ObjectBox(label, 0.81, min(x1, x2), 427 if receding else 395, max(x1, x2), bottom)
        frames.append(
            SideFrame(120 * i, (b,), 90, 90 + side * 3, side * 10, 25, True, False, False)
        )
    return tuple(frames)


def change(frames, index=-1, **fields):
    seq = list(frames)
    seq[index] = replace(seq[index], **fields)
    return tuple(seq)


def assess(frames):
    return assess_side(frames, now_ms=frames[-1].ms)


@pytest.mark.parametrize("side", [-1, 1])
@pytest.mark.parametrize("receding", [True, False])
def test_review_only_after_two_real_risks_and_four_samples(side, receding):
    frames = make_track(side=side, receding=receding)
    assert [p.boxes[0].risk() for p in frames] == [False, False, True, True]
    assert not assess(frames[:3]).review
    result = assess(frames)
    assert result == SideEvidence("receding" if receding else "opening", side, True)
    # The passive analysis cannot release, filter or consume the original alert.
    guard = Clearance()
    for p in frames:
        alert = guard.update(p.ms, p.boxes, p.speed, skew=p.yaw - p.heading, turn=p.turn)
    assert alert.braking and alert.coast
    assert assess(change(frames, latched=True)).review is False
    assert guard.update(480, [], 0).stop


def test_class_flicker_breaks_old_passing_match_with_identical_geometry():
    frames = make_track()
    same = change(frames, boxes=(replace(frames[-1].boxes[0], label=7),))
    assert assess(frames) == assess(same)
    guard = Clearance()
    for p in same:
        alert = guard.update(p.ms, p.boxes, p.speed, skew=p.yaw - p.heading, turn=p.turn)
    assert alert.coast and not alert.braking and not alert.stop


def test_identical_vehicle_geometry_keeps_one_track_but_nearby_boxes_do_not():
    frames = make_track()
    a = frames[1].boxes[0]
    b = replace(a, label=5, score=0.46)
    c = replace(b, label=7, score=0.61)
    assert assess(change(frames, 1, boxes=(b, c))).review
    for extra in [replace(c, left=c.left - 1), replace(c, label=0), replace(c, label=3)]:
        assert assess(change(frames, 1, boxes=(b, extra))) == SideEvidence()


def test_order_of_vehicle_classes_does_not_change_the_decision():
    frames = make_track()
    a = frames[-1].boxes[0]
    b = replace(a, label=5, score=0.31)
    assert assess(change(frames, boxes=(b, a))) == assess(change(frames, boxes=(a, b)))


def test_primary_speed_and_confidence_are_independent_requirements():
    frames = make_track(receding=True)
    b = frames[-1].boxes[0]
    for q in (
        change(frames, 2, speed=None),
        change(frames, boxes=(replace(b, score=0.40),)),
        change(frames, 1, speed=18),
        change(frames, speed=0),
        change(frames, speed=35),
    ):
        assert assess(q) == SideEvidence("receding", -1, False)


@pytest.mark.parametrize("side", [-1, 1])
def test_no_exemption_for_inward_turn_crossing_or_central_blocker(side):
    f = make_track(side=side)
    assert not assess(change(f, turn=-10 * side)).review
    assert not assess(change(f, turn=0)).review
    assert not assess(change(f, turn=20 * side)).review
    assert not assess(tuple(replace(p, heading=90 - side * 3) for p in f)).review
    assert not assess(tuple(replace(p, heading=90 + side * 1.6) for p in f)).review
    assert assess(change(f, 1, crossing=True)) == SideEvidence("crossing")
    for label in (0, 1, 2, 3, 5, 7, 100):
        blocker = ObjectBox(label, 0.30, 910, 410, 1060, 545)
        for i in range(4):
            q = change(f, i, boxes=(*f[i].boxes, blocker))
            assert not assess(q).review


def test_stationary_clipped_or_missing_track_cannot_be_reviewed():
    f = make_track()
    box = f[-1].boxes[0]
    assert not assess(tuple(replace(p, boxes=(box,)) for p in f)).review
    for i in range(4):
        assert not assess(change(f, i, boxes=())).review
        assert not assess(change(f, i, boxes=(replace(f[i].boxes[0], left=416),))).review
        assert not assess(change(f, i, latched=True)).review
        assert not assess(change(f, i, trusted=False)).review


def test_centre_moves_outward_while_inner_edge_moves_inward():
    f = make_track()
    prev, now = [p.boxes[0] for p in f[-2:]]
    closer = replace(now, left=715, right=939)
    assert closer.left + closer.right < prev.left + prev.right
    assert closer.right > prev.right
    assert not assess(change(f, boxes=(closer,))).review


def test_crossing_vehicle_can_shrink_during_turn():
    f = make_track(receding=True)
    for i, right in enumerate([675, 760, 846, 929]):
        box = f[i].boxes[0]
        changed = replace(box, left=right - (box.right - box.left), right=right)
        f = change(f, i, boxes=(changed,))
    assert not assess(f).review


def test_wrapped_heading_and_abrupt_camera_change():
    f = make_track()
    wrapped = tuple(replace(p, yaw=-179, heading=178) for p in f)
    assert assess(wrapped) == assess(f)
    assert assess(change(f, yaw=93, heading=90)) == SideEvidence()
    assert assess(change(f, heading=85)) == SideEvidence()


@pytest.mark.parametrize("bad_ms", [0, 120, 130, 320, 500])
def test_missing_reordered_or_delayed_sample(bad_ms):
    f = change(make_track(), 2, ms=bad_ms)
    assert assess(f) == SideEvidence()


def test_decision_time_is_required_and_fresh():
    f = make_track()
    assert assess_side(f, now_ms=480).review
    for t in (359, 481, True, None, float("inf")):
        assert assess_side(f, now_ms=t) == SideEvidence()
    for malformed in (None, (), (f[0],), (*f, f[-1]), (*f[:-1], None)):
        assert assess_side(malformed, now_ms=360) == SideEvidence()


def test_invalid_inputs_fail_closed():
    f = make_track()
    box = f[0].boxes[0]
    for values in (
        {"yaw": float("nan")},
        {"heading": float("inf")},
        {"turn": False},
        {"speed": -1},
        {"trusted": 1},
        {"crossing": None},
        {"latched": None},
        {"ms": True},
        {"boxes": (replace(box, score=float("nan")),)},
        {"boxes": (replace(box, left=box.right),)},
        {"boxes": (replace(box, bottom=0),)},
        {"boxes": (box,) * 25},
        {"boxes": (None,)},
    ):
        assert assess(change(f, 0, **values)) == SideEvidence()


def test_fast_approach_can_warn_before_the_current_pixel_threshold():
    other = ObjectBox(2, 0.73, 1200, 452, 1504, 630)
    approaching = [
        ObjectBox(2, 0.67, 939, 416, 980, 444),
        ObjectBox(2, 0.83, 926, 417, 976, 450),
        ObjectBox(2, 0.48, 911, 418, 972, 459),
    ]
    assert not any(b.risk() for b in approaching)
    f = tuple(replace(q, boxes=(b, other)) for q, b in zip(make_track(), approaching))
    assert assess(f) == SideEvidence("closing")
    assert assess(change(f, 1, boxes=())) == SideEvidence()
    assert (
        assess(change(f, 1, boxes=(approaching[1], replace(approaching[1], left=925))))
        == SideEvidence()
    )
    assert assess(change(f, 1, crossing=True)) == SideEvidence("crossing")


def test_growing_object_entering_from_the_side_gets_no_review():
    f = make_track()
    for i, (right, width, bottom) in enumerate([(796, 100, 475), (819, 123, 483), (837, 145, 491)]):
        f = change(f, i, boxes=(ObjectBox(2, 0.86, right - width, 431, right, bottom),))
    assert assess(f[:3]) == SideEvidence("closing")

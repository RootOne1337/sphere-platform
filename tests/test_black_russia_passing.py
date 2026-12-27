"""Synthetic telemetry only. These observations are never movement permissions."""

from copy import deepcopy

import pytest

from scripts.pilot.black_russia_passing import review_passing


def samples():
    rows = [
        dict(
            ms=1234 + i * 120,
            meter="ocr",
            v=20,
            road="watch",
            yaw=5,
            dir=5,
            power=0,
            steer=3,
            cmd=3,
            objects=[],
        )
        for i in range(7)
    ]
    for row, gap, width, bottom in zip(rows[3:6], (22, 52, 126), (92, 161, 416), (470, 520, 671)):
        row["objects"] = [[2, 0.72, 960 - gap - width, 398, 960 - gap, bottom]]
    rows[4]["road"] = "coast"
    rows[5].update(road="brake", v=19, power=-1, cmd=-997)
    rows[5]["objects"][0][0] = 7
    rows[6].update(road="brake", v=17)
    return rows


def extra(rows):
    clocks = [
        dict(seq=i, ts=q["ms"], img=100 + 120 * i, dec=160 + 120 * i) for i, q in enumerate(rows)
    ]
    clocks.append(dict(seq=len(rows), ts=rows[-1]["ms"] + 125, img=1000, dec=1006))
    return dict(clocks=clocks, dial_values=[r["v"] for r in rows] + [6])


def test_exit_does_not_replace_the_terminal_reason_or_prove_contact():
    rows = samples()
    kwargs = extra(rows)
    before = deepcopy((rows, kwargs))
    review = review_passing(rows, status="deck_shock", **kwargs)
    assert before == (rows, kwargs)
    assert review.status == "deck_shock" and review.last_road == "brake"
    p = review.image
    assert (p.side, p.trend) == (-1, "outward_growth")
    assert p.clipped and p.class_changed and p.then_missing
    assert p.earlier_centre is None and not p.turning_view
    assert p.gaps_px == (22, 52, 126) and p.widths_px == (92, 161, 416)
    step = review.speed
    assert step.from_extra_reading and step.power == (-1, 0)
    assert step.speeds == (19, 17, 6) and step.intervals_ms == (120, 125)
    assert step.drop_kmh == 11 and step.exceeds_deck_rule
    assert not any(hasattr(review, k) for k in ("safe", "clear", "collision", "resume"))


def test_window_has_no_hidden_future_or_external_speed():
    rows = samples()
    prefix = review_passing(rows[:6], status=None)
    assert prefix.image.trend == "outward_growth" and not prefix.image.then_missing
    assert prefix.image.earlier_centre is None
    assert review_passing(rows[-4:], status=None).image.earlier_centre is None
    assert review_passing(rows, status="deck_shock").speed is None
    assert review_passing(rows[:5], status=None).image is None


def test_crossing_before_outward_growth_survives_the_final_trend():
    rows = samples()
    rows[1]["objects"] = [[2, 0.75, 917, 384, 1008, 505], [0, 0.28, 920, 383, 940, 488]]
    p = review_passing(rows, status="interrupted").image
    assert p.trend == "outward_growth" and p.earlier_centre is True
    rows[1]["objects"] = [[2, 0.75, 917, 384, 1008]]
    assert review_passing(rows, status="interrupted").image.earlier_centre is None


def test_full_second_of_history_and_a_discontinuity():
    rows = samples()
    prefix = [dict(rows[0], ms=rows[0]["ms"] - 120 * n) for n in range(4, 0, -1)]
    rows = prefix + rows
    assert review_passing(rows, status=None).image.earlier_centre is False
    # 960 ms before the final observation, five observations before the track.
    rows[2]["objects"] = [[2, 0.61, 930, 390, 979, 501]]
    assert review_passing(rows, status=None).image.earlier_centre is True
    rows[3]["ms"] -= 80
    assert review_passing(rows, status=None).image.earlier_centre is None


def test_inward_during_a_turn_and_centre_overlap():
    rows = samples()[:-1]
    for i, r in enumerate(rows[-3:]):
        x = 1260 - i * 45
        r.update(yaw=40 - i * 3, dir=4, objects=[[2, 0.67, x, 415, x + 130 + i * 12, 514 + i * 4]])
    rows[-1]["road"] = "stop"
    result = review_passing(rows, status="road_obstacle")
    assert result.status == "road_obstacle" and result.last_road == "stop"
    assert result.image.trend == "inward_growth" and result.image.side == 1
    assert result.image.turning_view and not result.image.clipped
    rows[-1]["objects"][0][2] = 950
    p = review_passing(rows, status="road_obstacle").image
    assert p.trend == "centre_overlap" and p.side == 0


def test_mirrored_motion_angle_wrap_and_secondary_digits():
    rows = samples()
    for i, r in enumerate(rows[3:6]):
        car = r["objects"][0]
        car[2], car[4] = 1920 - car[4], 1920 - car[2]
        r["yaw"] = 179 if i == 0 else -179
        r["dir"] = 178
    rows[5]["meter"] = "contrast"
    q = review_passing(rows, status="deck_shock", **extra(rows))
    assert q.image.side == 1 and not q.image.turning_view
    assert q.speed is None


@pytest.mark.parametrize(
    "bad",
    [
        "missing",
        "multiple",
        "other",
        "bad_type",
        "small",
        "reversed",
        "gap",
        "crossing",
        "outside",
        "lost",
        "disjoint",
        "direction",
        "angle",
    ],
)
def test_misses_are_not_bridged_or_deduced_from_other_people(bad):
    rows = samples()
    r = rows[4]
    box = r["objects"][0]
    if bad == "missing":
        r["objects"] = []
    if bad == "multiple":
        r["objects"].append(box.copy())
    if bad == "other":
        box[0] = 0
    if bad == "bad_type":
        box[2] = False
    if bad == "small":
        box[1] = 0.42
    if bad == "reversed":
        box[4] = box[2]
    if bad == "gap":
        r["ms"] += 110
    if bad == "crossing":
        r["departure"] = dict(crossing=[[2, 740, 950]])
    if bad == "outside":
        box[5] = 1013
    if bad == "lost":
        rows[6]["road"] = "watch"
    if bad == "disjoint":
        box[2:5] = [1150, 400, 1399]
    if bad == "direction":
        box[4] = 937
    if bad == "angle":
        r["yaw"] = float("nan")
    assert review_passing(rows, status=None).image is None


def test_same_deceleration_can_be_recorded_with_different_commands():
    rows = samples()
    rows.append(dict(ms=rows[-1]["ms"] + 125, meter="ocr", v=6, road="watch", objects=[]))
    brake = review_passing(rows, status="weak_registration")
    assert brake.status == "weak_registration" and brake.speed.exceeds_deck_rule
    assert not brake.speed.from_extra_reading and brake.speed.power == (-1, 0)
    rows[5].update(power=0, cmd=3)
    coast = review_passing(rows, status="axis_shift")
    assert coast.status == "axis_shift" and coast.speed.power == (0, 0)
    assert coast.speed.exceeds_deck_rule
    rows[-1]["v"] = 16
    assert not review_passing(rows, status="deck_shock").speed.exceeds_deck_rule


@pytest.mark.parametrize(
    "change",
    [
        "prior",
        "accelerate",
        "neutral",
        "bad_cmd",
        "steer",
        "clock",
        "restart",
        "timestamp",
        "ocr",
        "missing",
        "size",
        "trailing",
        "model",
        "late",
        "ordering",
        "reading",
    ],
)
def test_refuse_unmatched_last_reading_or_invalid_pedal_history(change):
    rows = samples()
    kw = extra(rows)
    c = kw["clocks"]
    d = kw["dial_values"]
    if change == "prior":
        rows[3].update(power=-1, cmd=-997)
    if change == "accelerate":
        rows[5].update(power=1, cmd=1003)
    if change == "neutral":
        rows[6].update(power=-1, cmd=-997)
    if change == "bad_cmd":
        rows[5]["cmd"] = -999
    if change == "steer":
        rows[5]["steer"] = True
    if change == "clock":
        kw.pop("clocks")
    if change == "restart":
        c[-1]["seq"] = 0
    if change == "timestamp":
        c[0]["ts"] += 1
    if change == "ocr":
        d[0] += 1
    if change == "missing":
        d[-1] = -1
    if change == "size":
        d.pop()
    if change == "trailing":
        c.append(dict(seq=8, b=2000))
    if change == "model":
        c[-1]["inf"] = 1001
    if change == "late":
        c[-1]["ts"] += 200
    if change == "ordering":
        c[-1]["dec"] = 500
    if change == "reading":
        d[-1] = True
    q = review_passing(rows, status="deck_shock", **kw)
    assert q.speed is None and q.image is not None
    assert q.status == "deck_shock"


@pytest.mark.parametrize("trace", [None, [], ["bad"], [{}], [{}] * 1451])
def test_no_observation_does_not_invent_a_vehicle(trace):
    result = review_passing(trace, status=None)
    assert result.status is result.last_road is result.image is result.speed is None

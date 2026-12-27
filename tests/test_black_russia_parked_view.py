"""Camera-only decisions against synthetic HUD geometry and recorded-control schemas."""

from __future__ import annotations

import copy
from dataclasses import replace

import cv2
import numpy as np
import pytest

from scripts.pilot import black_russia_parked_view as pv
from scripts.pilot.black_russia_course import Course
from scripts.pilot.black_russia_field import Pose
from scripts.pilot.black_russia_radar import Uncertain, mini_angle, wrap
from scripts.pilot.black_russia_rejoin import rejoin
from tests.test_black_russia_arrow_pair import radar


def chart(deg=65, yaw_adjust=0):
    glyph = radar(0, degrees=deg)
    angle = mini_angle(glyph)
    yaw = wrap(90 - angle + yaw_adjust)
    bg = np.full((234, 234), 110, np.uint8)
    for x, y, w, h, t in [
        (20, 96, 189, 12, 168),
        (71, 19, 14, 197, 72),
        (92, 145, 86, 24, 164),
        (150, 40, 9, 92, 155),
        (107, 15, 28, 58, 79),
        (17, 163, 40, 19, 141),
    ]:
        bg[y : y + h, x : x + w] = t
    matrix = cv2.getRotationMatrix2D((116.0, 116.0), -yaw, 1.0)
    green = cv2.warpAffine(bg, matrix, (234, 234), borderValue=110)
    img = np.stack([green + 14, green, green], axis=2)
    img[95:137, 95:137] = glyph[95:137, 95:137]
    return img, yaw


def frame_of(deg=65, yaw_adjust=0):
    r, yaw = chart(deg, yaw_adjust)
    f = np.zeros((1080, 1920, 3), np.uint8)
    f[43:277, 43:277] = r
    f[450:571, 1150:1431] = np.linspace(70, 180, 281, dtype=np.uint8)[None, :, None]
    f[902:993, 1770:1806] = 255
    f[918:971, 1536:1628] = 255
    digit = np.zeros((20, 40), np.uint8)
    cv2.putText(digit, "0", (14, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, 255, 2)
    f[930:970, 920:1000] = cv2.resize(digit, (80, 40), interpolation=cv2.INTER_NEAREST)[:, :, None]
    return f, Pose((10.4, 0.0), yaw, 0.91, 0.92, -90.0)


def fix(i, angle=65, stamp=None):
    f, p = frame_of(angle)
    return pv.read_idle(
        f,
        p,
        [1200, 1540, 2460, 2680][i] if stamp is None else stamp,
        capture_seq=i,
        foreground=True,
        clear_hud=True,
        neutral=True,
    )


def route():
    return Course([(x, 0.0) for x in range(0, 181, 20)], vehicle=True)


def stop():
    rows = []
    drive = [(0, 0.0, 0, 32766, "watch")] * 2
    drive.extend(
        (min(16, i * 3), x, 1, 1000, "watch")
        for i, x in enumerate((0.0, 0.05, 0.2, 0.45, 0.8, 1.25, 1.75))
    )
    drive.extend((16, x, 0, 0, "watch") for x in np.linspace(2.28, 8.0, 12))
    drive.extend(
        (
            (16, 8.5, 0, 0, "coast"),
            (16, 9.0, -1, -1000, "brake"),
            (14, 9.55, 0, 0, "brake"),
            (5, 10.0, 0, 32767, "stop"),
        )
    )
    for i, (v, x, power, cmd, road) in enumerate(drive):
        rows.append(
            dict(
                ms=10000 + i * 120,
                x=x,
                y=0.0,
                s=x,
                dir=0.0,
                yaw=25.0,
                turn=1.5,
                v=v,
                power=power,
                steer=0,
                cmd=cmd,
                road=road,
                source="fit",
                meter="ocr",
                score=0.90,
                fine=0.92,
            )
        )
    return dict(
        status="road_obstacle",
        test=dict(
            trial_state="released", gas_state="off", frames=str(len(rows)), moves=str(len(rows) - 3)
        ),
        route=route().points.tolist(),
        trace=rows,
        gaps=[],
        stationary_check=[[0.44, 0, False, True], [1.40, 0, False, True]],
    )


def plan_of(report=None, course=None, pair=None, **changes):
    opt = dict(release_ms=1000, now_ms=1620, attempted=False)
    opt.update(changes)
    return pv.plan_view(course or route(), report or stop(), *(pair or (fix(0), fix(1))), **opt)


def confirm(plan, pair=None, report=None, course=None, **changes):
    opt = dict(applied=plan.swipe, started_ms=1710, ended_ms=1960, now_ms=2780)
    opt.update(changes)
    return pv.confirm_view(
        course or route(), report or stop(), plan, *(pair or (fix(2, 90), fix(3, 90))), **opt
    )


def changed(record, **fields):
    return replace(record, rest=replace(record.rest, **fields))


def test_identical_pixels_distinct_captures_and_ordinary_rejoin():
    before = (fix(0), fix(1))
    assert before[0].radar == before[1].radar
    report = stop()
    prior = copy.deepcopy(report)
    with pytest.raises(Uncertain, match="unverified_rest"):
        rejoin(route(), report["trace"][-1], *(r.rest for r in before))
    plan = plan_of(report=report, pair=before, highway=((40.0, 160.0),))
    assert plan.swipe == (1290, 510, 1379, 510, 242) and plan.settle_ms == 420
    assert plan.seed_yaw == pytest.approx(0, abs=0.2)
    after = (fix(2, 90), fix(3, 90))
    expected = rejoin(
        route(), report["trace"][-1], *(r.rest for r in after), highway=((40.0, 160.0),)
    )
    result = confirm(plan, pair=after, report=report, highway=((40.0, 160.0),))
    assert result == expected and result.highway
    assert report == prior


def test_other_direction_and_short_camera_strip():
    first, second = fix(0, 116), fix(1, 116)
    report = stop()
    report["trace"][-1]["yaw"] = first.rest.yaw
    plan = plan_of(report=report, pair=(first, second))
    assert -120 <= plan.dx < 0 and 1160 <= plan.swipe[2] < 1290
    assert confirm(plan, report=report).along == pytest.approx(10.4)


@pytest.mark.parametrize(
    "kind",
    [
        "panel",
        "neutral",
        "focus",
        "active",
        "hidden",
        "occluded",
        "speed",
        "wrong_pose",
        "broad",
        "weak",
        "nan",
        "size",
        "type",
        "timestamp",
        "seq",
        "blank",
        "input",
        "shifted_crop",
    ],
)
def test_read_idle_rejects_an_unverified_frame(kind):
    f, p = frame_of()
    opts = dict(capture_seq=1, foreground=True, clear_hud=True, neutral=True)
    ms = 100
    if kind == "panel":
        opts["clear_hud"] = False
    if kind == "neutral":
        opts["neutral"] = False
    if kind == "input":
        opts["neutral"] = 1
    if kind == "focus":
        opts["foreground"] = False
    if kind == "active":
        cv2.circle(f, (1791, 951), 83, (0, 220, 0), 6)
    if kind == "hidden":
        f[865:1040, 1705:1878] = 0
    if kind == "occluded":
        f[450:571, 1150:1431] = 40
    if kind == "speed":
        f[930:970, 920:1000] = 0
    if kind == "wrong_pose":
        p = replace(p, arrow=p.arrow + 10)
    if kind == "broad":
        p = replace(p, broad=True)
    if kind == "weak":
        p = replace(p, detail=0.62)
    if kind == "nan":
        p = replace(p, luma=np.nan)
    if kind == "size":
        f = f[:900]
    if kind == "type":
        f = f.astype(np.int8)
    if kind == "timestamp":
        ms = True
    if kind == "seq":
        opts["capture_seq"] = None
    if kind == "blank":
        f[:] = 0
    if kind == "shifted_crop":
        f[43:277, 43:277] = 0
    with pytest.raises(Uncertain):
        pv.read_idle(f, p, ms, **opts)


@pytest.mark.parametrize(
    "kind",
    [
        "status",
        "release",
        "gas",
        "force_stop",
        "reported",
        "samples",
        "sample_zero",
        "sample_active",
        "sample_visible",
        "sample_time",
        "history_rebound",
        "gap",
        "bad_sequence",
        "probe",
        "power",
        "wheel",
        "noninteger",
        "last_coast",
        "stop",
        "source",
        "speed",
        "stamp",
        "trigger",
        "rotation",
        "impact",
        "recent_hit",
        "slew",
        "broad",
        "glyphs",
        "score",
        "location",
        "no_brake",
        "route",
        "missing_route",
        "counter",
        "unverified_direction",
        "nan",
        "mismatch",
        "no_stationary",
    ],
)
def test_incomplete_or_unrelated_stop_cannot_propose_a_pan(kind):
    d = stop()
    rows = d["trace"]
    t = rows[-1]
    if kind == "status":
        d["status"] = "abrupt_stop"
    if kind == "release":
        d["test"]["trial_state"] = "pending"
    if kind == "gas":
        d["test"]["gas_state"] = "unknown"
    if kind == "force_stop":
        d["release_check"] = "game_stopped"
    if kind == "reported":
        d["test"]["frames"] = "4"
    if kind == "samples":
        d["stationary_check"].pop()
    if kind == "sample_zero":
        d["stationary_check"][0][1] = False
    if kind == "sample_active":
        d["stationary_check"][0][2] = True
    if kind == "sample_visible":
        d["stationary_check"][1][3] = False
    if kind == "sample_time":
        d["stationary_check"][1][0] = 0.44
    if kind == "history_rebound":
        d["stationary_check"] = [
            [0.2, 0, False, True],
            [0.6, 2, False, True],
            [1.0, 0, False, True],
            [1.5, 0, False, True],
        ]
    if kind == "gap":
        d["gaps"] = [{}]
    if kind == "bad_sequence":
        rows[8]["ms"] = rows[7]["ms"]
    if kind == "probe":
        rows[0]["cmd"] = 0
    if kind == "power":
        rows[6]["power"] = 0
    if kind == "wheel":
        rows[7].update(steer=110, cmd=1110)
    if kind == "noninteger":
        t["steer"] = False
    if kind == "last_coast":
        t.update(power=1)
    if kind == "stop":
        t["cmd"] = 0
    if kind == "source":
        t["source"] = "gps"
    if kind == "speed":
        t["meter"] = "radar"
    if kind == "stamp":
        t["ms"] += 150
    if kind == "trigger":
        t["road"] = "wait"
    if kind == "rotation":
        t["turn"] = 19
    if kind == "impact":
        t["v"] = 0
    if kind == "recent_hit":
        rows[-2]["y"] = 0.6
    if kind == "slew":
        rows[-2]["dir"] = 12
    if kind == "broad":
        t["broad"] = True
    if kind == "glyphs":
        t["glyphs"] = "native"
    if kind == "score":
        t["score"] = 0.55
    if kind == "location":
        t["x"] = 45
    if kind == "no_brake":
        rows[-3].update(power=0, cmd=0)
    if kind == "route":
        d["route"][-1][1] = 0.5
    if kind == "missing_route":
        d.pop("route")
    if kind == "counter":
        d["test"]["moves"] = "400"
    if kind == "unverified_direction":
        t["dir"] = None
    if kind == "nan":
        rows[-1]["s"] = np.nan
    if kind == "mismatch":
        t["s"] = 12
    if kind == "no_stationary":
        d.pop("stationary_check")
    with pytest.raises(Uncertain):
        plan_of(report=d)


@pytest.mark.parametrize(
    "kind",
    [
        "attempted",
        "uncertain",
        "stale",
        "future",
        "wrong_barrier",
        "old",
        "duplicate",
        "skip",
        "moving",
        "false_zero",
        "turn",
        "unavailable",
        "stale_xy",
        "already_aligned",
        "too_wide",
        "weak",
        "stale_sequence",
        "road",
        "new_map",
        "highway",
        "crossing",
    ],
)
def test_before_pair_must_be_verified_and_match_its_course(kind):
    a, b = fix(0), fix(1)
    d = stop()
    c = route()
    options = {}
    if kind == "attempted":
        options["attempted"] = True
    if kind == "uncertain":
        options["attempted"] = 0
    if kind == "stale":
        options["now_ms"] = 2050
    if kind == "future":
        options["now_ms"] = 1500
    if kind == "wrong_barrier":
        options["release_ms"] = 1200
    if kind == "old":
        options["release_ms"] = 0
    if kind == "duplicate":
        b = a
    if kind == "skip":
        b = replace(b, capture_seq=8)
    if kind == "moving":
        b = changed(b, xy=(10.61, 0))
    if kind == "false_zero":
        b = changed(b, speed=False)
    if kind == "turn":
        b = changed(b, yaw=b.rest.yaw + 1, heading=1)
    if kind == "unavailable":
        a = replace(a, radar=b"")
    if kind == "stale_xy":
        a, b = changed(a, xy=(10.4, 0.45)), changed(b, xy=(10.4, 0.45))
    if kind == "already_aligned":
        a, b = fix(0, 90), fix(1, 90)
    if kind == "too_wide":
        a, b = fix(0, 44), fix(1, 44)
    if kind == "weak":
        a = changed(a, score=0.7)
    if kind == "stale_sequence":
        b = replace(b, capture_seq=a.capture_seq)
    if kind == "road":
        c = Course([(0, 0), (30, 1), (60, 1)], vehicle=True)
    if kind == "new_map":
        swapped = np.frombuffer(b.radar, np.uint8).reshape((234, 234, 3)).copy()
        center = swapped[95:137, 95:137].copy()
        swapped = np.roll(swapped, 4, axis=1)
        swapped[95:137, 95:137] = center
        b = replace(b, radar=swapped.tobytes())
    if kind == "highway":
        options["highway"] = ((50.0, 110.0),)
    if kind == "crossing":
        c = Course([(0, 0), (30, 0), (30, 10), (10, 10), (10, -20)], vehicle=True)
        d["route"] = c.points.tolist()
    with pytest.raises(Uncertain):
        plan_of(report=d, course=c, pair=(a, b), **options)


@pytest.mark.parametrize(
    "kind",
    [
        "wrong_swipe",
        "duration",
        "slow",
        "early",
        "expired",
        "stale",
        "late",
        "instant",
        "dx",
        "same",
        "generation",
        "report",
        "highway",
        "slid",
        "idle",
        "residual",
        "drift",
        "off",
        "moved_background",
    ],
)
def test_after_pair_never_fabricates_alignment(kind):
    plan = plan_of()
    d = stop()
    a, b = fix(2, 90), fix(3, 90)
    options = {}
    if kind == "wrong_swipe":
        options["applied"] = (1290, 510, 1400, 510, 242)
    if kind == "duration":
        options["applied"] = (*plan.swipe[:-1], 244)
    if kind == "slow":
        options["ended_ms"] = 2300
    if kind == "early":
        options["started_ms"] = 1600
    if kind == "expired":
        options["started_ms"] = 1871
    if kind == "stale":
        options["now_ms"] = 3181
    if kind == "late":
        a, b = changed(a, ms=3661), changed(b, ms=3861)
        options["now_ms"] = 3900
    if kind == "instant":
        a = changed(a, ms=2379)
    if kind == "dx":
        plan = replace(plan, dx=60)
    if kind == "same":
        b = a
    if kind == "generation":
        a, b = replace(a, capture_seq=0), replace(b, capture_seq=1)
    if kind == "report":
        d["trace"][0]["ms"] -= 1
    if kind == "highway":
        options["highway"] = ((40.0, 160.0),)
    if kind == "slid":
        a, b = changed(a, xy=(10.8, 0.0)), changed(b, xy=(10.8, 0.0))
    if kind == "idle":
        a = changed(a, idle=False)
    if kind == "residual":
        a, b = fix(2, 77), fix(3, 77)
    if kind == "drift":
        a, b = [changed(x, yaw=x.rest.yaw + 4, heading=4) for x in (a, b)]
    if kind == "off":
        b = changed(b, speed=1)
    if kind == "moved_background":
        old = np.frombuffer(plan.before[0].radar, np.uint8).reshape((234, 234, 3)).copy()
        old[95:137, 95:137] = np.frombuffer(a.radar, np.uint8).reshape((234, 234, 3))[
            95:137, 95:137
        ]
        a, b = replace(a, radar=old.tobytes()), replace(b, radar=old.tobytes())
    with pytest.raises(Uncertain):
        confirm(plan, pair=(a, b), report=d, **options)


def test_rejoin_can_still_veto_and_no_input_is_sent(monkeypatch):
    plan = plan_of()

    def reject(*args, **kwargs):
        raise Uncertain("original_veto")

    monkeypatch.setattr(pv, "rejoin", reject)
    with pytest.raises(Uncertain, match="original_veto"):
        confirm(plan)


def test_traffic_pixels_can_change_without_certifying_road_clearance():
    f, p = frame_of()
    options = dict(foreground=True, clear_hud=True, neutral=True)
    a = pv.read_idle(f, p, 1200, capture_seq=0, **options)
    f[400:710, 650:1100] = (32, 71, 156)
    b = pv.read_idle(f, p, 1540, capture_seq=1, **options)
    assert a.radar == b.radar
    plan = plan_of(pair=(a, b))
    assert plan.swipe == (1290, 510, 1379, 510, 242)
    assert isinstance(confirm(plan), pv.Rejoin)


def test_changed_command_history_invalidates_the_original_plan():
    d = stop()
    plan = plan_of(report=d)
    d["trace"][8].update(cmd=1001, steer=1)
    with pytest.raises(Uncertain, match="changed_view_plan"):
        confirm(plan, report=d)


def test_initial_checks_must_be_real_and_there_must_have_been_motion():
    report = stop()
    report["trace"][1]["v"] = 1
    with pytest.raises(Uncertain, match="invalid_controls"):
        plan_of(report=report)
    report["trace"][1]["v"] = 0
    for row in report["trace"]:
        if row["power"] == 1:
            row.update(cmd=0, power=0)
    with pytest.raises(Uncertain, match="unverified_approach"):
        plan_of(report=report)


@pytest.mark.parametrize("field", ["score", "angle", "translation"])
def test_nonfinite_map_fit_is_a_refusal(monkeypatch, field):
    from scripts.pilot.black_russia_radar import Shift

    bad = {field: (np.nan, 0.0) if field == "translation" else np.nan}
    fit = replace(Shift(0.0, (0.0, 0.0), 0.91, 0.20), **bad)
    monkeypatch.setattr(pv, "register", lambda *_: fit)
    with pytest.raises(Uncertain, match="moving_radar"):
        plan_of()

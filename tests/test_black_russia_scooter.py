from types import SimpleNamespace

import pytest

from scripts.pilot import black_russia_scooter as sc
from scripts.pilot.black_russia_course import Projection
from scripts.pilot.black_russia_field import Pose
from scripts.pilot.black_russia_radar import Uncertain


def pose(x):
    return Pose((x, 0), 0, 0.91, 0.93, -90)


def sample(driver, ms, x=0, v=0, mode="fit"):
    cmd = driver.decide(ms, pose(x), None, mode, Projection(x, 0), v)
    return cmd[0] if isinstance(cmd, tuple) else cmd


def test_departure_crossing_is_rechecked_before_gas_and_persistent_side_is_logged():
    from scripts.pilot.black_russia_clearance import ObjectBox

    path = [(0, 0), (1.5, 0), (3, 0.24), (5, 1.55), (6.1, 3.8), (6.2, 5.2), (6.2, 20)]
    d = sc.Scooter(None, path, pose(0), execute=True, road_model=object(), wait_for_clear=True)
    van = ObjectBox(7, 0.7, 1236, 411, 1503, 811)
    walker = ObjectBox(0, 0.86, 1033, 371, 1088, 522)
    crossing = ObjectBox(2, 0.84, 416, 421, 792, 591)
    for i in range(47):
        d.decide(
            i * 125,
            pose(0),
            None,
            "fit",
            Projection(0, 0),
            0,
            boxes=[van, walker] + ([crossing] if i < 40 else []),
        )
        assert not d.finished
        if i <= 44:
            assert d.rows[-1]["power"] == 0
        if i == 44:
            assert d.rows[-1]["road"] == "ready"
        if i == 45:
            break
    assert d.rows[1]["road"] == "wait"
    assert d.rows[39]["departure"]["crossing"]
    assert d.rows[-1]["power"] == 1 and d.rows[-1]["target"] <= 14
    assert len(d.rows[-1]["objects"]) == 2 and len(d.rows[-1]["departure"]["outside"]) == 2


def test_broad_low_score_vehicle_masks_the_lane_but_edge_noise_does_not():
    from scripts.pilot.black_russia_clearance import ObjectBox

    series = [
        (0.29, 531, 285, 1025, 708),
        (0.37, 503, 283, 991, 722),
        (0.32, 486, 271, 1018, 710),
        (0.48, 461, 274, 1005, 740),
        (0.35, 453, 271, 1014, 710),
        (0.32, 451, 271, 1023, 705),
        (0.37, 446, 271, 1016, 697),
        (0.31, 442, 271, 1011, 692),
    ]
    d = sc.Scooter(
        None, [[0, 0], [40, 0]], pose(0), execute=True, road_model=object(), wait_for_clear=True
    )
    for i in range(2):
        sample(d, 130 * i)
    for i, b in enumerate(series):
        d.decide(
            260 + i * 130,
            pose(3),
            None,
            "fit",
            Projection(3.0, 0.5),
            [10, 10, 12, 12, 2, 0, 1, 2][i],
            boxes=[ObjectBox(7, *b)],
        )
        if d.finished:
            break
        assert d.rows[-1]["power"] <= 0
    assert any(q["power"] == -1 for q in d.rows)
    assert not ObjectBox(7, 0.35, 416, 271, 855, 705).risk()
    assert not ObjectBox(7, 0.34, 979, 336, 1112, 539).risk()


def test_stationary_unreadable_digit_resets_departure_evidence_once():
    from scripts.pilot.black_russia_clearance import ObjectBox

    for twice in (False, True):
        d = sc.Scooter(
            None, [[0, 0], [40, 0]], pose(0), execute=True, road_model=object(), wait_for_clear=True
        )
        for i in range(12):
            v = None if i == 4 or (i == 5 and twice) else 0
            d.decide(
                i * 120,
                pose(0),
                None,
                "fit",
                Projection(0, 0),
                v,
                boxes=[ObjectBox(7, 0.91, 780, 330, 1260, 665)] if i < 2 else [],
            )
            if d.finished:
                break
            if i == 4:
                assert d.rows[-1]["v"] is None and d.rows[-1]["road"] == "wait"
            if i <= 9:
                assert d.rows[-1]["power"] == 0
        if twice:
            assert d.status == "road_obstacle" and i == 5
        else:
            assert d.rows[9]["road"] == "ready" and d.rows[10]["power"] == 1


def test_departure_wait_expires_and_moved_scooter_cannot_launch():
    from scripts.pilot.black_russia_clearance import ObjectBox

    for pushed in (False, True):
        d = sc.Scooter(
            None, [[0, 0], [40, 0]], pose(0), execute=True, road_model=object(), wait_for_clear=True
        )
        for i in range(100):
            x = 1.1 if pushed and i >= 5 else 0
            d.decide(
                i * 100,
                pose(x),
                None,
                "fit",
                Projection(x, 0),
                0,
                boxes=[ObjectBox(7, 0.91, 780, 330, 1260, 665)],
            )
            if d.finished:
                break
        assert d.status == "road_obstacle"
        assert i == (5 if pushed else 91)
        assert all(r["power"] == r["steer"] == 0 for r in d.rows)


def test_faster_cruise_only_with_a_high_quality_history():
    route = [(x, 0) for x in range(0, 320, 20)]
    with pytest.raises(Uncertain):
        sc.Scooter(None, route, pose(0), highway=((40, 240),))
    for weak in [True, False]:
        a = sc.Scooter(
            None, route, pose(0), execute=True, road_model=object(), highway=((40, 240),)
        )
        for i in range(10):
            sample(a, i * 123, max(0, i - 1), 0 if i < 2 else 31)
        if weak:
            a.rows[-2]["road"] = "coast"
        sample(a, 1230, 70, 38)
        assert a.rows[-1]["highway"] and a.rows[-1]["target"] == (35 if weak else 43)
        assert a.rows[-1]["power"] == int(not weak)
        sample(a, 1353, 71, 45)
        assert a.rows[-1]["power"] == -1
        assert sample(a, 1476, 73, 48) == sc.STOP and a.status == "overspeed"


def test_surveyed_face_is_logged_and_preserves_a_second_hazard():
    from scripts.pilot.black_russia_bay import BayEdge
    from scripts.pilot.black_russia_clearance import ObjectBox

    route = [(0, 0), (2, 0.4), (5, 2.7), (7, 5.25), (11, 8.5), (19, 12)]
    edge = BayEdge((9.45, 3.08), (11.84, -5.38))
    truck = ObjectBox(5, 0.83, 742, 280, 1296, 512)
    child = ObjectBox(0, 0.9, 929, 323, 1010, 552)
    with pytest.raises(Uncertain):
        sc.Scooter(None, route, pose(0), bay_edge=edge)
    for stranger in (False, True):
        a = sc.Scooter(None, route, pose(0), execute=True, road_model=object(), bay_edge=edge)
        for t in (0, 120, 240):
            a.decide(
                t,
                pose(0),
                None,
                "fit",
                Projection(0, 0),
                0,
                boxes=[truck, child] if stranger else [truck],
            )
            if a.finished:
                break
        row = a.rows[-1]
        assert row["landmark"] == [5, 742, 1296] and row["objects"][0][0] == 5
        assert row["power"] == int(not stranger) and row["target"] <= 14
        assert a.finished == stranger


def test_coasts_while_turning_away_with_secondary_gauge():
    from scripts.pilot.black_russia_clearance import ObjectBox

    a = sc.Scooter(
        None, [[0, 0], [40, 0]], pose(0), execute=True, road_model=object(), wait_for_clear=True
    )
    for t in (0, 120):
        sample(a, t)
    sample(a, 240, 1, 16)
    sample(a, 360, 2, 20)
    for ms, x, v, yaw, heading, detail, car in (
        (500, 2.7, 21, -3.0, -13.7, 0.586, (1036, 385, 1388, 558)),
        (683, 3.8, 19, -6.0, -14.5, 0.694, (1031, 395, 1423, 588)),
    ):
        p = Pose((x, 0), yaw, 0.794, detail, heading - 90)
        a.decide(
            ms,
            p,
            None,
            "fit",
            Projection(x, 0),
            v,
            meter="contrast",
            boxes=[ObjectBox(2, 0.91, *car)],
        )
        row = a.rows[-1]
        assert row["power"] == 0 and row["steer"] < 0 and row["road"] == "coast"
        assert not a.finished
    sample(a, 805, 4.4, 18)
    assert a.rows[-1]["road"] == "watch" and not a.finished


def driver(execute=False):
    a = sc.Scooter(None, [[0, 0], [40, 0]], pose(0), execute=execute)
    assert sample(a, 1000) == sample(a, 1125) == sc.PROBE
    return a


@pytest.mark.parametrize(
    "digit,xy,source,status",
    [
        (3, 1, "fit", "driving"),
        (29, 1, "fit", "driving"),
        (2, 38, "fit", "unverified_gauge"),
        (2, 1, "gps", "unverified_gauge"),
    ],
)
def test_native_ocr_never_confirms_arrival_or_drives_on_a_prediction(
    monkeypatch, digit, xy, source, status
):
    a = driver(True)
    a.contrast = SimpleNamespace(native=lambda _: digit)
    monkeypatch.setattr(sc, "speed", lambda gray, *, native: native(gray))
    monkeypatch.setattr(a.tracker, "observe", lambda *_: (pose(xy), None, source))
    monkeypatch.setattr(a.course, "project", lambda *_: Projection(xy, 0))
    a(2, 1250, None, None, None)
    assert a.status == status
    if status == "driving":
        if digit == 29:
            assert a.rows[-1]["v"] is None and a.rows[-1]["power"] == 0
        else:
            assert a.rows[-1]["glyphs"] == "native" and a.rows[-1]["v"] == digit
    else:
        assert all(r["power"] == 0 for r in a.rows)


@pytest.mark.parametrize("luma,gas", [(0.495, 0), (0.80, 1)])
def test_broad_fit_limits_speed_and_cannot_accelerate_on_weak_luma(luma, gas):
    a = driver(True)
    p = Pose((1, 0), 0, luma, 0.61, -90, broad=True)
    a.decide(1250, p, None, "fit", Projection(1, 0), 7)
    assert a.rows[-1]["broad"]
    assert a.rows[-1]["power"] == gas and a.rows[-1]["target"] <= 19


def test_road_can_clear_at_rest_without_sending_input_on_the_release_frame():
    from scripts.pilot.black_russia_clearance import ObjectBox

    q = ObjectBox(2, 0.79, 927, 471, 1062, 534)
    a = sc.Scooter(
        None, [[0, 0], [40, 0]], pose(0), execute=True, road_model=object(), wait_for_clear=True
    )
    assert sample(a, 1000) == sample(a, 1125) == sc.PROBE
    for t in (1240, 1390, 1540):
        a.decide(t, pose(0), None, "fit", Projection(0, 0), 0, boxes=[q])
        assert a.rows[-1]["power"] == 0 and a.rows[-1]["steer"] == 0
    assert a.rows[-1]["road"] == "wait"
    for t in (1690, 1860, 2030, 2200):
        assert sample(a, t) == 0
    assert a.rows[-1]["road"] == "ready"
    sample(a, 2310)
    assert a.rows[-1]["power"] == 1 and a.rows[-1]["target"] <= 17


def test_braking_through_an_occluded_dial_never_uses_an_estimate_to_restart():
    from scripts.pilot.black_russia_clearance import ObjectBox

    q = ObjectBox(2, 0.76, 981, 426, 1127, 547)
    a = sc.Scooter(
        None, [[0, 0], [40, 0]], pose(0), execute=True, road_model=object(), wait_for_clear=True
    )
    for t in (0, 120):
        sample(a, t)
    for ms, x, v in ((250, 1, 21), (405, 2, 22), (535, 2.7, 21), (656, 3.3, 13)):
        a.decide(ms, pose(x), None, "fit", Projection(x, 0), v, boxes=[q])
    assert [r["power"] for r in a.rows[-4:]] == [0, -1, 0, 0]
    a.decide(809, pose(3.9), None, "fit", Projection(3.9, 0), 8, meter="contrast", boxes=[q])
    assert not a.finished and a.rows[-1]["road"] == "wait" and a.rows[-1]["cmd"] == 0
    assert a.pause.rest is None
    for t in (953, 1115, 1277, 1439):
        assert sample(a, t, 4, 0) == 0
    assert a.rows[-1]["road"] == "ready"
    assert sample(a, 1601, 4, 0) == 1000


def rolling_tail():
    from scripts.pilot.black_russia_clearance import ObjectBox

    q = ObjectBox(2, 0.76, 981, 426, 1127, 547)
    a = sc.Scooter(
        None, [[0, 0], [40, 0]], pose(0), execute=True, road_model=object(), wait_for_clear=True
    )
    for t in (0, 120, 236):
        sample(a, t)
    for t, x, v in (
        (365, 1, 22),
        (482, 1.81, 24),
        (615, 2.52, 22),
        (748, 3.2, 12),
        (884, 3.59, 10),
    ):
        a.decide(t, pose(x), None, "fit", Projection(x, 0), v, boxes=[q] if t < 750 else [])
    for t, x, v in ((1007, 3.92, 9), (1127, 4.25, 8)):
        a.decide(t, pose(x), None, "fit", Projection(x, 0), v, meter="contrast")
    assert a.rows[-1]["road"] == "wait" and a.pause.rest is None
    return a


def test_crossing_deceleration_needs_native_rest_before_departure():
    a = rolling_tail()
    for t, x, v in ((1247, 4.48, 6), (1370, 4.62, 5), (1493, 4.72, 3), (1615, 4.78, 2)):
        a.decide(t, pose(x), None, "fit", Projection(x, 0), v, meter="contrast")
        assert not a.finished and a.pause.rest is None
        assert not a.pause.clear and a.rows[-1]["cmd"] == 0
    for t in (1740, 1860, 1980, 2100):
        assert sample(a, t, 4.86, 0) == 0 and a.rows[-1]["road"] == "wait"
    assert sample(a, 2220, 4.86, 0) == 0 and a.rows[-1]["road"] == "ready"
    assert sample(a, 2340, 4.86, 0) == 1000


@pytest.mark.parametrize(
    "kind",
    ["jump", "late", "accelerating", "weak", "missing_brake", "gap", "steer", "turn", "expired"],
)
def test_secondary_rolling_tail_fails_closed(kind):
    a = rolling_tail()
    x = 5.1 if kind == "jump" else 4.48
    p = pose(x)
    if kind == "weak":
        p = Pose((x, 0), 0, 0.66, 0.68, -90)
    if kind == "turn":
        p = Pose((x, 0), 7, 0.90, 0.92, -83)
    if kind == "missing_brake":
        a.rows[-6]["power"] = 0
    if kind == "gap":
        a.rows[-3]["source"] = "gps"
    if kind == "steer":
        a.rows[-1]["cmd"] = 7
    if kind == "expired":
        a.pause.started = 210
    a.decide(
        1320 if kind == "late" else 1247,
        p,
        None,
        "fit",
        Projection(x, 0),
        9 if kind == "accelerating" else 6,
        meter="contrast",
    )
    assert a.finished and a.status == "road_obstacle"
    assert a.pause.rest is None and not a.pause.clear


def after_leg_stop():
    from scripts.pilot.black_russia_clearance import ObjectBox

    q = ObjectBox(7, 0.78, 908, 360, 1190, 567)
    a = sc.Scooter(
        None, [[0, 0], [40, 0]], pose(0), execute=True, road_model=object(), wait_for_clear=True
    )
    for t in (0, 120, 240):
        sample(a, t)
    assert a.has_driven
    for ms, x, v in ((365, 1, 20), (488, 2, 22), (613, 2.95, 21), (738, 3.54, 10), (863, 3.81, 5)):
        a.decide(ms, pose(x), None, "fit", Projection(x, 0), v, boxes=[q])
    assert not a.finished
    return a


def idle_tile(i, changed=False, angle=93):
    from tests.test_black_russia_arrow_pair import radar

    image = radar(i, degrees=angle)
    # One faint pixel near the tip crosses V > 156. The other HUD pixels
    # are an independently rendered synthetic map and two-tone arrow.
    if angle == 93:
        image[104, 117] = (69, 137 + int(changed), 156 + int(changed))
    return image


def idle_pose(image, yaw=0.0, x=3.93, **extra):
    heading = sc.wrap(sc.mini_angle(image) + yaw - 90)
    return Pose((x, 0), yaw, 0.87, 0.91, sc.wrap(heading - 90), **extra)


def idle_watch(driver, i, *, changed=False, boxes=()):
    image = idle_tile(i, changed)
    return driver.decide(
        978 + i * 115,
        idle_pose(image),
        None,
        "fit",
        Projection(3.93, 0),
        0,
        radar=image,
        boxes=boxes,
    )


def stopped_pair():
    a = after_leg_stop()
    assert idle_watch(a, 0)[0] == idle_watch(a, 1)[0] == 0
    assert a.pause.clear == [978, 1093]
    return a


def test_idle_tip_jitter_only_resets_clearance_and_preserves_the_measured_pose(monkeypatch):
    a = after_leg_stop()
    pause = a.pause
    since = a.clearance.since
    start = pause.started
    skew = []
    original = pause.observe

    def observe(*args, **kwargs):
        skew.append(kwargs["skew"])
        return original(*args, **kwargs)

    monkeypatch.setattr(pause, "observe", observe)
    monkeypatch.setattr(sc, "speed", lambda value: value)
    monkeypatch.setattr(sc, "local_model", lambda *_: [])
    monkeypatch.setattr(a.tracker, "observe", lambda roi, *_: (idle_pose(roi), None, "fit"))
    buffer = idle_tile(0)
    for i in range(3):
        buffer[:] = idle_tile(i, changed=i == 2)
        assert a(len(a.rows), 978 + 115 * i, buffer, None, 0, object()) == (0, 113)
        if i == 0:
            anchor = pause.rest
    row = a.rows[-1]
    assert 4 < abs(sc.wrap(row["dir"] - anchor[1])) <= 5
    assert row["yaw"] == 0 and row["dir"] == round(sc.bearing(idle_pose(buffer)), 2)
    assert row["turn"] == -row["dir"]
    assert skew[-1] == pytest.approx(-sc.bearing(idle_pose(buffer)))
    assert row["road"] == "wait" and row["cmd"] == row["power"] == row["steer"] == 0
    assert abs(row["idle_arrow"]["delta"]) < 0.02 and row["idle_arrow"]["mask"] < 0.02
    assert not a.finished and not a.rest_dropout and a.last_clear is None
    assert a.pause is pause and a.clearance.since == since
    assert pause.started == start and pause.last == 1208 and pause.rest == anchor
    assert not pause.clear and not a._wait_frames


def test_disputed_angle_never_qualifies_as_a_clear_road():
    from scripts.pilot.black_russia_clearance import ObjectBox

    a = stopped_pair()
    obstacle = ObjectBox(7, 0.78, 908, 360, 1190, 567)
    assert idle_watch(a, 2, changed=True, boxes=[obstacle])[0] == 0
    assert a.rows[-1]["objects"] and not a.pause.clear
    assert idle_watch(a, 3, boxes=[obstacle])[0] == 0
    assert not a.pause.clear and a.last_clear is None
    for i in range(4, 9):
        assert idle_watch(a, i)[0] == 0
        assert a.rows[-1]["road"] == "wait"
    assert idle_watch(a, 9)[0] == 0
    assert a.rows[-1]["road"] == "ready" and a.rows[-1]["power"] == 0


@pytest.mark.parametrize(
    "kind",
    [
        "first_absent",
        "second_absent",
        "current_absent",
        "duplicate",
        "changed_angle",
        "wrong_crop",
        "bad_tile",
        "moving_map",
        "motion",
        "yaw",
        "speed",
        "stale",
        "no_brake",
        "no_approach",
        "weak",
        "quality",
        "native",
        "source",
        "broad",
        "steer",
        "command",
        "late",
        "dropout",
        "timestamp",
        "no_drive",
        "anchor",
    ],
)
def test_idle_tip_rejects_missing_or_contradictory_evidence(kind):
    import numpy as np

    a = after_leg_stop()
    for i in range(2):
        image = idle_tile(0 if kind == "duplicate" else i)
        absent = (kind == "first_absent" and i == 0) or (kind == "second_absent" and i == 1)
        assert (
            a.decide(
                978 + i * 115,
                idle_pose(image),
                None,
                "fit",
                Projection(3.93, 0),
                0,
                radar=None if absent else image,
            )[0]
            == 0
        )
    raw = idle_tile(2, True)
    p = idle_pose(raw)
    t = 1208
    if kind == "current_absent":
        raw = None
    elif kind == "bad_tile":
        raw = raw[:-1]
    elif kind == "wrong_crop":
        raw = idle_tile(2)
    elif kind == "changed_angle":
        raw = idle_tile(2, angle=87)
        p = idle_pose(raw)
    elif kind == "moving_map":
        shifted = np.roll(raw, 2, axis=1)
        shifted[95:137, 95:137] = raw[95:137, 95:137]
        raw = shifted
    elif kind == "motion":
        p = idle_pose(raw, x=4.05)
    elif kind == "yaw":
        p = idle_pose(raw, yaw=-0.2)
    elif kind == "stale":
        t = 1269
    elif kind == "no_brake":
        for row in a.rows:
            if row["power"] == -1:
                row["power"] = 0
    elif kind == "no_approach":
        a.rows[-3]["v"] = 0
    elif kind == "weak":
        a.rows[-1]["fine"] = 0.61
    elif kind == "quality":
        p = Pose(p.xy, p.yaw, 0.68, 0.91, p.arrow)
    elif kind == "native":
        a.rows[-2]["glyphs"] = "native"
    elif kind == "source":
        a.rows[-1]["source"] = "gps"
    elif kind == "broad":
        p = idle_pose(raw, broad=True)
    elif kind == "steer":
        a.rows[-2]["steer"] = -8
    elif kind == "command":
        a.rows[-1]["cmd"] = 5
    elif kind == "late":
        a.pause.started = t - a.pause.window_ms
    elif kind == "dropout":
        a.rest_dropout = True
    elif kind == "timestamp":
        a.rows[-2]["ms"] += 1
    elif kind == "no_drive":
        a.has_driven = False
    elif kind == "anchor":
        a.pause.rest = ((4.05, 0), a.pause.rest[1])
    assert 4 < abs(sc.wrap(sc.bearing(p) - a.pause.rest[1])) <= 5
    value = a.decide(t, p, None, "fit", Projection(p.xy[0], 0), int(kind == "speed"), radar=raw)
    assert value[0] == sc.STOP and a.finished and a.status == "road_obstacle"
    assert "idle_arrow" not in a.rows[-1] and a.rows[-1]["power"] == 0


@pytest.mark.parametrize(
    "kind", ["repeat", "missing", "creep", "drift", "late", "weak", "absent", "mismatch", "blank"]
)
def test_idle_tip_must_be_followed_by_a_fresh_unmodified_zero(kind):
    a = stopped_pair()
    assert idle_watch(a, 2, changed=True)[0] == 0
    raw = idle_tile(3, changed=kind == "repeat")
    p = idle_pose(raw, x=4.06 if kind == "drift" else 3.93)
    if kind == "weak":
        p = Pose(p.xy, p.yaw, 0.67, 0.82, p.arrow)
    if kind == "mismatch":
        raw = idle_tile(3, changed=True)
    if kind == "blank":
        raw[:] = 0
    v = None if kind == "missing" else int(kind == "creep")
    a.decide(
        1384 if kind == "late" else 1323,
        p,
        None,
        "fit",
        Projection(p.xy[0], 0),
        v,
        meter="missing" if kind == "missing" else "ocr",
        radar=None if kind == "absent" else raw,
    )
    assert a.finished and a.status == "road_obstacle" and not a.pause.clear
    assert "idle_arrow" not in a.rows[-1] and a.last_clear is None


def test_native_stroke_zero_cannot_support_angular_exception(monkeypatch):
    a = stopped_pair()
    a.contrast = SimpleNamespace(native=lambda _: 0)
    monkeypatch.setattr(sc, "speed", lambda image, native: native(image))
    monkeypatch.setattr(sc, "local_model", lambda *_: [])
    monkeypatch.setattr(a.tracker, "observe", lambda roi, *_: (idle_pose(roi), None, "fit"))
    assert a(len(a.rows), 1208, idle_tile(2, True), None, object(), object())[0] == sc.STOP
    assert a.rows[-1]["glyphs"] == "native" and "idle_arrow" not in a.rows[-1]


def test_contour_evidence_does_not_override_an_impact_veto(monkeypatch):
    a = stopped_pair()
    monkeypatch.setattr(sc, "abrupt_stop", lambda *_: True)
    monkeypatch.setattr(sc, "parked_pair", lambda *_: pytest.fail("impact veto must come first"))
    assert idle_watch(a, 2, changed=True)[0] == sc.STOP
    assert a.finished and a.last_clear is None and "idle_arrow" not in a.rows[-1]


def braking_wait():
    a = after_leg_stop()
    # Strong neutral observations at 5, 2 and 0, still inside the brake latch.
    assert sample(a, 978, 3.91, 2) == sample(a, 1093, 3.94, 0) == 0
    assert a.pause.rest is not None and a.pause.clear == [1093]
    return a


def idle_gap(a, ms=1208, x=3.95, boxes=()):
    return a.decide(ms, pose(x), None, "fit", Projection(x, 0), None, meter="missing", boxes=boxes)


def test_one_missing_digit_after_braking_only_buys_a_neutral_observation():
    from scripts.pilot.black_russia_clearance import ObjectBox

    a = braking_wait()
    latch = a.clearance.since
    pause = a.pause
    original = pause.started, pause.last, pause.rest
    car = ObjectBox(2, 0.9, 650, 435, 875, 608)
    assert idle_gap(a, boxes=[car])[0] == 0
    row = a.rows[-1]
    assert row["idle_gap"] and row["meter"] == "missing" and row["v"] is None
    assert row["power"] == row["steer"] == row["cmd"] == 0 and row["road"] == "wait"
    assert row["objects"] and a.rest_dropout and not a.finished
    assert pause is a.pause and not pause.clear and a.clearance.since == latch
    assert (pause.started, pause.last, pause.rest) == original
    assert a.decide(1323, pose(3.95), None, "fit", Projection(3.95, 0), 0, boxes=[car])[0] == 0
    assert not pause.clear and a.rows[-1]["road"] == "wait" and a.clearance.since == latch
    for t in (1443, 1563, 1683, 1803):
        assert sample(a, t, 3.95, 0) == 0 and a.rows[-1]["road"] == "wait"
    assert sample(a, 1923, 3.95, 0) == 0 and a.rows[-1]["road"] == "ready"
    assert sample(a, 2043, 3.95, 0) == 1000


@pytest.mark.parametrize(
    "kind",
    ["motion", "rebound", "weak", "secondary", "native", "steer", "broad", "no_brake", "late"],
)
def test_early_rest_gap_requires_verified_deceleration_and_stable_pose(kind):
    a = braking_wait()
    previous = a.rows[-2]
    if kind == "rebound":
        previous["v"] = 5
    if kind == "weak":
        previous["fine"] = 0.61
    if kind == "secondary":
        previous["meter"] = "contrast"
    if kind == "native":
        a.rows[-1]["glyphs"] = "native"
    if kind == "steer":
        previous["cmd"] = 7
    if kind == "broad":
        previous["broad"] = True
    if kind == "no_brake":
        for row in a.rows:
            row["power"] = 0
    idle_gap(a, ms=1270 if kind == "late" else 1208, x=4.07 if kind == "motion" else 3.95)
    assert a.finished and a.status == "road_obstacle" and not a.rest_dropout


@pytest.mark.parametrize(
    "kind",
    ["missing", "creep", "fast", "contrast", "gps", "broad", "weak", "shift", "turn", "late"],
)
def test_early_rest_gap_requires_immediate_new_primary_zero(kind):
    a = braking_wait()
    assert idle_gap(a)[0] == 0
    x = 4.12 if kind == "shift" else 3.95
    p = Pose(
        (x, 0),
        0,
        0.68 if kind == "weak" else 0.93,
        0.91,
        -87.5 if kind == "turn" else -90,
        broad=kind == "broad",
    )
    meter = kind if kind in {"contrast", "missing"} else "ocr"
    v = {"creep": 1, "fast": 10, "contrast": 2, "missing": None}.get(kind, 0)
    a.decide(
        1390 if kind == "late" else 1323,
        p,
        None,
        "gps" if kind == "gps" else "fit",
        Projection(x, 0),
        v,
        meter=meter,
    )
    assert a.finished and a.status == "road_obstacle" and not a.pause.clear
    assert a.rows[-1]["cmd"] == sc.STOP and a.rows[-1]["road"] == "stop"
    assert a.rows[-1]["power"] == a.rows[-1]["steer"] == 0


def test_early_rest_gap_consumes_the_only_dropout_for_this_pause():
    a = braking_wait()
    assert idle_gap(a)[0] == 0
    for t in (1323, 1443, 1563):
        assert sample(a, t, 3.95, 0) == 0
    idle_gap(a, 1683)
    assert a.finished and a.status == "road_obstacle"


def test_early_rest_gap_does_not_skip_the_next_road_probe(monkeypatch):
    a = after_leg_stop()
    for t, x, v in ((976, 3.91, 2), (1090, 3.95, 1), (1205, 3.96, 0)):
        assert sample(a, t, x, v) == 0
    monkeypatch.setattr(a.tracker, "observe", lambda *_: (pose(3.96), None, "fit"))
    monkeypatch.setattr(sc, "speed", lambda value: value)
    monkeypatch.setattr(sc, "local_model", lambda *_: [])
    assert a(len(a.rows), 1320, None, None, None, object())[0] == 0
    assert a.rows[-1]["idle_gap"] and not a.pause.clear

    def broken(*_):
        raise ValueError("unavailable")

    monkeypatch.setattr(sc, "local_model", broken)
    assert a(len(a.rows), 1435, None, None, 0, object()) == sc.STOP
    assert a.status == "road_detector" and not a.pause.clear


@pytest.mark.parametrize("kind", ["deadline", "old_brake", "no_zero", "weak", "stale"])
def test_idle_gap_cannot_extend_a_deadline_or_guess_a_stop(kind):
    a = braking_wait()
    t = 1208
    if kind == "deadline":
        a.pause.started = t - a.pause.window_ms
    if kind == "old_brake":
        a.clearance.since = t - 850
    if kind == "no_zero":
        a.rows[-1]["v"] = 1
        a.pause.rest = None
    p = pose(3.95) if kind != "weak" else Pose((3.95, 0), 0, 0.69, 0.80, -90)
    if kind == "stale":
        t += 300
    a.decide(t, p, None, "fit", Projection(3.95, 0), None, meter="missing")
    assert a.finished and not a.rest_dropout
    assert a.status == ("stale_measurement" if kind == "stale" else "road_obstacle")


def test_one_missing_digit_after_road_stop_resets_neutral_check():
    a = after_leg_stop()
    for t in (986, 1106, 1226):
        assert sample(a, t, 4, 0) == 0
    assert a.pause.rest is not None
    assert a.decide(1346, pose(4), None, "fit", Projection(4, 0), None, meter="missing")[0] == 0
    assert a.rows[-1]["road"] == "wait" and a.rows[-1]["v"] is None
    assert not a.pause.clear and not a.finished
    for t in (1466, 1586, 1706, 1826):
        assert sample(a, t, 4, 0) == 0 and a.rows[-1]["road"] == "wait"
    assert sample(a, 1946, 4, 0) == 0 and a.rows[-1]["road"] == "ready"
    assert sample(a, 2066, 4, 0) == 1000


@pytest.mark.parametrize("kind", ["moving", "short", "twice", "late", "poor", "absent"])
def test_occlusion_does_not_authorize_departure(kind):
    a = after_leg_stop()
    seen = (986, 1106) if kind == "short" else (986, 1106, 1226)
    for t in seen:
        sample(a, t, 4, 0)
    x = 4.62 if kind == "moving" else 4
    p = pose(x) if kind != "poor" else Pose((4, 0), 0, 0.62, 0.65, -90)
    t = seen[-1] + (201 if kind == "late" else 120)
    if kind == "twice":
        a.decide(t, p, None, "fit", Projection(x, 0), None, meter="missing")
        assert not a.finished
        for delta in (120, 240, 360):
            sample(a, t + delta, 4, 0)
        t += 480
    a.decide(
        t, p, None, "gps" if kind == "absent" else "fit", Projection(x, 0), None, meter="missing"
    )
    assert a.finished and a.status == "road_obstacle"


def test_observation_is_default_and_latches():
    a = driver()
    assert sample(a, 1250) == sc.STOP
    assert a.status == "observed"
    assert sample(a, 1375) == sc.STOP and len(a.rows) == 3
    assert all(r["power"] == 0 for r in a.rows)


def test_live_requires_stationary_pair_and_respects_feedback_loss():
    a = driver(True)
    assert sample(a, 1250) == 1000
    assert sample(a, 1375, 1, 7, "gps") == 0
    assert sample(a, 1500, 2, None) == 0
    assert sample(a, 1900, 2, 7) == sc.STOP and a.status == "stale_measurement"
    with pytest.raises(Uncertain):
        sc.Scooter(None, [[0, 0], [20, 0]], pose(8))
    b = sc.Scooter(None, [[0, 0], [20, 0]], pose(0), execute=True)
    assert sample(b, 1, v=5) == sc.STOP


def test_do_not_turn_around_to_hit_a_close_endpoint():
    a = driver(True)
    assert sample(a, 1240, 39.8, 0) == sc.STOP and a.status == "stopped"
    b = driver(True)
    assert sample(b, 1250, 10, 42) == sc.STOP and b.status == "overspeed"


def test_disconnect_keeps_trace_and_never_qualifies_as_parked(monkeypatch):
    s = SimpleNamespace(
        game=SimpleNamespace(adb=["adb", "-s", "dev"], guard=lambda: True),
        atlas=SimpleNamespace(raster=None),
    )

    def drop(adb, serial, guard, driver, **kwargs):
        sample(driver, 0)
        raise sc.TrialError("closed (timeout)")

    monkeypatch.setattr(sc, "first_pose", lambda session: pose(0))
    monkeypatch.setattr(sc, "sample", drop)
    r = sc.trial(s, "adb", "dev", [[0, 0], [10, 0]], execute=True)
    assert r["status"] == "interrupted" and len(r["trace"]) == 1 and "timeout" in r["reason"]
    with pytest.raises(Uncertain):
        sc.trial(s, "adb", "wrong", [[0, 0], [10, 0]])


def test_failure_before_gas_never_stops_another_drivers_input(monkeypatch):
    s = SimpleNamespace(
        game=SimpleNamespace(adb=["adb", "-s", "dev"], guard=lambda: True),
        atlas=SimpleNamespace(raster=None),
    )

    def fail(*args, **kwargs):
        raise sc.TrialError("throttle_guard_required")

    monkeypatch.setattr(sc, "first_pose", lambda session: pose(0))
    monkeypatch.setattr(sc, "sample", fail)
    monkeypatch.setattr(sc, "verify_release", lambda *a, **kw: pytest.fail("not our input"))
    r = sc.trial(s, "adb", "dev", [[0, 0], [20, 0]], execute=True)
    assert r["status"] == "interrupted" and not r["trace"]
    assert "release_check" not in r


def test_transport_cleanup_timeout_after_power_checks_the_real_control(monkeypatch):
    s = SimpleNamespace(
        game=SimpleNamespace(adb=["adb", "-s", "dev"], guard=lambda: True),
        atlas=SimpleNamespace(raster=None),
    )

    def fail(adb, serial, guard, driver, **kwargs):
        for i in range(3):
            sample(driver, 1000 + i * 130)
        assert driver.rows[-1]["power"] == 1
        raise sc.subprocess.TimeoutExpired("adb", 4)

    monkeypatch.setattr(sc, "first_pose", lambda session: pose(0))
    monkeypatch.setattr(sc, "sample", fail)
    monkeypatch.setattr(
        sc, "verify_release", lambda game, trip: "off" if not trip else "unexpected"
    )
    r = sc.trial(s, "adb", "dev", [[0, 0], [30, 0]], execute=True)
    assert r["status"] == "interrupted" and r["release_check"] == "off"


def test_latched_gas_escalates_without_restart(monkeypatch):
    from scripts.pilot.black_russia_session import BoundDevice

    target = BoundDevice(2, "00000001-1234-1234-1234-123400000001")
    s = SimpleNamespace(
        game=SimpleNamespace(adb=["adb", "-t", "2"], guard=lambda: True),
        atlas=SimpleNamespace(raster=None),
    )
    tripped = []

    def drop(*args, **kwargs):
        raise sc.ThrottleFault("gas_stuck", stats={"gas_starts": "6", "gas_dark": "5"})

    monkeypatch.setattr(sc, "first_pose", lambda session: pose(0))
    monkeypatch.setattr(sc, "sample", drop)
    monkeypatch.setattr(
        sc, "verify_release", lambda g, trip: tripped.append(trip) or "game_stopped"
    )
    result = sc.trial(s, "adb", target, [[0, 0], [10, 0]], execute=True)
    assert result["status"] == "gas_stuck"
    assert result["release_check"] == "game_stopped" and tripped == [True]
    assert result["throttle_trip"] == {"gas_starts": "6", "gas_dark": "5"}
    assert "test" not in result


def test_repeated_observation_loss_and_bad_order_end_run():
    a = driver(True)
    for i in range(5):
        sample(a, 1250 + i * 120, 1, None)
    assert a.status == "speed_missing"
    b = driver(True)
    assert b(0, 1230, None, None, None) == sc.STOP and b.status == "sequence"


def test_recovery_requires_map_fit_and_never_issues_power(monkeypatch):
    a = driver(True)
    sample(a, 1250, 0.3, 5)
    a.contrast = SimpleNamespace(observe=lambda _: SimpleNamespace(value=6, score=0.94, margin=0.1))
    monkeypatch.setattr(sc, "speed", lambda _: None)
    monkeypatch.setattr(a.tracker, "observe", lambda *_: (pose(0.65), None, "fit"))
    a(3, 1375, None, None, None)
    assert a.rows[-1]["v"] == 6 and a.rows[-1]["meter"] == "contrast" and a.rows[-1]["power"] == 0
    monkeypatch.setattr(a.tracker, "observe", lambda *_: (pose(0.84), None, "gps"))
    a(4, 1500, None, None, None)
    assert a.rows[-1]["v"] is None and a.rows[-1]["meter"] == "missing" and a.rows[-1]["power"] == 0
    a(5, 1840, None, None, None)
    assert a.status == "speed_missing"


def test_secondary_value_cannot_brake_or_infer_parking():
    a = driver(True)
    sample(a, 1240, 37, 16)
    a.decide(1360, pose(39.3), None, "fit", Projection(39.3, 0), 17, meter="contrast")
    assert a.status == "driving" and a.rows[-1]["power"] == 0
    assert sample(a, 1480, 39.7, 0) == sc.STOP and a.status == "stopped"
    b = driver(True)
    sample(b, 1240, 37, 8)
    assert (
        b.decide(1360, pose(39.3), None, "fit", Projection(39.3, 0), 0, meter="contrast") == sc.STOP
    )
    assert b.status == "invalid_contrast"


def test_measured_ground_speed_never_opens_pedals_or_gps(monkeypatch):
    a = driver(True)
    sample(a, 1250, 0.50, 15)
    a.contrast = SimpleNamespace(observe=lambda _: None)
    monkeypatch.setattr(sc, "speed", lambda _: None)
    monkeypatch.setattr(a.tracker, "observe", lambda *_: (pose(1.0), None, "fit"))
    a(3, 1375, None, None, None)
    assert a.rows[-1]["meter"] == "radar" and a.rows[-1]["v"] == 14.4
    assert a.rows[-1]["power"] == 0
    assert a.decide(1500, pose(1.5), None, "gps", Projection(1.5, 0), 11, meter="radar") == sc.STOP
    assert a.status == "invalid_motion"


def test_abrupt_speed_loss_latches_before_renewed_throttle():
    a = driver(True)
    sample(a, 1260, 0.9, 18)
    sample(a, 1390, 1.5, 17)
    assert sample(a, 1530, 1.55, 3) == sc.STOP
    assert a.status == "abrupt_stop"
    assert a.rows[-1]["power"] == a.rows[-1]["steer"] == 0
    assert sample(a, 1660, 1.6, 0) == sc.STOP
    assert a.rows[-1]["v"] == 3


def test_braking_weak_or_stale_evidence_does_not_count_as_an_impact():
    rows = [dict(ms=1020, v=18, power=0), dict(ms=1160, v=17, power=0)]
    assert sc.abrupt_stop(1300, 3, rows)
    assert not sc.abrupt_stop(1450, 3, rows)
    assert not sc.abrupt_stop(1300, None, rows)
    assert not sc.abrupt_stop(1300, 7, rows)
    assert not sc.abrupt_stop(1300, 3, [dict(rows[0], meter="radar"), rows[1]])
    assert not sc.abrupt_stop(1300, 3, [dict(rows[0], power=-1), rows[1]])


def test_confirmed_road_hazard_suppresses_power_brakes_once_and_latches():
    from scripts.pilot.black_russia_clearance import ObjectBox

    box = ObjectBox(7, 0.71, 992, 412, 1341, 568)
    a = sc.Scooter(None, [[0, 0], [40, 0]], pose(0), execute=True, road_model=object())
    assert sample(a, 1000) == sample(a, 1125) == sc.PROBE
    for i, (v, expected) in enumerate([(18, 0), (18, -1), (15, 0), (4, 0)]):
        a.decide(
            1250 + i * 125, pose(i), None, "fit", Projection(i, 0), v, boxes=[box] if i < 2 else []
        )
        assert a.rows[-1]["power"] == expected
    assert a.status == "road_obstacle" and a.rows[-1]["cmd"] == sc.STOP
    assert a.rows[-3]["objects"][0][0] == 7


def test_a_detector_failure_releases_before_motion(monkeypatch):
    a = sc.Scooter(None, [[0, 0], [40, 0]], pose(0), execute=True, road_model=object())
    monkeypatch.setattr(sc, "speed", lambda _: 0)
    monkeypatch.setattr(a.tracker, "observe", lambda *_: (pose(0), None, "fit"))
    assert a(0, 1000, None, None, None, object()) == sc.STOP
    assert a.status == "road_detector" and not a.rows


@pytest.mark.parametrize("reason", ["too_little_map", "weak_registration"])
def test_single_colour_dropout_is_neutral_and_keeps_real_timestamp(monkeypatch, reason):
    a = sc.Scooter(None, [[0, 0], [40, 0]], pose(0), execute=True, road_model=object())
    for i, v in enumerate([0, 0, 9, 13]):
        sample(a, 1000 + i * 130, x=i, v=v)
    monkeypatch.setattr(sc, "local_model", lambda *_: [])
    monkeypatch.setattr(sc, "speed", lambda _: 14)

    def gap(*args):
        raise Uncertain(reason)

    monkeypatch.setattr(a.tracker, "observe", gap)
    assert a(4, 1520, None, None, None, object()) == (0, 95)
    assert a.gaps[-1]["seq"] == 4 and len(a.rows) == 4

    def recovered(roi, t, v, previous):
        assert previous["ms"] == 1390
        return pose(4), None, "fit"

    monkeypatch.setattr(a.tracker, "observe", recovered)
    assert a(5, 1630, None, None, None, object())[0] != sc.STOP
    monkeypatch.setattr(a.tracker, "observe", gap)
    assert a(6, 1750, None, None, None, object()) == sc.STOP
    assert a.status == reason


def test_a_dropout_can_never_override_road_risk_or_position_jump(monkeypatch):
    from scripts.pilot.black_russia_clearance import ObjectBox

    a = sc.Scooter(None, [[0, 0], [40, 0]], pose(0), execute=True, road_model=object())
    for i, v in enumerate([0, 0, 9, 13]):
        sample(a, 1000 + i * 130, x=i, v=v)
    monkeypatch.setattr(sc, "local_model", lambda *_: [ObjectBox(7, 0.71, 992, 412, 1341, 568)])
    assert not a.pause_sample(4, 1510, 14, "jump", object())
    assert not a.pause_sample(4, 1510, 14, "too_little_map", object())
    assert not a.gaps


def alignment_driver(monkeypatch, reason="weak_registration"):
    driver = sc.Scooter(
        None, [[0, 0], [40, 0]], pose(0), execute=True, road_model=object(), wait_for_clear=True
    )
    for i, v in enumerate([0, 0, 9, 13, 16]):
        sample(driver, 1000 + i * 120, x=i, v=v)

    def gap(*args):
        raise Uncertain(reason)

    monkeypatch.setattr(sc, "local_model", lambda *_: [])
    monkeypatch.setattr(sc, "speed", lambda _: 18)
    monkeypatch.setattr(driver.tracker, "observe", gap)
    monkeypatch.setattr(driver.tracker, "verify_single", lambda *_: (pose(4.7), None, "alignment"))
    return driver


@pytest.mark.parametrize("reason", ["weak_registration", "low_align"])
def test_checked_update_coasts_once_then_requires_new_fit(monkeypatch, reason):
    d = alignment_driver(monkeypatch, reason)
    assert d(5, 1600, None, None, None, object()) == (0, 113)
    row = d.rows[-1]
    assert row["source"] == "alignment" and row["power"] == row["steer"] == 0 and not d.gaps
    assert row["gps"] is None
    monkeypatch.setattr(d.tracker, "observe", lambda *_: (pose(5.35), None, "fit"))
    assert d(6, 1720, None, None, None, object())[0] != sc.STOP
    assert d.rows[-1]["source"] == "fit"


@pytest.mark.parametrize("failure", ["gps", "dropout", "broad", "weak", "speed"])
def test_uncertain_frame_after_colour_recovery_is_terminal(monkeypatch, failure):
    d = alignment_driver(monkeypatch)
    assert d(5, 1600, None, None, None, object()) == (0, 113)
    if failure == "speed":
        monkeypatch.setattr(sc, "speed", lambda _: None)
    if failure != "dropout":
        p = Pose((5.5, 0), 0, 0.86, 0.58 if failure == "weak" else 0.85, -90, failure == "broad")
        monkeypatch.setattr(
            d.tracker, "observe", lambda *_: (p, None, "gps" if failure == "gps" else "fit")
        )
    assert d(6, 1720, None, None, None, object()) == sc.STOP
    assert d.status == "lost_reacquisition" and not d.gaps


@pytest.mark.parametrize(
    "failure", ["age", "compute", "road", "detector", "clock", "second", "bad_speed", "untrusted"]
)
def test_colour_recovery_cannot_override_motion_or_time_veto(monkeypatch, failure):
    d = alignment_driver(monkeypatch, "low_align")
    if failure in ("age", "compute", "clock"):
        ticks = {"age": [0, 0.19], "compute": [0, 0.11, 0.23], "clock": [0, 0.11, 0.16, 0.30]}[
            failure
        ]
        it = iter(ticks)
        monkeypatch.setattr(sc, "time", SimpleNamespace(monotonic=lambda: next(it)))
    if failure == "road":
        from scripts.pilot.black_russia_clearance import ObjectBox

        monkeypatch.setattr(sc, "local_model", lambda *_: [ObjectBox(7, 0.85, 950, 403, 1430, 710)])
    if failure == "detector":

        def broken(*_):
            raise RuntimeError("model")

        monkeypatch.setattr(sc, "local_model", broken)
    if failure == "second":
        d.rows[-2]["source"] = "alignment"
    if failure == "bad_speed":
        monkeypatch.setattr(sc, "speed", lambda _: None)
    if failure == "untrusted":
        d.execute = False
    out = d(5, 1600, None, None, None, object())
    assert (out[0] if isinstance(out, tuple) else out) == sc.STOP and d.finished
    if len(d.rows) > 5:
        assert d.rows[-1]["power"] == d.rows[-1]["steer"] == 0


def _long_ride():
    d = sc.Scooter(
        None,
        [(i * 40.0, 0.0) for i in range(6)],
        pose(0.0),
        execute=True,
        budget_ms=16000,
    )
    for t in range(0, 10600, 125):
        sample(d, t, max(0, t - 250) * 0.006, 0 if t <= 125 else 22)
        assert not d.finished
    return d


def test_time_handoff_keeps_steering_until_two_zeros_without_reapplying_gas():
    d = _long_ride()
    assert d.rows[-1]["wind_down"] == 5500
    assert "wind_down" not in d.rows[-2]
    for i, v in enumerate([20, 18, 16, 15, 13, 11, 9, 7, 5, 4, 3, 2, 1, 0, 0]):
        sample(d, 10625 + i * 125, 61.7 + i * 0.24, v)
        assert d.rows[-1]["power"] <= 0
        if not v:
            assert d.rows[-1]["steer"] == 0
        assert d.finished == (i == 14)
    assert d.status == "limit"
    assert d.rows[-1]["cmd"] == sc.STOP
    assert d.rows[-1]["s"] < 100


def test_deadline_is_hard_even_if_moving_and_coast_loses_the_dial():
    d = _long_ride()
    for i, t in enumerate(range(10625, 16001, 125)):
        sample(d, t, 62 + 0.65 * i, None if i == 2 else 23)
        assert d.rows[-1]["power"] <= 0
    assert any(r["power"] < 0 for r in d.rows if "wind_down" in r)
    assert d.rows[-1]["target"] == 0
    assert sample(d, 16125, 92, 23) == sc.STOP
    assert d.status == "limit"


@pytest.mark.parametrize("bad", [False, -1, 0, 123001, 125.0, None])
def test_bad_drive_budget_never_arms(bad):
    with pytest.raises(Uncertain, match="invalid_ride_budget"):
        sc.Scooter(None, [(0.0, 0.0), (12.0, 0.0)], pose(0.0), execute=True, budget_ms=bad)


def test_wind_down_does_not_override_an_impact():
    d = _long_ride()
    sample(d, 10625, 62, 27)
    assert sample(d, 10750, 62.2, 0) == sc.STOP
    assert d.status == "abrupt_stop"


def test_growth_gap_only_withholds_positive_pedal_and_keeps_steering():
    from scripts.pilot.black_russia_clearance import ObjectBox

    boxes = [
        [ObjectBox(0, 0.44, 906, 429, 935, 477)],
        [ObjectBox(0, 0.56, 907, 433, 936, 489)],
        [],
        [],
        [],
    ]
    d = sc.Scooter(
        None, [[0, 0], [32, 0]], pose(0), execute=True, road_model=object(), wait_for_clear=True
    )
    for i, b in enumerate(boxes):
        d.decide(i * 120, pose(0), None, "fit", Projection(0, 0), 0, boxes=b)
        assert not d.finished
    assert [bool(x.get("detection_gap")) for x in d.rows] == [False, False, True, True, False]
    assert [x["power"] for x in d.rows] == [0, 0, 0, 0, 1]
    assert all(r["road"] == "watch" for r in d.rows)
    assert all(r["cmd"] == sc.ride_code(0, r["steer"]) for r in d.rows[2:4])
    assert d.pause is None


@pytest.mark.parametrize("final", ["closed", "no_gauge", "released"])
def test_failed_packet_counters_never_authorize_another_leg(monkeypatch, final):
    s = SimpleNamespace(
        game=SimpleNamespace(adb=["adb", "-s", "dev"], guard=lambda: True),
        atlas=SimpleNamespace(raster=None),
    )
    native = {"trial_state": final, "frames": "3", "gas_state": "off", "gas_starts": "1"}

    def fail(adb, serial, guard, driver, **kwargs):
        for i in range(3):
            sample(driver, 1000 + i * 130)
        assert driver.rows[-1]["power"] == 1
        err = sc.TrialError("closed", stats=native)
        native.clear()
        raise err

    checked = []
    monkeypatch.setattr(sc, "first_pose", lambda session: pose(0))
    monkeypatch.setattr(sc, "sample", fail)
    monkeypatch.setattr(sc, "verify_release", lambda game, trip: checked.append(trip) or "off")
    result = sc.trial(s, "adb", "dev", [[0, 0], [30, 0]], execute=True)
    assert result["status"] == "interrupted" and checked == [False]
    assert result["interrupted_trial"] == {
        "trial_state": final,
        "frames": "3",
        "gas_state": "off",
        "gas_starts": "1",
    }
    assert "test" not in result and "throttle_trip" not in result


def test_surveyed_terminal_look_is_explicit_and_retains_route_and_speed():
    path = [(0.0, 0.0), (25.0, 0.0), (49.0, 0.0)]
    plain = sc.Scooter(None, path, pose(0))
    soft = sc.Scooter(None, path, pose(0), smooth_finish=True)
    assert not plain.envelope.smooth_finish
    assert soft.envelope.smooth_finish
    assert plain.course.length == soft.course.length == 49.0
    assert plain.envelope.pace(35.0, 12.0).speed == soft.envelope.pace(35.0, 12.0).speed
    assert soft.envelope.pace(35.0, 12.0).look == 11.0
    with pytest.raises(Uncertain, match="invalid_finish_mode"):
        sc.Scooter(None, path, pose(0), smooth_finish="no")


@pytest.mark.parametrize(
    "smooth,used,expected", [(True, False, 1), (True, True, 0), (False, False, 0)]
)
def test_verified_tail_command_is_latched_and_followed_by_zero(smooth, used, expected):
    path = [(0.0, 0.0), (25.0, 0.0), (48.0, 0.0)]
    d = sc.Scooter(None, path, pose(0), smooth_finish=smooth, execute=True, road_model=object())
    d.has_driven = True
    d._finish_tick_used = used
    # Decelerating history immediately before the final two measured positions.
    for t, x, v in [(910, 44.38, 9), (1040, 44.8, 8), (1170, 45.16, 6), (1300, 45.38, 5)]:
        d.rows.append(
            dict(
                ms=t,
                x=x,
                y=0.61,
                yaw=0,
                dir=0,
                s=x,
                v=v,
                off=0.61,
                turn=-12.0,
                steer=0,
                power=0,
                source="fit",
                meter="ocr",
                road="watch",
                score=0.91,
                fine=0.93,
                objects=[],
            )
        )
    for t, x in [(1430, 45.54), (1560, 45.69)]:
        d.decide(t, Pose((x, 0.61), 0, 0.91, 0.93, -90), None, "fit", Projection(x, 0.61), 4)
    assert not d.finished
    assert [r["power"] for r in d.rows[-2:]] == [expected, 0]
    assert d._finish_tick_used is (used or bool(expected))
    assert sum(bool(r.get("finish_tick")) for r in d.rows) == expected
    assert all(r["road"] == "watch" for r in d.rows[-2:])


@pytest.mark.parametrize("mode", [True, 1, "yes"])
def test_axis_coast_requires_a_detector_and_boolean(mode):
    with pytest.raises(Uncertain, match="invalid_axis_mode"):
        sc.Scooter(None, [(0.0, 0.0), (30.0, 0.0)], pose(0), axis_coast=mode)

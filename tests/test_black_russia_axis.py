"""Analytic road patches only. No APK, world atlas or account needed."""

from dataclasses import replace

import cv2
import numpy as np
import pytest

from scripts.pilot import black_russia_axis as axis
from scripts.pilot.black_russia_field import Pose
from scripts.pilot.black_russia_radar import Uncertain


def history(**override):
    x = dict(source="fit", meter="ocr", road="watch", turn=0.0, power=0, steer=0, off=0.14, v=27)
    x.update(override)
    return x


def chart(monkeypatch, across=False, contrast=60):
    monkeypatch.setattr(axis, "PXM", 1.0)
    monkeypatch.setattr(axis, "ORIGIN", 224.0)
    monkeypatch.setattr(axis, "mini_angle", lambda _: 90.0)
    # Construct a straight lane with no longitudinal cue, optionally add junctions.
    y, x = np.mgrid[:448, :448]
    a = np.full((448, 448), 65, np.uint8)
    a[abs(y - 224) < 9] += contrast
    if across:
        a[(abs(x - 224) < 10) | (abs(x - 190) < 10)] = 131

    def picture(point):
        loc = np.array(point) - axis.offset(0)
        center = np.array([224.0, 224.0]) + loc * np.array([1.0, -1.0])
        m = cv2.getRotationMatrix2D(tuple(center), 90, 2.0)
        m[:, 2] += [116, 116] - center
        return cv2.cvtColor(cv2.warpAffine(a, m, (234, 234)), cv2.COLOR_GRAY2BGR)

    return picture([0.0, 0.0]), picture([1.083, 0.0]), a


def measure(frames, *, prior=None, rejected=None, seconds=0.15, previous=None, speed=25):
    p = Pose((0.0, 0.0), 0.0, 0.99, 0.98, -90.0)
    return axis.estimate(
        *frames,
        prior or p,
        rejected or replace(p, xy=(4.11, 0.0)),
        seconds=seconds,
        previous=previous or history(),
        speed=speed,
    )


def test_one_missing_axis_is_labelled_and_never_promoted_to_a_fit(monkeypatch):
    frames = chart(monkeypatch)
    q = measure(frames)
    assert type(q) is axis.AxisHold
    assert q.xy == pytest.approx((0.15 * 26 / 3.6, 0.0))
    assert q.luma == q.detail == 0.0
    nxt = Pose((q.xy[0] + 1.0, 0.04), 0.0, 0.96, 0.97, -90.0)
    prev = history(source="alignment", axis_hold=True, v=25)
    axis.corroborate(q, nxt, seconds=0.14, previous=prev, speed=24)
    with pytest.raises(Uncertain):
        measure(frames, prior=q)
    with pytest.raises(Uncertain):
        axis.corroborate(q, q, seconds=0.14, previous=prev, speed=24)


@pytest.mark.parametrize(
    "reason",
    [
        "junction",
        "no contrast",
        "previous",
        "current",
        "different mask",
        "arrow",
        "uncertain transverse",
        "singular",
    ],
)
def test_disagreement_in_either_frame_or_mask_vetoes(monkeypatch, reason):
    a, b, r = chart(
        monkeypatch, across=reason == "junction", contrast=0 if reason == "no contrast" else 60
    )
    if reason == "previous":
        a = cv2.flip(a, 1)
    if reason == "current":
        b = np.roll(b, 7, axis=1)
    if reason == "arrow":
        monkeypatch.setattr(axis, "mini_angle", lambda _: 115.0)
    if reason in ("different mask", "uncertain transverse", "singular"):
        old = axis._profile

        def profile(*args):
            if args[1] is r and args[-1] is axis.winter_signal:
                if reason == "uncertain transverse":
                    return (0.94, 0.0003, 0.0002, 0.045, 0.02)
                if reason == "singular":
                    return (0.94, 0.0003, 0.0002, 0.0007, 0.001)
                return (0.94, 0.0003, 0.015, 0.045, 0.04)
            return old(*args)

        monkeypatch.setattr(axis, "_profile", profile)
    with pytest.raises(Uncertain):
        measure((a, b, r))


@pytest.mark.parametrize(
    "bad",
    [
        dict(power=1),
        dict(power=-1),
        dict(steer=35),
        dict(road="stop"),
        dict(objects=[1]),
        dict(detection_gap=True),
        dict(wind_down=2800),
        dict(facade=True),
        dict(meter="contrast"),
        dict(source="alignment"),
        dict(v=7),
        dict(v=None),
        dict(v=30),
        dict(off=1.2),
        dict(turn=-7),
        dict(turn=True),
        dict(turn=np.nan),
    ],
)
def test_bad_speed_or_busy_scene_excluded(monkeypatch, bad):
    with pytest.raises(Uncertain, match="axis_history"):
        measure(chart(monkeypatch), previous=history(**bad))


@pytest.mark.parametrize(
    "update",
    [
        dict(xy=(-4.11, 0)),
        dict(xy=(4.11, 0.45)),
        dict(xy=(5, 0)),
        dict(xy=(2.7, 0.1)),
        dict(arrow=-83.0),
        dict(yaw=-3.0),
        dict(luma=0.6),
        dict(detail=np.nan),
        dict(broad=True),
    ],
)
def test_no_sideways_shove_rotation_or_long_teleport(monkeypatch, update):
    p = Pose((4.11, 0.0), 0.0, 0.99, 0.98, -90.0)
    with pytest.raises(Uncertain):
        measure(chart(monkeypatch), rejected=replace(p, **update))


@pytest.mark.parametrize(
    "reason",
    [
        "stale",
        "missing",
        "turn",
        "lateral",
        "late",
        "accelerating",
        "weak",
        "absent",
        "wrong",
        "far",
        "repeat",
        "no_motion",
    ],
)
def test_next_measurement_is_strictly_required(monkeypatch, reason):
    q = measure(chart(monkeypatch))
    prev = history(source="alignment", axis_hold=True, v=25)
    nxt = Pose((q.xy[0] + 1.0, 0.04), 0.0, 0.96, 0.97, -90.0)
    if reason == "missing":
        prev["meter"] = "missing"
    if reason == "wrong":
        prev["axis_hold"] = False
    if reason == "repeat":
        prev["source"] = "fit"
    if reason == "accelerating":
        prev["power"] = 1
    if reason == "weak":
        nxt = replace(nxt, broad=True)
    if reason == "turn":
        nxt = replace(nxt, arrow=-100.0)
    if reason == "lateral":
        nxt = replace(nxt, xy=(q.xy[0] + 1.0, 0.37))
    if reason == "no_motion":
        nxt = replace(nxt, xy=q.xy)
    if reason == "far":
        nxt = replace(nxt, xy=(q.xy[0] + 1.7, 0.03))
    with pytest.raises(Uncertain, match="axis_reacquisition"):
        axis.corroborate(
            q,
            nxt,
            seconds=0.265 if reason == "stale" else 0.05 if reason == "late" else 0.14,
            previous=prev,
            speed=None if reason == "absent" else 24,
        )


def axis_driver(monkeypatch, *, enabled=True, finish=40.0, initial=16.0):
    from scripts.pilot import black_russia_scooter as sc
    from scripts.pilot import black_russia_vehicle as vehicle

    a, b, r = chart(monkeypatch)
    path = [(-initial, 0.0), (0.0, 0.0), (finish / 2, 0.0), (finish, 0.0)]
    p = Pose((0.0, 0.0), 0.0, 0.99, 0.98, -90.0)
    d = sc.Scooter(
        r,
        path,
        replace(p, xy=(-initial, 0.0)),
        execute=True,
        road_model=object(),
        axis_coast=enabled,
    )
    d.has_driven = True
    d.tracker.last_good = 1000
    d.tracker.last_roi = a
    d.tracker.pose = p
    for j in range(4):
        x = float(j - 3)
        d.rows.append(
            history(
                x=x,
                y=0.0,
                yaw=0.0,
                dir=0.0,
                s=initial + x,
                ms=1000 + 130 * (j - 3),
                off=0.0,
                score=0.99,
                fine=0.98,
                objects=[],
            )
        )
    monkeypatch.setattr(sc, "local_model", lambda *_: [])
    monkeypatch.setattr(sc, "speed", lambda _: 25)
    monkeypatch.setattr(vehicle, "line", lambda _: None)
    monkeypatch.setattr(vehicle, "relocate", lambda *_: replace(p, xy=(4.11, 0.0)))
    return d, b, sc, vehicle


def test_rejected_alias_coasts_once_and_cannot_chain(monkeypatch):
    d, b, sc, vehicle = axis_driver(monkeypatch)
    assert d(4, 1150, b, None, None, object())[0] == 0
    r = d.rows[-1]
    assert r["axis_hold"] and r["source"] == "alignment"
    assert r["power"] == r["steer"] == r["score"] == r["fine"] == 0
    assert d.tracker.last_good == 1000 and d.tracker.last_roi is None
    assert d(5, 1290, b, None, None, object()) == sc.STOP
    assert d.status == "lost_reacquisition"


def test_rejected_alias_needs_new_primary_motion(monkeypatch):
    d, b, sc, vehicle = axis_driver(monkeypatch)
    assert d(4, 1150, b, None, None, object())[0] == 0
    monkeypatch.setattr(vehicle, "relocate", lambda *_: Pose((2.1, 0.0), 0.0, 0.93, 0.91, -90.0))
    assert d(5, 1290, b, None, None, object())[0] != sc.STOP
    assert d.rows[-1]["source"] == "fit" and d.tracker.last_good == 1290


@pytest.mark.parametrize(
    "reason",
    [
        "disabled",
        "near end",
        "early",
        "traffic",
        "steering",
        "bad time",
        "previous gas",
        "previous turn",
        "lack speed",
        "sideways",
        "prior object",
    ],
)
def test_axis_guard_never_normalizes_an_untrusted_scene(monkeypatch, reason):
    d, b, sc, vehicle = axis_driver(
        monkeypatch,
        enabled=reason != "disabled",
        finish=20.0 if reason == "near end" else 40.0,
        initial=8.0 if reason == "early" else 16.0,
    )
    from scripts.pilot.black_russia_clearance import ObjectBox

    if reason == "traffic":
        monkeypatch.setattr(sc, "local_model", lambda *_: [ObjectBox(2, 0.9, 630, 305, 1250, 755)])
    if reason == "steering":
        d.rows[-2]["steer"] = 11
    if reason == "previous turn":
        d.rows[-1]["turn"] = -18
    if reason == "previous gas":
        d.rows[-2]["power"] = 1
    if reason == "prior object":
        d.rows[-3]["objects"] = [[2, 0.9, 765, 353, 1226, 672]]
    if reason == "lack speed":
        monkeypatch.setattr(sc, "speed", lambda _: None)
    if reason == "bad time":
        # At 280 ms the ordinary motion gate sits at 5.92 m. Ensure
        # this case actually reaches the optional recovery branch.
        monkeypatch.setattr(vehicle, "relocate", lambda *_: Pose((6.1, 0), 0.0, 0.99, 0.97, -90.0))
    if reason == "sideways":
        monkeypatch.setattr(
            vehicle, "relocate", lambda *_: Pose((4.11, 1.0), 0.0, 0.99, 0.97, -90.0)
        )
    assert d(4, 1280 if reason == "bad time" else 1150, b, None, None, object()) == sc.STOP
    assert d.finished and not d.gaps

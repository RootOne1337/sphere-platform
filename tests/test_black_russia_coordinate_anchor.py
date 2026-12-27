"""An admitted checkpoint is only one part of a stationary stop proof."""

from dataclasses import replace
from itertools import repeat
from math import nan

import numpy as np
import pytest

from scripts.pilot import black_russia_coordinate_anchor as anchor
from scripts.pilot.black_russia_coordinates import Cords, Reader, white
from scripts.pilot.black_russia_field import Pose
from scripts.pilot.black_russia_radar import Shift, Uncertain
from tests.test_black_russia_alignment import scene
from tests.test_black_russia_parked_view import frame_of


def build(**kwargs):
    # Simulate just the line decoder. Map fits, freshness, zero-speed OCR,
    # gauge checks, relative registration and geometry use production code.
    roi, atlas, _, _, here = scene(noise=False, **kwargs)
    f, _ = frame_of(90)
    f[43:277, 43:277] = roi
    t = np.deg2rad(np.arange(138, 196))[:, None]
    r = np.arange(123, 132)[None, :]
    f[np.rint(159.5 + r * np.sin(t)).astype(int), np.rint(159.5 + r * np.cos(t)).astype(int)] = (
        30,
        30,
        225,
    )
    c = Cords(*here, 10.62, 0.0)
    before = anchor.AnchorFrame(f, 100, 1, object(), True, True)
    a = replace(before, frame=f.copy(), ms=390, capture_seq=4)
    b = replace(before, frame=f.copy(), ms=590, capture_seq=5)
    a.frame[740:755, 1160:1190] = 100
    b.frame[740:755, 1170:1200] = 100
    reader = object.__new__(Reader)
    reader.lookup = {}
    reader.history = lambda _: set()
    reader.rows = lambda _: iter(())
    reader.latest = lambda _: c
    route = dict(
        columns=["x", "y", "z", "s", "kmh_ceiling"],
        geometry_pass=True,
        problems=[],
        samples=[[c.x, c.y + i, 10.0, 30 + i, 0 if abs(i) == 30 else 25] for i in range(-30, 31)],
    )
    return dict(
        reader=reader,
        raster=atlas,
        route=route,
        first=a,
        second=b,
        checkpoint=c,
        before=before,
        request_ms=140,
        now_ms=630,
        expected_s=30,
        support_z=lambda *_: [10.0],
        reason="unobservable_axis",
        released=True,
        attempted=False,
    )


@pytest.fixture(scope="module")
def sample():
    return build()


def reject(sample, error, **changes):
    with pytest.raises(Uncertain, match=error):
        anchor.validate_anchor(**(sample | changes))


def test_unique_local_radar_and_fresh_independent_zeroes(sample, monkeypatch):
    fits = []
    original = anchor.local_fit

    def check(*args, acquire):
        fits.append(acquire)
        return original(*args, acquire=acquire)

    monkeypatch.setattr(anchor, "local_fit", check)
    result = anchor.validate_anchor(**sample)
    assert fits == [False] * 6
    assert result.station == pytest.approx(30.0)
    assert result.heading == 90.0
    assert result.yaw == pytest.approx(90.0, abs=0.01)
    assert result.ground_z == 10.0
    assert result.xy == sample["checkpoint"].xy
    assert result.expires_ms == 980
    assert [p.ms for p in result.local_pair] == [390, 590]
    assert all(p.speed == 0 and p.idle for p in result.local_pair)


@pytest.mark.parametrize(
    "bad",
    [
        {"reason": "road_obstacle"},
        {"reason": "global_local_disagreement"},
        {"reason": "stale"},
        {"reason": None},
        {"released": 1},
        {"released": False},
        {"attempted": 0},
        {"attempted": True},
        {"raster": np.zeros((128, 128), np.uint8)},
    ],
)
def test_no_guard_relaxation(sample, bad):
    reject(sample, "checkpoint_guard", **bad)


@pytest.mark.parametrize(
    "bad",
    [
        {"request_ms": 99},
        {"request_ms": 390},
        {"request_ms": True},
        {"now_ms": 981},
        {"now_ms": 589},
        {"now_ms": 630.0},
    ],
)
def test_timing(sample, bad):
    reject(sample, "checkpoint_expired", **bad)


@pytest.mark.parametrize(
    ("which", "value"),
    [
        ("first", dict(ms=516)),
        ("first", dict(capture_seq=1)),
        ("second", dict(capture_seq=7)),
        ("before", dict(ms=-1)),
        ("second", dict(ms=True)),
    ],
)
def test_no_duplicate_or_nonconsecutive_capture(sample, which, value):
    reject(sample, "checkpoint_expired", **{which: replace(sample[which], **value)})


def test_late_pair_even_if_fresh_now(sample):
    reject(
        sample,
        "checkpoint_expired",
        first=replace(sample["first"], ms=20111),
        second=replace(sample["second"], ms=20200),
        now_ms=20204,
    )


def test_reused_buffer_or_another_session(sample):
    reject(
        sample,
        "checkpoint_source",
        second=replace(sample["second"], frame=sample["first"].frame.copy()),
    )
    for name in ("before", "first", "second"):
        reject(sample, "checkpoint_source", **{name: replace(sample[name], session=object())})
    for name in ("before", "first"):
        reject(
            sample,
            "checkpoint_source",
            second=replace(sample["second"], frame=sample[name].frame.view()),
        )


@pytest.mark.parametrize(
    "change",
    [
        {"neutral": False},
        {"world_hud": False},
        {"world_hud": 1},
        {"frame": None},
        {"frame": np.zeros((12, 12, 3), np.uint8)},
    ],
)
def test_no_panels_or_missing_telemetry(sample, change):
    reject(sample, "checkpoint_hud", first=replace(sample["first"], **change))


@pytest.mark.parametrize("speed", [None, False, 1, 0.0, -1])
def test_speed_must_be_an_ocr_zero_in_all_three(sample, monkeypatch, speed):
    for name in ("before", "first", "second"):
        selected = sample[name].frame
        monkeypatch.setattr(
            anchor, "read_frame", lambda frame, selected=selected: speed if frame is selected else 0
        )
        reject(sample, "checkpoint_speed")


@pytest.mark.parametrize("func", ["active", "out_of_fuel"])
def test_acceleration_or_fuel_veto(sample, monkeypatch, func):
    monkeypatch.setattr(anchor, func, lambda frame: frame is sample["before"].frame)
    reject(sample, "checkpoint_hud")


def test_planar_layout_preserves_all_reader_pixels(sample):
    raw = sample["before"].frame
    planar = anchor._planar(raw)
    assert np.array_equal(raw, planar)
    assert np.array_equal(white(raw), white(planar))


def test_old_line_and_changed_latest_and_malformed_footer(sample, monkeypatch):
    reader, c = sample["reader"], sample["checkpoint"]
    reject(sample, "checkpoint_reader", reader=object())
    reject(sample, "checkpoint_mismatch", checkpoint=None)
    reject(sample, "checkpoint_mismatch", checkpoint=replace(c, x=c.x + 0.001))
    monkeypatch.setattr(reader, "history", lambda _: {c})
    reject(sample, "stale_or_changed_response")
    monkeypatch.setattr(reader, "history", lambda _: set())
    monkeypatch.setattr(
        reader,
        "latest",
        lambda frame: (
            c if np.array_equal(frame, sample["first"].frame) else replace(c, z=c.z + 0.001)
        ),
    )
    reject(sample, "stale_or_changed_response")

    def incomplete(frame):
        if np.array_equal(frame, sample["second"].frame):
            raise Uncertain("unverified_response")
        return c

    monkeypatch.setattr(reader, "latest", incomplete)
    reject(sample, "unverified_response")
    monkeypatch.setattr(reader, "latest", lambda _: c)
    monkeypatch.setattr(reader, "rows", lambda _: [np.zeros((19, 1920), dtype=np.uint8)])
    reject(sample, "unverified_response")


@pytest.mark.parametrize(
    "shift",
    [
        Shift(0, (0.52, 0), 0.99, 0.1),
        Shift(0.81, (0.0, 0.0), 0.99, 0.1),
        Shift(0, (0.0, 0.0), 0.63, 0.1),
    ],
)
def test_end_to_end_drift_cannot_accumulate(sample, monkeypatch, shift):
    small = Shift(0, (0.26, 0), 0.99, 0.1)
    sequence = iter([small, small, shift])
    monkeypatch.setattr(anchor, "relative_fit", lambda *_: next(sequence))
    reject(sample, "checkpoint_moved")


def test_real_radar_drift_despite_zero_speed(sample):
    f = sample["second"].frame.copy()
    f[80:240, 80:240] = np.roll(f[80:240, 80:240], 4, axis=0)
    reject(sample, "not_stationary|checkpoint_moved", second=replace(sample["second"], frame=f))


@pytest.mark.parametrize("prior", [True, None, nan, float("inf"), "30", 28.14, 31.86, 300])
def test_independent_station_is_mandatory(sample, prior):
    reject(sample, "checkpoint_route|checkpoint_position", expected_s=prior)


def test_review_axis_branch_vertical_and_direction(sample):
    route, c = sample["route"], sample["checkpoint"]
    reject(sample, "unreviewed_speeds", route=route | {"geometry_pass": False})
    p = np.asarray(route["samples"])

    def moved(col, delta):
        q = p.copy()
        q[:, col] += delta
        return route | {"samples": q.tolist()}

    reject(sample, "checkpoint_position", route=moved(0, 1.26))
    reject(sample, "checkpoint_layer", route=moved(2, 0.26))
    reject(sample, "checkpoint_alignment", route=moved(1, -2 * (p[:, 1] - c.y)))
    full = np.vstack([p, p[-2::-1]])
    full[:, 3] = np.arange(len(full))
    full[60, 4] = 20
    reject(sample, "checkpoint_position", route=route | {"samples": full.tolist()})
    with pytest.raises(Uncertain, match="checkpoint_alignment"):
        anchor._axis(route, replace(c, heading=6.01), 30)
    with pytest.raises(Uncertain, match="checkpoint_position"):
        anchor._axis(route, replace(c, y=c.y - 20), 10)


@pytest.mark.parametrize(
    "levels", [None, [], [10.0, nan], [10.05, 10.0], [10.2], [11.0], [True], repeat(10.0)]
)
def test_ground_must_be_unique_finite_and_at_the_rider_height(sample, levels):
    reject(
        sample, "checkpoint_ground|checkpoint_layer|checkpoint_height", support_z=lambda *_: levels
    )


def test_physical_support_at_exact_checkpoint_not_nearest_route(sample):
    c = sample["checkpoint"]
    called = []

    def levels(x, y):
        called.append((x, y))
        return 2.0, 9.99, 10.01, 17.0

    result = anchor.validate_anchor(**(sample | dict(support_z=levels)))
    assert result.ground_z == 10.01
    assert called == [c.xy]


@pytest.mark.parametrize("pattern", ["periodic", "stripe"])
def test_periodic_map_cannot_supply_longitudinal_evidence(pattern):
    args = build(**{pattern: True})
    roi = anchor.tile(args["first"].frame)
    p = anchor.local_fit(roi, args["raster"], args["checkpoint"].xy, 90.0, acquire=False)
    assert p.luma > 0.99
    with pytest.raises(Uncertain, match="checkpoint_alias"):
        anchor._distinct(roi, args["raster"], p)
    reject(args, "checkpoint_alias|ambiguous_alignment")


@pytest.mark.parametrize(
    "field,value",
    [
        ("broad", True),
        ("luma", 0.71),
        ("detail", 0.67),
        ("yaw", 97.0),
        ("arrow", 4.0),
        ("xy", (0.0, 3.0)),
    ],
)
def test_not_a_global_pose_or_weak_local_pose(sample, monkeypatch, field, value):
    p = Pose(sample["checkpoint"].xy, 90.0, 0.93, 0.89, 0.0)
    monkeypatch.setattr(anchor, "local_fit", lambda *a, **kw: replace(p, **{field: value}))
    reject(sample, "checkpoint_fit")


def test_radar_seed_lock_and_local_pair_disagreement(sample, monkeypatch):
    c = sample["checkpoint"]
    p = Pose(c.xy, 90.0, 0.93, 0.89, 0.0)
    monkeypatch.setattr(
        anchor, "local_fit", lambda roi, raster, xy, *a, **kw: replace(p, xy=tuple(xy))
    )
    reject(sample, "checkpoint_axis")
    other = replace(p, xy=(c.x, c.y + 0.21))
    series = iter([p] * 3 + [other] * 3)
    monkeypatch.setattr(anchor, "local_fit", lambda *a, **kw: next(series))
    reject(sample, "checkpoint_disagreement")

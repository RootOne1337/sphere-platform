"""Synthetic room checks. No external files, screen capture or network."""

import numpy as np
import pytest

from scripts.pilot import black_russia_room_fix as mod
from scripts.pilot.black_russia_coordinates import Cords, Reader, parse

V = mod.Volume((20, 200, 2499), (50, 250, 2508))
LINE = "33.500000,219.765000,2501.040000,238.000000"
FIX = Cords(33.50, 219.765, 2501.04, 238.0)


@pytest.mark.parametrize(
    "low,high",
    [
        ((0, 0, 0), (1, 3, 200)),
        ((0, 0), (1, 2, 3)),
        ((-50, 5, 0), (-50, 8, 1)),
        (("1", 0, 2), (4, 1, 3)),
        ((True, 0, 0), (2, 2, 2)),
        ((0, np.nan, 0), (1, 2, 3)),
        ((-3000, -3000, 0), (3000, 3000, 3)),
        ([1, 2, 3], (2, 3, 4)),
    ],
)
def test_volume_is_small_and_well_formed(low, high):
    with pytest.raises(ValueError):
        mod.Volume(low, high)


def tokens(line):
    return [(c, 0.984, 0.043) for c in line]


def test_room_coordinates_do_not_loosen_exterior_parser():
    with pytest.raises(mod.Uncertain):
        parse(LINE)
    assert mod._position(tokens(LINE), V) == FIX


@pytest.mark.parametrize(
    "line",
    [
        LINE + "1",
        LINE.replace("33.", "53."),
        LINE.replace("219.", "21."),
        LINE.replace("2501.", "2481."),
        LINE.replace("238.", "365."),
        LINE.replace("040000", "04000"),
        LINE.replace("5", "S"),
        "",
    ],
)
def test_coordinate_domain(line):
    with pytest.raises(mod.Uncertain):
        mod._position(tokens(line), V)


@pytest.mark.parametrize(
    "s,m", [(0.87, 0.05), (0.98, 0.003), (0.92, np.nan), (np.inf, 0.4), (0.5, 0.2)]
)
def test_bad_votes(s, m):
    t = tokens(LINE)
    t[0] = (LINE[0], s, m)
    with pytest.raises(mod.Uncertain):
        mod._position(t, V)


def row_example(world):
    random = np.random.default_rng(42)
    row = np.zeros((19, 1920), np.uint8)
    tiles = {}
    lookup = {}
    for c in "0123456789":
        width = 5 if c == "1" else 10
        patch = (random.random((19, width)) > 0.53).astype(np.uint8) * 255
        tiles[c] = patch
        lookup[c] = [(mod.glyph(patch), width)]
    for x, c in [(51, "1"), *((112 + 12 * i, c) for i, c in enumerate(world))]:
        a = tiles[c]
        row[:, 1200 + x : 1200 + x + a.shape[1]] = a
    return row, lookup


@pytest.mark.parametrize("code", ["2", "483", "26754"])
def test_room_digits(code):
    row, lookup = row_example(code)
    assert mod._signature(row, 1200, lookup) == code


@pytest.mark.parametrize("code", ["", "0", "02", "263473"])
def test_unknown_world(code):
    row, lookup = row_example(code)
    with pytest.raises(mod.Uncertain):
        mod._signature(row, 1200, lookup)


def test_wrong_interior_or_trailing_ink():
    row, lookup = row_example("2")
    row[:, 1251:1256] = 0
    with pytest.raises(mod.Uncertain):
        mod._signature(row, 1200, lookup)
    row, lookup = row_example("2")
    row[:, 1333:1338] = 255
    with pytest.raises(mod.Uncertain):
        mod._signature(row, 1200, lookup)


def stub(monkeypatch, values=(FIX, FIX), old=()):
    r = object.__new__(mod.RoomReader)
    r.base = object.__new__(Reader)
    r.volume = V
    r.base.lookup = {}
    q = iter(values)
    monkeypatch.setattr(r, "latest", lambda frame: next(q))
    monkeypatch.setattr(r.base, "rows", lambda frame: old)
    monkeypatch.setattr(mod, "_votes", lambda row, *args: ((pt, 1200) for pt in row))
    return r


def pair(r, gap=0.3, stationary=True):
    return r.pair(object(), object(), object(), gap=gap, stationary=stationary)


@pytest.mark.parametrize("gap", [-0.3, 0, 0.079, True, 3.01, np.nan, "1"])
def test_bad_age(monkeypatch, gap):
    with pytest.raises(mod.Uncertain):
        pair(stub(monkeypatch), gap=gap)


def test_require_two_fresh_linked_readings(monkeypatch):
    earlier = Cords(33.49, 219.765, 2501.04, 238.0)
    assert pair(stub(monkeypatch, old=[[earlier]])) == FIX
    for r in (
        stub(monkeypatch, old=[[FIX]]),
        stub(monkeypatch, old=[[earlier], []]),
        stub(monkeypatch, values=(FIX, earlier)),
    ):
        with pytest.raises(mod.Uncertain):
            pair(r)
    with pytest.raises(mod.Uncertain):
        pair(stub(monkeypatch), stationary=False)
    a = object()
    with pytest.raises(mod.Uncertain):
        stub(monkeypatch).pair(object(), a, a, gap=0.55, stationary=True)


def test_vote_conflicts_and_cross_world(monkeypatch):
    r = stub(monkeypatch)
    row, _ = row_example("2")
    r._prefix = row[:, 1200:1306] > 207
    r._world = "2"
    monkeypatch.setattr(mod, "_signature", lambda *a: "2")
    monkeypatch.setattr(mod, "_votes", lambda *a: [(FIX, 1200)] * 2)
    assert r.decode(row) == FIX
    monkeypatch.setattr(mod, "_signature", lambda *a: "3")
    with pytest.raises(mod.Uncertain):
        r.decode(row)
    monkeypatch.setattr(mod, "_signature", lambda *a: "2")
    monkeypatch.setattr(mod, "_votes", lambda *a: [(FIX, 1200), (Cords(1, 2, 3, 4), 1200)])
    with pytest.raises(mod.Uncertain):
        r.decode(row)

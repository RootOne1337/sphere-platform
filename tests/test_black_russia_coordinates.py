"""A checkpoint can never default to sending a command or using stale coordinates."""

import numpy as np
import pytest

from scripts.pilot import black_russia_coordinates as coords
from scripts.pilot import black_russia_stride as stride
from scripts.pilot.black_russia_radar import Uncertain


@pytest.mark.parametrize(
    "line",
    [
        "1.0,2.0,3.0,4.0",
        "",
        "Not a coordinate",
        "-1.300000,1.000000,1.000000,360.060000",
        "3510.000000,0.000000,0.000000,20.000000",
        "0.000000,0.000000,0.000000,-3.000000",
        "nan,0.000000,0.000000,0.000000",
        "001.000000,1.000000,1.000000,1.000000",
        "1.012345,3.022222,7.000000,198.750000 /other",
    ],
)
def test_strict_numbers_and_domain(line):
    with pytest.raises(Uncertain):
        coords.parse(line)


def test_values_require_two_identical_new_responses():
    a = coords.parse("5.125000,-99.000000,0.000000,0.000000")
    b = coords.parse("5.125000,-99.000002,0.000000,0.000000")
    assert a.xy == (5.125, -99)
    assert coords.fresh_pair({a}, b, b) == b
    for old, x, y in [({a}, a, a), (set(), a, b)]:
        with pytest.raises(Uncertain):
            coords.fresh_pair(old, x, y)


def test_weak_character_rejected_even_with_other_valid_numbers():
    line = coords.REFERENCE
    good = [(c, 0.98, 0.12) for c in line]
    assert coords.choose(good) == coords.parse(line)
    for low, margin in ((0.77, 0.12), (0.99, 0.001)):
        with pytest.raises(Uncertain):
            coords.choose(good[:-1] + [(line[-1], low, margin)])


def test_one_database_across_processes_with_final_send_guard(tmp_path):
    a = coords.cooldown(tmp_path, clock=lambda: 100)
    with pytest.raises(Uncertain):
        coords.cooldown(tmp_path, clock=lambda: 100)
    coords._reserve(tmp_path, clock=lambda: 120, prior=a)
    with pytest.raises(Uncertain):
        coords._reserve(tmp_path, clock=lambda: 120, prior=a)
    for t in (25, 100, 159, 179.91):
        with pytest.raises(Uncertain):
            coords.cooldown(tmp_path, clock=lambda: t)
    b = coords.cooldown(tmp_path, clock=lambda: 180)
    with pytest.raises(Uncertain):
        coords._reserve(tmp_path, clock=lambda: 239, prior=b)
    assert coords.cooldown(tmp_path, clock=lambda: 240) == 240


def test_cannot_read_missing_or_malformed_reference():
    for frame in (None, np.zeros((100, 100, 3), np.uint8), np.zeros((1080, 1920, 3), np.uint8)):
        with pytest.raises(Uncertain):
            coords.Reader(frame)


def test_fallback_is_opt_in_never_on_focus_loss_or_motion(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(coords, "request_once", lambda *a: events.append(1))
    marker = stride.Anchor((2, 3), 90.0)
    monkeypatch.setattr(stride, "first_lock", lambda s: marker)
    assert coords.locate(None, tmp_path, allow_fallback=True) == marker
    for reason in ("moving_start", "wrong_screen_keyboard", "wrong_device", "ambiguous_site"):

        def miss(s, why=reason):
            raise Uncertain(why)

        monkeypatch.setattr(stride, "first_lock", miss)
        with pytest.raises(Uncertain):
            coords.locate(None, tmp_path)
        if reason != "ambiguous_site":
            with pytest.raises(Uncertain):
                coords.locate(None, tmp_path, allow_fallback=True)
    assert not events
    coords.locate(None, tmp_path, allow_fallback=True)
    assert events == [1]


def test_clipped_header_does_not_fall_back_to_an_old_row(monkeypatch):
    reader = object.__new__(coords.Reader)
    monkeypatch.setattr(reader, "rows", lambda f: iter(("old", "broken")))

    def decode(text):
        if text == "old":
            return coords.parse(coords.REFERENCE)
        raise Uncertain("unverified_response")

    monkeypatch.setattr(reader, "decode", decode)
    with pytest.raises(Uncertain):
        reader.latest(None)


def test_digital_blank_strip_and_touching_glyphs():
    assert coords.groups([False, True, True, False, True]) == [(1, 3), (4, 5)]
    assert np.isfinite(coords.glyph(np.zeros((19, 4), dtype="u1"))).all()
    assert coords.identify(np.zeros((19, 1920), dtype="u1"), {}) == ([], 0)


def test_thin_comma_has_a_visible_descender_before_resize():
    p = np.zeros((19, 3), np.uint8)
    p[12:15, :] = 233
    assert coords.punctuation(p) == "."
    p[15, 1] = 233
    assert coords.punctuation(p) is None
    p[16, 1] = 220
    assert coords.punctuation(p) == ","
    p[5, 0] = 215
    assert coords.punctuation(p) is None


@pytest.mark.parametrize(
    "damage",
    [
        "none",
        "two",
        "low",
        "ambiguous",
        "punctuation",
        "new_text",
        "disagree",
        "short",
        "bar",
        "footer",
        "bright_margin",
        "weak_again",
    ],
)
def test_high_threshold_confirms_unchanged_digit_only(monkeypatch, damage):
    reader = object.__new__(coords.Reader)
    reader.lookup = {}
    calls = []

    def read(row, lookup, *, threshold):
        calls.append(threshold)
        values = [(c, 0.965, 0.07) for c in coords.REFERENCE]
        if threshold < 220:
            values[0] = ("2", 0.844, 0.066)
            if damage == "two":
                values[1] = ("7", 0.849, 0.07)
            if damage == "low":
                values[0] = ("2", 0.79, 0.066)
            if damage == "ambiguous":
                values[0] = ("2", 0.851, 0.011)
            if damage == "punctuation":
                values[0] = ("2", 0.931, 0.08)
                values[4] = (".", 0.85, 0.057)
            if damage == "disagree" and threshold == 206:
                values[0] = ("1", 0.85, 0.066)
            if damage == "short" and threshold == 206:
                return [], 0
        elif threshold == 225:
            if damage == "new_text":
                values[0] = ("1", 0.962, 0.07)
            if damage == "bright_margin":
                values[0] = ("2", 0.968, 0.003)
            if damage == "weak_again":
                values[0] = ("2", 0.854, 0.052)
        return values, 1243 + int(damage == "bar" and threshold == 220)

    monkeypatch.setattr(coords, "identify", read)
    monkeypatch.setattr(reader, "outdoors", lambda row, col: damage != "footer")
    if damage == "none":
        assert reader.decode(None) == coords.parse(coords.REFERENCE)
        assert calls == [206, 209, 214, 220, 225]
    else:
        with pytest.raises(Uncertain, match="unverified_response"):
            reader.decode(None)


@pytest.mark.parametrize(
    "marks", [[], [(1, 41, 226)], [(3, 27, 206), (3, 28, 205), (6, 17, 210), (7, 16, 210)]]
)
def test_tail_separated_specks(marks):
    tail = np.zeros((19, 48), np.uint8)
    for y, x, intensity in marks:
        tail[y, x] = intensity
    assert coords._empty_tail(tail)


@pytest.mark.parametrize(
    "marks",
    [
        [(1, 13, 205)],
        [(1, 15, 230)],
        [(3, 22, 206), (4, 21, 206), (5, 20, 206)],
        [(y, 21, 205) for y in range(0, 10, 2)],
        [(y, 24, 226) for y in range(1, 17)],
    ],
)
def test_tail_rejects_nearby_ink_or_another_stroke(marks):
    tail = np.zeros((19, 48), np.uint8)
    for y, x, intensity in marks:
        tail[y, x] = intensity
    assert not coords._empty_tail(tail)


def test_tail_demands_native_full_strip():
    assert not coords._empty_tail(np.zeros((19, 47), np.uint8))
    assert not coords._empty_tail(np.zeros((19, 48), np.float32))


def test_footer_still_requires_a_complete_world_and_interior_zero():
    row = np.zeros((19, 220), dtype=np.uint8)
    bar = 12
    zero = np.full((19, 12), 242, dtype=np.uint8)
    zero[2:-2, 2:-2] = 0
    for at in (52, 118):
        row[:, bar + at : bar + at + 12] = zero
    row[9, bar + 167 : bar + 169] = 206
    reader = object.__new__(coords.Reader)
    reader.footer = np.float32(row[:, bar : bar + 131] > 207)
    reader.lookup = {
        "0": [(coords.glyph(zero), 12)],
        "8": [(coords.glyph(np.full_like(zero, 242)), 12)],
    }
    assert reader.outdoors(row, bar)
    assert not reader.outdoors(row[:, : bar + 182], bar)
    for at in (52, 118):
        bad = row.copy()
        bad[:, bar + at : bar + at + 12] = 242
        assert not reader.outdoors(bad, bar)
    bad = row.copy()
    bad[:, bar + 138 : bar + 150] = zero
    assert not reader.outdoors(bad, bar)

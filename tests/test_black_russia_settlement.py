"""Only synthetic geometric stencils and invented examples. No captured material."""

from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pytest

from scripts.pilot.black_russia_settlement import (
    Evidence,
    Settlement,
    SettlementReader,
    confirm_pair,
    verify_settlement,
)

LABELS = Settlement(136, 3264, 200, 3464)


def blank():
    return np.zeros((1080, 1920, 3), np.uint8)


def texture(f, box, seed):
    x, y, u, v = box
    blocks = np.random.default_rng(seed).integers(
        0, 8, ((v - y) // 3, (u - x) // 3), dtype=np.uint8
    )
    mask = cv2.resize(blocks, (u - x, v - y), interpolation=cv2.INTER_NEAREST) == 1
    f[y:v, x:u][mask] = 241


def offer():
    f = blank()
    texture(f, (630, 748, 1003, 807), 1)
    texture(f, (635, 823, 1317, 893), 2)
    f[981:1044, 1081:1390] = (20, 45, 230)
    f[982:1044, 1446:1772] = (44, 200, 40)
    texture(f, (1081, 981, 1390, 1044), 3)
    texture(f, (1446, 982, 1772, 1044), 4)
    texture(f, (77, 419, 152, 480), 5)
    return f


def symbols(f, text, x=None, *, yellow=False):
    # Each symbol is a vertical line connected to three horizontal strokes.
    shapes = dict(zip("0123467P", (3, 5, 6, 9, 10, 12, 17, 18), strict=True))
    y, h, w, color = (239, 14, 11, (12, 225, 230)) if yellow else (148, 18, 15, (230, 230, 230))
    if x is None:
        x = round(1810.5 - (len(text) * (w + 2) - 2) / 2)
    for ch in text:
        glyph = f[y : y + h, x : x + w]
        glyph[:, :2] = color
        glyph[:2, :] = color
        for bit in range(5):
            if shapes[ch] & (1 << bit):
                glyph[3 + 2 * bit : 4 + 2 * bit, :] = color
        x += w + 2
    return x - 2


def balance(value=200):
    f = blank()
    symbols(f, f"{value}P")
    texture(f, (1478, 266, 1645, 297), 6)
    return f


def statement(kg=136, rubles=3264, value=3464):
    f = blank()
    symbols(f, f"{value}P")
    texture(f, (355, 234, 851, 262), 7)
    middle = symbols(f, str(kg), 856, yellow=True) + 4
    texture(f, (middle, 234, middle + 250, 262), 8)
    end = symbols(f, str(rubles), middle + 254, yellow=True) + 4
    texture(f, (end, 234, end + 94, 262), 9)
    return f


@pytest.fixture(scope="module")
def reader():
    return SettlementReader(offer(), balance(), statement(), LABELS)


def pair(reader, image, t):
    return tuple(reader.read(image, t=t + dt, healthy=True) for dt in (0, 0.3))


def test_rebuild_from_folder_and_confirm(reader, monkeypatch):
    make = {"1153-offer-end": offer, "1154-leave-end": balance, "1154-leave-later": statement}
    monkeypatch.setattr(
        Path, "read_bytes", lambda p: cv2.imencode(".png", make[p.stem]())[1].tobytes()
    )
    local = SettlementReader.from_folder(Path("local"))
    for profile in (reader, local):
        start, mid, paid = (
            pair(profile, offer(), 0),
            pair(profile, balance(), 2),
            pair(profile, statement(), 5),
        )
        assert [confirm_pair(*p).phase for p in (start, mid, paid)] == [
            "offer",
            "balance",
            "statement",
        ]
        assert verify_settlement(start, mid, paid) == LABELS
    monkeypatch.setattr(Path, "read_bytes", lambda p: b"")
    with pytest.raises(ValueError):
        SettlementReader.from_folder(Path("local"))


def test_varying_digit_counts_and_unrelated_counter(reader):
    dialog = offer()
    dialog[427:467, 171:311] = 255
    start = pair(reader, dialog, 0)
    mid = pair(reader, balance(2), 1)
    paid = pair(reader, statement(13, 32, 34), 3)
    assert verify_settlement(start, mid, paid) == Settlement(13, 32, 2, 34)
    assert verify_settlement(start, mid, pair(reader, statement(13, 32, 36), 3)) is None
    assert verify_settlement(start, mid, pair(reader, balance(34), 3)) is None


@pytest.mark.parametrize(
    "cut",
    [
        np.s_[748:807, 630:1003],
        np.s_[823:893, 635:1317],
        np.s_[835:885, 1135:1309],
        np.s_[858:875, 1280:1305],
        np.s_[981:1044, 1081:1390],
        np.s_[982:1044, 1446:1772],
        np.s_[419:480, 77:152],
    ],
)
def test_incomplete_or_unlinked_panel_does_not_count(reader, cut):
    f = offer()
    f[cut] = 0
    assert reader.read(f, t=0, healthy=True) is None


def test_colour_and_conflicting_context(reader):
    f = offer()
    f[981:1044, 1081:1390] = f[981:1044, 1081:1390, ::-1]
    for img in (
        f,
        np.maximum(offer(), statement()),
        np.maximum(balance(), statement()),
        offer() // 3,
    ):
        assert reader.read(img, t=1, healthy=True) is None


@pytest.mark.parametrize(
    "cut",
    [
        np.s_[234:262, 355:851],
        np.s_[234:262, 905:1100],
        np.s_[234:262, 1210:1292],
        np.s_[239:253, 856:868],
        np.s_[239:253, 1159:1171],
        np.s_[140:181, 1650:1880],
        np.s_[148:166, 1837:1852],
    ],
)
def test_missing_tokens_digits_or_currency_decline(reader, cut):
    f = statement()
    f[cut] = 0
    assert reader.read(f, t=1, healthy=True) is None


@pytest.mark.parametrize("x", [1778, 1795])
def test_missing_leading_or_interior_digit_cannot_be_joined_into_shorter_number(reader, x):
    f = balance()
    f[148:166, x : x + 15] = 0
    assert reader.read(f, t=1, healthy=True) is None


@pytest.mark.parametrize(
    "kwargs",
    [
        {"kg": 137},
        {"kg": "013"},
        {"kg": 0},
        {"rubles": 3274},
        {"rubles": 0},
        {"value": 3474},
    ],
)
def test_unknown_symbols_and_ambiguous_numbers_decline(reader, kwargs):
    assert reader.read(statement(**kwargs), t=0, healthy=True) is None


def test_bad_references_or_transcription_fail_at_calibration():
    for frames, labels in [
        ((offer(), balance(), statement()), replace(LABELS, rubles=3000)),
        ((offer(), balance(), statement()), replace(LABELS, kg=1)),
        ((offer(), balance(), statement()), replace(LABELS, kg=166)),
        ((offer(), balance(), blank()), LABELS),
        ((None, balance(), statement()), LABELS),
    ]:
        with pytest.raises(ValueError):
            SettlementReader(*frames, labels)


def test_missing_foreground_lease_or_bad_clock_declines(reader):
    for status in (False, None, 1, "true"):
        assert reader.read(offer(), t=0, healthy=status) is None
    assert reader.read(offer(), t=0) is None
    for t in (True, None, float("nan"), float("inf"), -1):
        assert reader.read(statement(), t=t, healthy=True) is None
    for f in (None, blank()[::2], blank()[:, :, 0], np.float32(blank())):
        assert reader.read(f, t=2, healthy=True) is None


def test_no_cross_session_unstable_or_reversed_settlement(reader):
    start = pair(reader, offer(), 0)
    mid = pair(reader, balance(), 1)
    paid = pair(reader, statement(), 2)
    for wrong in (
        None,
        [],
        paid[:1],
        paid[::-1],
        (paid[0], None),
        (paid[0], replace(paid[1], balance=3446)),
        (paid[0], replace(paid[1], rubles=3200)),
        (paid[0], replace(paid[1], kg=137)),
        pair(reader, statement(), 1.3),
        pair(reader, statement(), 7),
    ):
        assert verify_settlement(start, mid, wrong) is None
    assert verify_settlement(mid, start, paid) is None
    assert verify_settlement(paid, mid, start) is None


def test_pair_interval_and_malformed_evidence():
    a = Evidence(1, "balance", 0)
    for t in (1.12, 2.5):
        assert confirm_pair(a, replace(a, t=t))
    for t in (1, 1.119, 2.51, float("nan")):
        assert confirm_pair(a, replace(a, t=t)) is None
    for q in (
        Evidence(0, "unknown"),
        Evidence(0, "balance", True),
        Evidence(0, "balance", 2, 4, 5),
        Evidence(0, "offer", 2),
        Evidence(0, "statement", 4, None, 2),
    ):
        assert confirm_pair(q, replace(q, t=0.25)) is None

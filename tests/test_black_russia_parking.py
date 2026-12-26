from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from scripts.pilot import black_russia_parking as p
from scripts.pilot.black_russia_job_choice import ParkingClock

hidden = ParkingClock(False)
offer = p.ParkingFrame(1.0, "offer", hidden, 3464, price=0)
ride = p.ParkingFrame(3.0, "ride", ParkingClock(True, 28), 3364, receipt=100)
notice = p.ParkingFrame(33.0, "tow_notice", hidden)


def pair(sample):
    return sample, replace(sample, t=sample.t + 0.3)


def audit(first=offer, second=ride):
    return p.verify_rental(pair(first), pair(second), accepted_at=1.8, now=3.35, healthy=True)


def parking(a, b):
    return p.confirm_parking(a, b, now=b.t, healthy=True)


def test_receipt_must_be_verified_separately_from_the_quote():
    result = audit()
    assert result == p.RentalAudit(0, 3464, 3364, 100)
    assert result.balance_drop == result.verified_charge == 100
    assert result.result == "price_mismatch"
    assert audit(replace(offer, price=100)).result == "matched"
    same = audit(second=replace(ride, receipt=None, balance=3464, clock=hidden))
    assert same.verified_charge is None and same.result == "unchanged"


@pytest.mark.parametrize("balance,receipt", [(3364, None), (3363, 100), (3464, 100), (3564, 100)])
def test_net_balance_alone_or_contradictory_receipt_cannot_prove_charge(balance, receipt):
    result = audit(second=replace(ride, balance=balance, receipt=receipt))
    assert result.balance_drop == 3464 - balance
    assert result.verified_charge is None and result.result == "unreconciled"


def test_wallet_animation_or_toast_fade_is_not_a_stable_pair():
    a, b = pair(offer)
    c, d = pair(ride)
    for before, after in (
        ((a, replace(b, balance=3364)), (c, d)),
        ((a, replace(b, price=100)), (c, d)),
        ((a, b), (replace(c, balance=3384), d)),
        ((a, b), (c, replace(d, receipt=None))),
        ((a, b), (c, replace(d, balance=None))),
        ((a, b), (c, d, d)),
        ((a, b), (c, c)),
        ((a, None), (c, d)),
        ((a, b), pair(notice)),
    ):
        assert p.verify_rental(before, after, accepted_at=1.8, now=3.35, healthy=True) is None


def test_receipt_does_not_depend_on_the_timer_or_an_exit_claim():
    a, b = pair(ride)
    b = replace(b, clock=hidden)
    assert parking(a, b) == p.ParkingStatus("unknown")
    result = p.verify_rental(pair(offer), (a, b), accepted_at=1.8, now=3.35, healthy=True)
    assert result.verified_charge == 100


def test_require_same_linked_session_and_time_around_acceptance():
    for accepted, now, healthy in (
        (1.3, 3.35, True),
        (2.01, 3.35, True),
        (1.8, 3.1, True),
        (1.8, 3.8, True),
        (1.8, 3.35, False),
        (1.8, 3.35, 1),
        (float("nan"), 3.35, True),
        (1.8, None, True),
    ):
        assert (
            p.verify_rental(pair(offer), pair(ride), accepted_at=accepted, now=now, healthy=healthy)
            is None
        )
    assert (
        p.verify_rental(
            pair(offer), pair(replace(ride, t=19)), accepted_at=1.8, now=19.31, healthy=True
        )
        is None
    )


def test_confirm_tow_independently_of_dimmed_or_unreadable_wallet():
    a, b = pair(notice)
    assert parking(a, replace(b, balance=3364)) == p.ParkingStatus("towed")
    for x, y in (
        (a, a),
        (b, a),
        (None, b),
        (replace(a, screen="ride"), b),
        (replace(a, clock=ParkingClock(True, 0)), b),
        (a, replace(b, receipt=100)),
        (a, replace(b, t=34.1)),
    ):
        assert parking(x, y) == p.ParkingStatus("unknown")
    for now, healthy in [(33.2, True), (33.8, True), (33.35, None), (33.35, 1)]:
        assert p.confirm_parking(a, b, now=now, healthy=healthy) == p.ParkingStatus("unknown")


def test_hidden_or_frozen_warning_does_not_mean_departure():
    for clock in (hidden, ParkingClock(True)):
        assert parking(*pair(replace(ride, clock=clock))) == p.ParkingStatus("unknown")
    a, b = pair(ride)
    assert parking(a, b) == p.ParkingStatus("countdown", 28)
    assert parking(a, replace(b, clock=ParkingClock(True, 27))) == p.ParkingStatus("countdown", 27)
    for seconds in (29, 26, -1, 31, False, None):
        assert parking(a, replace(b, clock=ParkingClock(True, seconds))) == p.ParkingStatus(
            "unknown"
        )
    assert parking(*pair(replace(ride, clock=ParkingClock(True, 0)))) == p.ParkingStatus(
        "expired", 0
    )
    assert parking(
        replace(a, clock=ParkingClock(True, 1)), replace(b, clock=ParkingClock(True, 0))
    ) == p.ParkingStatus("unknown")


@pytest.mark.parametrize(
    "bad",
    [
        replace(offer, price=False),
        replace(offer, price=None),
        replace(offer, price=200),
        replace(offer, receipt=100),
        replace(offer, clock=ParkingClock(False, 0)),
        replace(offer, balance=True),
        replace(offer, t=float("inf")),
    ],
)
def test_bad_offer_values_are_rejected(bad):
    assert audit(first=bad) is None


def stamp(frame, boxes, seed):
    rng = np.random.default_rng(seed)
    for x, y, u, v in boxes:
        frame[y:v, x:u] = rng.choice([38, 250], size=(v - y, u - x, 1))


def wallet(frame, value, peak):
    # Synthetic connected strokes. The test only needs distinct shapes
    # with the HUD's geometry, plus a separate suffix.
    lines = {
        "a": (0, 0, 15, 2),
        "b": (0, 0, 4, 10),
        "c": (11, 0, 15, 10),
        "d": (0, 8, 15, 10),
        "e": (0, 8, 4, 18),
        "f": (11, 8, 15, 18),
        "g": (0, 16, 15, 18),
    }
    characters = {"2": "acdeg", "3": "acdfg", "4": "bcdf", "6": "abdefg", "P": "abcde"}
    for x, char in zip((1762, 1786, 1804, 1821, 1840), str(value) + "P", strict=True):
        for line in characters[char]:
            a, b, u, v = lines[line]
            frame[148 + b : 148 + v, x + a : x + u] = peak


@pytest.fixture(scope="module")
def images():
    zero = np.zeros((1080, 1920, 3), np.uint8)
    stamp(zero, (*p._OFFER, *p._AMOUNT), 2)
    paid = zero.copy()
    stamp(paid, ((951, 497, 1114, 537),), 3)
    after = np.zeros_like(zero)
    stamp(after, (*p._RIDE, *p._SPENT), 4)
    tow = np.zeros_like(zero)
    stamp(tow, p._TOW, 5)
    wallet(zero, 3464, 153)
    wallet(paid, 3364, 153)
    wallet(after, 3264, 255)
    return dict(
        zero=zero,
        hundred=paid,
        paid_ride=after,
        towed=tow,
        balances=((3464, zero), (3364, paid), (3264, after)),
        clock=SimpleNamespace(parking_clock=lambda frame: hidden),
    )


@pytest.fixture(scope="module")
def reader(images):
    return p.ParkingReader(**images)


def observe(reader, frame):
    return reader.read(frame, t=1.0, healthy=True)


def test_reader_separates_dimmed_quote_bright_expense_and_two_line_toast(images, reader):
    assert observe(reader, images["zero"]) == offer
    assert observe(reader, images["hundred"]) == replace(offer, balance=3364, price=100)
    assert observe(reader, images["paid_ride"]) == replace(ride, t=1.0, clock=hidden, balance=3264)
    assert observe(reader, images["towed"]) == replace(notice, t=1.0)


def test_incomplete_amount_or_modal_has_no_default_price(images, reader):
    for x, y, u, v in (*p._OFFER, p._AMOUNT[0]):
        frame = images["zero"].copy()
        frame[y:v, x:u] = 0
        assert observe(reader, frame) is None
    ambiguous = images["zero"].copy()
    for x, y, u, v in p._RIDE:
        ambiguous[y:v, x:u] = images["paid_ride"][y:v, x:u]
    assert observe(reader, ambiguous) is None
    damaged = images["hundred"].copy()
    damaged[505:528, 992:1001] = 0
    assert observe(reader, damaged) is None


def test_unknown_wallet_value_and_lost_currency_suffix(images, reader):
    f = images["paid_ride"].copy()
    f[140:181, 1740:1874] = 0
    wallet(f, 3664, 255)
    assert observe(reader, f).balance is None
    f = images["paid_ride"].copy()
    f[:, 1838:] = 0
    assert observe(reader, f).balance is None
    f = images["paid_ride"].copy()
    f[140:181, 1760:1780] = 0
    assert observe(reader, f).balance is None


def test_partial_expense_and_lost_negation_are_not_notifications(images, reader):
    for x, y, u, v in p._SPENT:
        frame = images["paid_ride"].copy()
        frame[y:v, x:u] = 0
        assert observe(reader, frame).receipt is None
    for x, y, u, v in p._TOW:
        frame = images["towed"].copy()
        frame[y:v, x:u] = 0
        assert observe(reader, frame) is None


def test_ambiguous_calibration_rejected(images):
    for extra in (
        {"balances": ()},
        {"balances": (*images["balances"], (3364, images["zero"]))},
        {"hundred": images["zero"]},
        {"clock": None},
        {"towed": np.zeros_like(images["zero"])},
    ):
        with pytest.raises(ValueError):
            p.ParkingReader(**{**images, **extra})


def test_invalid_or_unhealthy_frame_is_not_evidence(images, reader):
    assert observe(reader, None) is None
    assert observe(reader, images["zero"][::2]) is None
    assert reader.read(images["zero"], t=-1, healthy=True) is None
    assert reader.read(images["zero"], t=1, healthy=False) is None

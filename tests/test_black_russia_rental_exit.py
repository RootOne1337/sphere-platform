from dataclasses import replace

import pytest

from scripts.pilot.black_russia_job_choice import ParkingClock
from scripts.pilot.black_russia_parking import ParkingFrame
from scripts.pilot.black_russia_rental_exit import RentalSample, rental_exit

START = 100.0
ID = "local-attempt"


def ride(elapsed, seconds=None, *, partial=False, receipt=None):
    clock = ParkingClock(partial or seconds is not None, seconds)
    return RentalSample(ID, START, ParkingFrame(START + elapsed, "ride", clock, receipt=receipt))


def notice(elapsed):
    return RentalSample(ID, START, ParkingFrame(START + elapsed, "tow_notice", ParkingClock(False)))


def assess(samples, **options):
    args = dict(
        rental_id=ID,
        accepted_at=START,
        now=samples[-1].frame.t + 0.1,
        healthy=True,
        continuous=True,
    )
    return rental_exit(samples, **{**args, **options})


def late():
    return [ride(35.1), ride(35.4), ride(35.7)]


def test_animation_at_acceptance_and_temporary_hiding_are_inconclusive():
    series = [ride(0.7), ride(1.0), ride(1.3)]
    result = assess(series)
    assert result.state == "unknown" and result.hidden_since is None
    series += [ride(1.6, 29), ride(1.9, 29)]
    result = assess(series)
    assert result.state == "countdown" and result.seconds == 29
    series += [ride(2.2), ride(2.5), ride(2.8)]
    result = assess(series)
    assert result.state == "unknown" and result.hidden_since == START + 2.2
    series += [ride(3.1, 28), ride(3.4, 27)]
    result = assess(series)
    assert result.state == "countdown" and result.hidden_since is None


def test_transition_is_distinct_from_post_deadline_ride():
    series = [ride(19.2, 11), ride(19.5, 11), ride(19.8, partial=True)]
    assert assess(series).state == "unknown"
    series += [ride(20 + i * 0.5) for i in range(31)]
    result = assess(series)
    assert result.state == "unknown" and result.hidden_since == START + 20
    series += [ride(35.2), ride(35.4)]
    assert assess(series).state == "unknown"
    series.append(ride(35.6))
    result = assess(series)
    assert result.state == "retained" and result.hidden_since == START + 20


def test_late_series_requires_three_independent_captures_after_the_deadline():
    assert assess(late()[:2]).state == "unknown"
    assert assess([ride(34.9), ride(35.3), ride(35.6)]).state == "unknown"
    assert assess([ride(35.1), ride(35.2), ride(35.4)]).state == "unknown"
    result = assess(late())
    assert result.state == "retained" and result.hidden_since is result.seconds is None


def test_two_actual_zeros_do_not_prove_towing_and_never_promote_to_retained():
    series = [ride(29.8, 1), ride(30.1, 0)]
    assert assess(series).state == "unknown"
    assert assess(series + [ride(30.5 + i * 0.6) for i in range(11)]).state == "unknown"
    series += [ride(30.4, 0)]
    result = assess(series)
    assert result.state == "expired" and result.seconds == 0
    assert assess(series + [ride(31.0 + i * 0.6) for i in range(10)]).state == "unknown"
    assert assess(series + [notice(31)]).state == "unknown"
    assert assess(series + [notice(31), notice(31.3)]).state == "ended"


def test_notice_pair_cannot_certify_a_different_screen_or_incompatible_time():
    assert assess([notice(31.5), notice(31.8)]).state == "ended"
    for series in (
        [notice(2), notice(2.4)],
        [notice(60), notice(60.4)],
        [notice(31), notice(31.1)],
        [notice(31), notice(31.3), ride(31.6)],
        [ride(31), notice(31.3)],
        [notice(31), notice(32.3)],
        [ride(28, 4), notice(28.3), notice(28.6)],
    ):
        assert assess(series).state == "unknown"


@pytest.mark.parametrize(
    "change",
    [
        {"rental_id": ""},
        {"rental_id": "other"},
        {"accepted_at": START + 0.01},
        {"accepted_at": float("nan")},
        {"now": START + 35.6},
        {"now": START + 36.2},
        {"healthy": False},
        {"healthy": 1},
        {"continuous": False},
        {"continuous": 1},
    ],
)
def test_foreground_identity_and_freshness_are_mandatory(change):
    assert assess(late(), **change).state == "unknown"


def test_disjoint_captures_and_new_payments_do_not_inherit_the_old_timer():
    a, b, c = late()
    offer = ParkingFrame(START + 35.4, "offer", ParkingClock(False), price=0)
    for broken in (
        None,
        a,
        c,
        replace(b, frame=None),
        replace(b, frame=offer),
        replace(b, rental_id="next"),
        replace(b, accepted_at=START + 10),
        replace(b, frame=replace(b.frame, t=float("inf"))),
        replace(b, frame=replace(b.frame, clock=ParkingClock(False, 0))),
        ride(35.4, receipt=100),
        ride(35.4, partial=True),
    ):
        assert assess([a, broken, c, ride(36.0), ride(36.3)]).state == "unknown"
    assert assess([ride(4, 26), ride(4.3, 26), *late()]).state == "unknown"


@pytest.mark.parametrize(
    "series",
    [
        [ride(1, 10), ride(1.5, 9)],
        [ride(2, 28), ride(2.3, 29)],
        [ride(2, 30), ride(2.3, 28)],
        [ride(2, 29), ride(2.3, partial=True), ride(2.6, 26)],
        [ride(10 + 0.5 * i, 20) for i in range(6)],
        [ride(29, 1), ride(29.3, 0), ride(29.6, 1)],
        [ride(0), ride(0.3)],
        [ride(35, 29), ride(35.4, 28)],
    ],
)
def test_timer_reset_clock_drift_and_bad_epochs_veto_confirmation(series):
    assert assess(series).state == "unknown"


def test_high_frequency_frames_still_need_a_confirmable_pair():
    seq = [ride(10 + 0.06 * i, 20) for i in range(5)]
    assert assess(seq[:3]).state == "unknown"
    assert assess(seq).state == "countdown"
    assert assess(seq + [ride(10.3, partial=True)]).state == "unknown"


def test_hidden_banner_with_a_stopped_scooter_can_still_be_an_active_rental_timer():
    # The rider's speed is intentionally absent from ParkingFrame.
    series = [ride(0.7), ride(1.0), ride(1.3)]
    series += [ride(1.6, 29), ride(1.95, 29), ride(2.3, partial=True)]
    assert assess(series).state == "unknown"
    series += [ride(2.6, 28), ride(2.9, 28)]
    assert assess(series).state == "countdown" and assess(series).seconds == 28


def test_missing_frame_does_not_confirm_a_later_occlusion_or_change_the_link():
    series = [ride(19.2, 11), ride(19.6, 11)]
    series += [replace(ride(19.9), frame=None), ride(20.3), ride(20.6), ride(20.9)]
    result = assess(series)
    assert result.state == "unknown" and result.hidden_since is None

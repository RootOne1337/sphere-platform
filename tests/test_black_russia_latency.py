"""Synthetic observations only. No transport, wall clock or device."""

import copy

import pytest

from scripts.pilot.black_russia_latency import analyze_clocks


def episode(n=10, *, host=413_000_000, device=2_000_000):
    data = []
    for i in range(n):
        start = host + 125 * i
        data.append(
            dict(
                seq=i,
                b=start + (39.9 if i == 0 else -40),
                ts=device + 125 * i,
                pkt=start + 40,
                img=start + 48,
                inf=start + 56,
                pred=start + 81,
                dec=start + 81.40,
                end=start + 81.48,
            )
        )
    return data


def delay(row, first, ms):
    fields = ("pkt", "img", "inf", "pred", "dec", "end")
    for key in fields[fields.index(first) :]:
        row[key] += ms


def test_normalized_origins_and_phase_decomposition():
    data = episode()
    before = copy.deepcopy(data)
    legs = analyze_clocks(data)
    assert data == before
    assert analyze_clocks(episode(host=900_000, device=85_000_000)) == legs
    (leg,) = legs
    assert leg.alignment == "conditional" and leg.reference_count == 8
    first, second = leg.frames[:2]
    assert first.packet_call_ms == 0.1
    assert first.loop_gap_ms is first.device_step_ms is first.decision_step_ms is None
    assert second.device_step_ms == second.decision_step_ms == 125
    assert second.packet_call_ms == 80
    assert second.image_tail_ms == second.before_model_ms == 8
    assert second.model_ms == 25
    assert second.after_model_ms == 0.4 and second.respond_ms == 0.08
    assert second.image_to_decision_ms == 33.4
    assert second.packet_excess_ms == 0
    assert second.loop_gap_ms == 3.52 and second.host_cycle_ms == 121.48
    assert second.decision_age_ms[0] <= 81.4 <= second.decision_age_ms[1]


def test_delayed_packet_includes_capture_and_wait_without_charging_the_model():
    data = episode()
    delay(data[-1], "pkt", 460)
    data.append(dict(seq=len(data), b=data[-1]["end"]))
    (leg,) = analyze_clocks(data)
    last = leg.last_completed
    assert last.seq == 9
    assert last.packet_call_ms == 540 and last.packet_excess_ms == 460
    assert last.packet_age_ms == (458.99, 544.61)
    assert last.image_tail_ms == 8 and last.model_ms == 25
    assert last.decision_age_ms == (500.39, 586.01)
    assert last.decision_step_ms == 585
    tail = leg.frames[-1]
    assert tail.last_stamp == "b" and tail.loop_gap_ms == 0
    assert tail.packet_call_ms is tail.packet_age_ms is tail.device_step_ms is None
    assert tail.decision_age_ms is tail.host_cycle_ms is tail.model_ms is None


def test_late_road_read_is_not_a_late_packet_or_a_confirmed_timeout():
    data = episode()
    delay(data[-1], "img", 285)
    q = analyze_clocks(data)[0].last_completed
    assert q.packet_call_ms == 80 and q.packet_excess_ms == 0
    assert q.image_tail_ms == 293 and q.image_to_decision_ms == 33.4
    assert q.decision_age_ms[0] < 375 < q.decision_age_ms[1]
    assert q.host_cycle_ms > 375
    assert not hasattr(q, "timeout")


def test_unknown_missing_model_never_becomes_zero_duration():
    data = episode()
    del data[-1]["inf"], data[-1]["pred"]
    q = analyze_clocks(data)[0].last_completed
    assert q.last_stamp == "end" and q.image_to_decision_ms == 33.4
    assert q.before_model_ms is q.model_ms is q.after_model_ms is None
    data[-1]["inf"] = data[-1]["img"] + 7
    q = analyze_clocks(data)[0].last_completed
    assert q.before_model_ms == 7
    assert q.model_ms is q.after_model_ms is None


@pytest.mark.parametrize("stage", ["b", "pkt", "img", "inf", "pred", "dec", "end"])
def test_complete_prefix_survives_any_terminal_partial_read(stage):
    data = episode()
    names = ("seq", "b", "ts", "pkt", "img", "inf", "pred", "dec", "end")
    data[-1] = {k: data[-1][k] for k in names[: names.index(stage) + 1]}
    (leg,) = analyze_clocks(data)
    q = leg.frames[-1]
    assert q.last_stamp == stage
    assert leg.last_completed.seq == (9 if stage == "end" else 8)
    if stage != "end":
        assert q.respond_ms is q.host_cycle_ms is None
    if stage in ("b", "pkt", "img"):
        assert q.before_model_ms is None and q.decision_age_ms is None


def test_seq_zero_starts_a_new_leg_even_after_an_incomplete_read():
    first = episode()
    first.append(dict(seq=len(first), b=first[-1]["end"]))
    second = episode(3, host=100, device=10)
    combined = analyze_clocks(first + second)
    assert combined == analyze_clocks(first) + analyze_clocks(second)
    assert combined[1].frames[0].device_step_ms is None
    assert combined[1].last_completed.packet_excess_ms is None
    assert combined[1].alignment == "conditional"
    assert combined[1].reference_count == 1


def test_no_alignment_from_a_single_observation():
    assert analyze_clocks([]) == ()
    (leg,) = analyze_clocks([dict(seq=0, b=1)])
    assert leg.last_completed is None
    assert leg.alignment == "insufficient"
    (leg,) = analyze_clocks(episode(1))
    assert leg.last_completed.image_age_ms is None
    assert leg.last_completed.image_tail_ms == 8


def test_an_interior_outlier_does_not_shift_the_median():
    data = episode()
    delay(data[3], "pkt", 2)
    delay(data[4], "pkt", -3)
    # First and last packets cannot contaminate the reference.
    delay(data[0], "pkt", 1)
    delay(data[-1], "pkt", 290)
    (leg,) = analyze_clocks(data)
    assert [leg.frames[i].packet_excess_ms for i in (0, 3, 4, 9)] == [1, 2, -3, 290]


def test_incompatible_clock_rates_disable_the_cross_clock_estimates_only():
    data = episode()
    for i, row in enumerate(data):
        row["ts"] -= i * 30
    (leg,) = analyze_clocks(data)
    assert leg.alignment == "inconsistent"
    for q in leg.frames:
        assert q.packet_age_ms is q.image_age_ms is q.decision_age_ms is None
        assert q.packet_excess_ms is None
        assert q.model_ms == 25


@pytest.mark.parametrize("key", ["seq", "b", "ts", "pkt", "img", "inf", "pred", "dec", "end"])
@pytest.mark.parametrize("invalid", [True, -1, None, "17", float("nan"), float("inf")])
def test_bad_marks(key, invalid):
    data = episode()
    data[2][key] = invalid
    with pytest.raises(ValueError):
        analyze_clocks(data)


@pytest.mark.parametrize("which", ["b", "ts", "pkt", "img", "inf", "dec"])
def test_holes_are_not_collapsed(which):
    data = episode()
    del data[-1][which]
    with pytest.raises(ValueError, match="clock_fields"):
        analyze_clocks(data)


def test_wrong_sequence_and_backwards_time():
    for key, val, reason in [
        ("seq", 7, "clock_sequence"),
        ("ts", 17.25, "device_stamp"),
        ("ts", 45, "device_order"),
        ("b", 0, "host_order"),
        ("end", 0, "host_order"),
        ("unexpected", 0, "clock_fields"),
    ]:
        data = episode()
        data[4][key] = val
        with pytest.raises(ValueError, match=reason):
            analyze_clocks(data)
    data = episode()
    data[3].pop("end")
    with pytest.raises(ValueError, match="incomplete_exchange"):
        analyze_clocks(data)

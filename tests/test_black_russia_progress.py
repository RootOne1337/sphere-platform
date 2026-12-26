import pytest

from scripts.pilot.black_russia_progress import Progress


def see(p, ms, event="sample", xy=(0, 0), **kwargs):
    evidence = {"now_ms": ms, "verified": True, "lease": True}
    evidence.update(kwargs)
    return p.observe(ms, xy, event=event, **evidence)


def between(p, start, end, xy=(0, 0)):
    for t in range(start + 20_000, end, 20_000):
        assert see(p, t, xy=xy).kind == "idle"


def test_standing_before_controls_and_probes_cannot_build_a_failure_history():
    p = Progress((500, 0))
    for ms in range(0, 600_000, 20_000):
        assert see(p, ms, "blocked").failures == 0
    see(p, 600_000, "start")
    answer = see(p, 601_000, "displaced")
    assert (answer.kind, answer.reason, answer.failures, answer.elapsed_ms) == (
        "replan",
        "displaced",
        1,
        1000,
    )
    assert see(p, 602_000, "displaced").kind == "idle"


def test_idle_jitter_and_repeated_starts_are_one_trial_until_confirmed_end():
    p = Progress((500, 0))
    see(p, 0, "start")
    for i in range(1, 15):
        assert see(p, i * 1000, "start", (0.6 * (-1) ** i, 0.3)).kind == "idle"
    warning = see(p, 15_000)
    assert (warning.kind, warning.reason, warning.failures) == ("replan", "no_displacement", 1)
    for t in range(16_000, 81_000, 1000):
        assert see(p, t, "start").failures == 1
    assert see(p, 82_000, "end").kind == "idle"
    see(p, 83_000, "start")
    assert see(p, 83_400, "stall").failures == 2


def test_small_real_steps_accumulate_and_retracing_a_route_is_not_new_progress():
    destination = [500, 0]
    p = Progress(destination)
    destination[0] = 0
    see(p, 0, "start")
    assert see(p, 1000, "blocked").failures == 1
    see(p, 2000, "start")
    results = [see(p, 2000 + i * 1000, xy=(i / 2, 0)) for i in range(1, 25)]
    assert {q.kind for q in results} == {"idle", "moving", "progress"}
    assert results[-1].kind == "progress" and results[-1].failures == 0
    assert see(p, 27_000, "blocked", (12, 0)).failures == 0
    see(p, 28_000, "start")
    q = see(p, 29_000, xy=(12, 0))
    assert q.kind == "moving" and q.elapsed_ms == 3000
    assert see(p, 30_000, "end", (12, 0)).failures == 0


def test_motion_in_a_small_loop_cannot_hide_a_lack_of_progress():
    p = Progress((500, 0))
    see(p, 0, "start")
    for i in range(1, 13):
        q = see(p, i * 5000, xy=(0, 20 * (-1) ** i))
        if i < 12:
            assert q.kind == "moving"
    assert (q.kind, q.reason, q.failures) == ("replan", "local_loop", 1)
    assert see(p, 61_000, "blocked").failures == 1


@pytest.mark.parametrize(("window", "limit"), [(420_000, 50), (480_000, 75), (600_000, 100)])
def test_only_a_new_failure_after_the_window_can_advise_a_fresh_spawn_once(window, limit):
    p = Progress((500, 0), stuck_ms=window, diameter_m=limit)
    see(p, 0, "start")
    assert see(p, 2000, "stall", (0, -limit / 2)).kind == "replan"
    between(p, 2000, window - 5000)
    see(p, window - 5000, "start", (0, limit / 2))
    assert see(p, window - 4000, "blocked").failures == 2
    see(p, window - 3000, "start")
    assert see(p, window - 1000, "displaced").kind == "replan"
    see(p, window - 500, "start")
    q = see(p, window, "blocked")
    assert (q.kind, q.elapsed_ms, q.extent_m) == ("consider_fresh_spawn", window, limit)
    for i, event in enumerate(("blocked", "start", "stall", "end"), 1):
        assert see(p, window + i * 1000, event).kind == "hold"


def test_timeout_without_multiple_real_tries_or_with_only_a_probe_is_insufficient():
    p = Progress((500, 0))
    see(p, 0, "start")
    see(p, 1000, "blocked")
    between(p, 1000, 500_000)
    see(p, 500_000, "start")
    assert see(p, 501_000, "stall").kind == "replan"
    see(p, 502_000, "start")
    assert see(p, 502_100, "blocked").failures == 2
    see(p, 503_000, "start")
    assert see(p, 504_000, "displaced").kind == "consider_fresh_spawn"


def test_diameter_uses_both_extremes_even_after_return_to_the_first_fix():
    p = Progress((500, 0))
    see(p, 0, "start")
    see(p, 1000, "blocked", (0, -40))
    see(p, 2000, "start")
    q = see(p, 3000, xy=(0, 40))
    assert (q.failures, q.elapsed_ms, q.extent_m) == (0, 0, 0)
    assert see(p, 4000, "displaced").failures == 0


@pytest.mark.parametrize(
    "change",
    [
        {"verified": None},
        {"verified": 1},
        {"lease": False},
        {"lease": None},
        {"lease": 1},
        {"event": "unknown"},
        {"xy": None},
        {"xy": (0, float("nan"))},
        {"xy": (True, 1)},
        {"ms": 1000},
        {"ms": -1},
        {"ms": True},
        {"ms": 31_001},
        {"now_ms": 1999},
        {"now_ms": 4001},
        {"now_ms": float("inf")},
    ],
)
def test_invalid_or_discontinuous_evidence_latches_hold(change):
    p = Progress((500, 0))
    see(p, 1000, "start")
    assert see(p, **dict({"ms": 2000, "event": "blocked"}, **change)).kind == "hold"
    assert see(p, 3000, "blocked").kind == "hold"
    assert see(p, 4000, "start").failures == 0


def test_processing_time_may_not_go_back_while_measurement_time_advances():
    p = Progress((500, 0))
    see(p, 1000, "start", now_ms=2800)
    assert see(p, 1100, now_ms=2300).reason == "clock"


def test_near_destination_needs_verification_instead_of_a_restart():
    p = Progress((40, 0))
    see(p, 0, "start")
    assert see(p, 3000, "blocked", (36, 0)).reason == "verify_arrival"
    assert see(p, 3500, "start").kind == "hold"


@pytest.mark.parametrize(
    "change",
    [{"diameter_m": 120}, {"diameter_m": 49}, {"stuck_ms": 419_999}, {"stuck_ms": 600_001}],
)
def test_limits_cannot_be_weakened(change):
    with pytest.raises(ValueError):
        Progress((500, 0), **change)

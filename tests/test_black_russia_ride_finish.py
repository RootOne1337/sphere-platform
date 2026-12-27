import pytest

from scripts.pilot import black_russia_ride_finish as finish
from scripts.pilot.black_russia_radar import Uncertain


class Game:
    def __init__(self, frames):
        self.frames = iter(frames)
        self.seen = 0

    def snapshot(self):
        self.seen += 1
        return next(self.frames)


@pytest.fixture
def readings(monkeypatch):
    monkeypatch.setattr(finish, "active", lambda frame: frame[1])
    monkeypatch.setattr(finish, "pedals", lambda frame: frame[2])
    monkeypatch.setattr(finish, "read_frame", lambda frame: frame[0])
    clock = iter(i * 0.30 for i in range(60))
    real = finish.measure_stop
    monkeypatch.setattr(
        finish,
        "measure_stop",
        lambda g, r: real(g, r, clock=lambda: next(clock), pause=lambda _: None),
    )
    return dict(
        test=dict(trial_state="released", gas_state="off"),
        trace=[
            dict(ms=400, v=0, x=0, y=0, source="fit"),
            dict(ms=500, v=0, x=0, y=0, power=1, source="fit"),
            dict(ms=3000, v=26, x=15, y=0, power=0, source="fit"),
        ],
    )


ZERO = (0, False, True)


@pytest.mark.parametrize(
    "origin,key", [("rental", "exit_stats"), ("continuation", "continuation_stats"), ("road", None)]
)
def test_stop_precedes_metrics_and_disk(readings, origin, key):
    game = Game([(14, False, True), ZERO, ZERO, ZERO])
    seen = []
    assert finish.finish_ride(
        game,
        readings,
        origin=origin,
        before_ms=150,
        save=lambda r: seen.append((game.seen, r.copy())),
    )
    assert len(seen) == 1 and seen[0][0] == 4
    report = seen[0][1]
    assert set(report).intersection({"exit_stats", "continuation_stats"}) == (
        {key} if key else set()
    )
    assert len(report["stationary_check"]) == 4 and report["rest_barrier_ms"] > 0
    if key:
        assert report[key]["away_15_ms"] == 2750


@pytest.mark.parametrize("issue", ["disk", "clock", "label", "stats"])
def test_error_cannot_skip_release(readings, issue):
    game = Game([ZERO] * 3)
    if issue == "clock":
        readings["trace"][1]["ms"] = 399
    if issue == "stats":
        readings["exit_stats"] = {}

    def write(report):
        assert len(report["stationary_check"]) == 3
        if issue == "disk":
            raise OSError("no space")

    with pytest.raises(OSError if issue == "disk" else ValueError):
        finish.finish_ride(
            game,
            readings,
            origin="bad" if issue == "label" else "continuation",
            before_ms=2,
            save=write,
        )
    assert game.seen == 3


@pytest.mark.parametrize("bad", [None, False, 2])
def test_bad_speed_not_stationary(readings, bad):
    assert not finish.finish_ride(
        Game([ZERO, ZERO, (bad, False, True)] * 3), readings, save=lambda _: None
    )
    assert "rest_barrier_ms" not in readings


def test_repeated_gas_runs_existing_check_first(readings, monkeypatch):
    calls = []
    monkeypatch.setattr(
        finish, "verify_release", lambda g: calls.append("verify") or "game_stopped"
    )
    assert not finish.finish_ride(
        Game([(0, True, True)] * 2), readings, save=lambda _: calls.append("save")
    )
    assert calls == ["verify", "save"]
    assert readings["release_check"] == "game_stopped"


@pytest.mark.parametrize("state", ["game_stopped", "unverified", "on", "lost"])
def test_no_stale_success(readings, state):
    readings["rest_barrier_ms"] = 99
    readings["stationary_check"] = [ZERO] * 3
    if state == "on":
        readings["test"]["gas_state"] = "on"
    elif state == "lost":
        readings["test"]["trial_state"] = "unknown"
    else:
        readings["release_check"] = state
    game = Game([ZERO] * 3)
    assert not finish.finish_ride(game, readings, save=lambda _: None)
    assert "rest_barrier_ms" not in readings
    assert game.seen == (0 if state == "game_stopped" else 3)


def test_lost_hud_fails_closed(readings):
    assert not finish.finish_ride(Game([ZERO, (0, False, False)]), readings, save=lambda _: None)
    assert len(readings["stationary_check"]) == 2


def test_missing_frame_does_not_create_a_barrier(readings):
    def missing():
        raise Uncertain("capture")

    game = Game([])
    game.snapshot = missing
    seen = []
    with pytest.raises(Uncertain, match="capture"):
        finish.finish_ride(game, readings, save=seen.append)
    assert seen == [readings]
    assert readings["stationary_check"] == [] and "rest_barrier_ms" not in readings


def test_non_monotonic_clock_never_attests_to_a_stop():
    from importlib import import_module
    from unittest.mock import patch

    game = Game([ZERO] * 3)
    report = {"rest_barrier_ms": 99}
    module = import_module(finish.__name__)
    clock = iter((0.0, 0.2, 0.1))
    with (
        patch.object(module, "active", return_value=False),
        patch.object(module, "pedals", return_value=True),
        patch.object(module, "read_frame", return_value=0),
    ):
        with pytest.raises(Uncertain, match="invalid_release_time"):
            finish.measure_stop(game, report, clock=lambda: next(clock), pause=lambda _: None)
    assert "rest_barrier_ms" not in report

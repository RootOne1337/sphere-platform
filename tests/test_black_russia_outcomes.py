"""Only counted commands and measured endpoints. No emulator required."""

import pytest

from scripts.pilot.black_russia_outcomes import assess, summarize
from scripts.pilot.black_russia_transport import PROBE, STOP


def ride():
    return dict(
        status="stopped",
        route=[[0, 0], [0, 20], [20, 20]],
        trace=[
            dict(ms=15, x=0, y=0, s=0, off=0.2, cmd=PROBE, power=0, v=0),
            dict(ms=4100, x=0, y=20, s=20, off=0, cmd=0, power=1, v=26, gps=[0, 0]),
            dict(ms=8200, x=18, y=20, s=38, off=0.1, cmd=STOP, power=0, v=0),
        ],
    )


def test_controlled_stop_and_actual_measurements():
    s = assess(ride())
    assert s.route_m == 40 and s.progress_m == 38
    assert (s.reached, s.controls, s.top_kmh) == (True, 1, 26)
    assert (s.endpoint_m, s.elapsed_s, s.gps_samples) == (2, 8.185, 1)
    assert s.cross_track_p95_m == 0.19


@pytest.mark.parametrize(
    "changes",
    [
        {"cmd": 0},
        {"v": 1},
        {"v": None},
        {"s": 3},
        {"source": "predict"},
        {"meter": "contrast"},
        {"x": 8},
    ],
)
def test_not_stopped_proven(changes):
    r = ride()
    r["trace"][-1].update(changes)
    assert not assess(r).reached


def test_obstacle_near_destination_is_not_a_complete_route():
    bad = dict(ride(), status="road_obstacle")
    assert not assess(bad).reached
    assert not assess(dict(ride(), test={"trial_state": "error"})).reached
    assert summarize([assess(bad), assess(ride())])["ride"] == {
        "segments": 2,
        "reached": 1,
        "unfinished": {"road_obstacle": 1},
    }


def test_skip_idle_and_non_motion_data():
    assert assess([]) is None and assess({}) is None
    r = ride()
    r["trace"] = r["trace"][:1]
    assert assess(r) is None


def test_walk_requires_release_and_final_position_or_matching_arrival():
    r = dict(ride(), status="arrived", test={"trial_state": "released"})
    for q in r["trace"]:
        del q["power"]
        del q["v"]
    r["trace"][-1].update(s=39, x=19)
    assert not assess(r).reached
    assert not assess(dict(r, final=[0, 0])).reached
    assert assess(dict(r, final=[19, 20])).reached
    assert not assess(dict(r, final=[19, 20], test={})).reached
    r.update(status="at_rental", arrival_panel="scooter_counter")
    assert assess(r).reached
    assert not assess(dict(r, arrival_panel="dealership")).reached


@pytest.mark.parametrize(
    "bad", [{"s": 50}, {"s": float("nan")}, {"ms": 1}, {"off": -1}, {"x": float("nan")}]
)
def test_refuse_invalid_logs(bad):
    r = ride()
    r["trace"][-1].update(bad)
    with pytest.raises(ValueError):
        assess(r)

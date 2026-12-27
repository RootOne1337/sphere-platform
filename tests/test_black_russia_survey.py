"""Camera-only recovery on a synthetic foreground pedestrian session."""

import numpy as np
import pytest

from scripts.pilot import black_russia_survey as sv
from scripts.pilot.black_russia_radar import Uncertain


class Session:
    def __init__(self):
        self.atlas = object()
        self.engine = object()
        self.frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        self.frame[:, ::2, :] = 110
        self.angles = []
        self.n = 0

    def hud(self):
        self.n += 1
        return self.frame

    def turn(self, dx):
        self.angles.append(dx)
        return self.hud()


@pytest.fixture
def scene(monkeypatch):
    s = Session()
    monkeypatch.setattr(sv, "pedals", lambda f: False)
    monkeypatch.setattr(sv, "arc_fraction", lambda f: 0.91)
    monkeypatch.setattr(sv, "mini_angle", lambda f: 80)
    return s


def fake(monkeypatch, *items):
    items = iter(items)

    def local(view):
        view.hud()
        r = next(items)
        if r:
            raise Uncertain(r)
        view.hud()
        return sv.Anchor((2.0, 1.0), 33.0)

    monkeypatch.setattr(sv, "first_lock", local)


@pytest.mark.parametrize(
    "failures", [(), ("unobservable_axis",), ("weak_registration", "low_structural_support")]
)
def test_use_new_pair_per_heading(monkeypatch, scene, failures):
    fake(monkeypatch, *failures, None)
    r = sv.survey(scene, turn_camera=True)
    assert r.anchor.xy == (2.0, 1.0)
    assert r.turns == tuple(scene.angles) == (-109, -206)[: len(failures)]
    assert r.failures == failures and scene.n == r.frames == 2 * len(failures) + 2


@pytest.mark.parametrize(
    "why",
    [
        "wrong_screen_registration_notice",
        "jump",
        "texture_contradiction",
        "moving_start",
        "global_local_disagreement",
        "invalid_candidates",
        "unstable_fit",
    ],
)
def test_no_turn_after_conflict(monkeypatch, scene, why):
    fake(monkeypatch, why, None)
    with pytest.raises(Uncertain, match=why):
        sv.survey(scene, turn_camera=True)
    assert not scene.angles


def test_observation_only_default(monkeypatch, scene):
    fake(monkeypatch, "little_detail")
    with pytest.raises(Uncertain, match="little_detail"):
        sv.survey(scene)
    assert not scene.angles


def test_limited_attempts(monkeypatch, scene):
    fake(monkeypatch, "little_detail", "too_little_map", "weak_acquisition", None)
    with pytest.raises(Uncertain, match="weak_acquisition"):
        sv.survey(scene, turn_camera=True)
    assert scene.angles == [-109, -206]


@pytest.mark.parametrize(
    "mode", ["opaque", "moving", "different_heading", "injury", "riding", "wrong_shape"]
)
def test_second_frame_veto(monkeypatch, scene, mode):
    fake(monkeypatch, "little_detail", None)

    def changed():
        scene.n += 1
        if scene.n == 1:
            return scene.frame
        if mode == "wrong_shape":
            return None
        if mode == "injury":
            monkeypatch.setattr(sv, "arc_fraction", lambda f: 0.18)
        if mode == "riding":
            monkeypatch.setattr(sv, "pedals", lambda f: True)
        if mode == "different_heading":
            monkeypatch.setattr(sv, "mini_angle", lambda f, it=iter((135, 90)): next(it))
        if mode == "opaque":
            return np.zeros_like(scene.frame)
        if mode == "moving":
            return 255 - scene.frame
        return scene.frame

    scene.hud = changed
    with pytest.raises(Uncertain):
        sv.survey(scene, turn_camera=True)
    assert not scene.angles


@pytest.mark.parametrize(
    "kwargs",
    [
        dict(turn_camera=1),
        dict(budget=True),
        dict(budget=0),
        dict(budget=-1),
        dict(budget=float("nan")),
        dict(budget=90),
    ],
)
def test_bad_options(scene, kwargs):
    with pytest.raises(ValueError):
        sv.survey(scene, **kwargs)
    assert not scene.angles and scene.n == 0


@pytest.mark.parametrize("elapsed", [11, -1, float("nan"), float("inf")])
def test_stop_after_clock_violation(monkeypatch, scene, elapsed):
    fake(monkeypatch, "unobservable_axis", None)
    clock = iter((10, 10, 10 + elapsed))
    with pytest.raises(Uncertain, match="survey_budget"):
        sv.survey(scene, turn_camera=True, clock=lambda: next(clock))
    assert not scene.angles


def test_no_late_lock(monkeypatch, scene):
    fake(monkeypatch, None)
    clock = iter((0, 0.1, 0.2, 0.3, 0.4, 10.01))
    with pytest.raises(Uncertain, match="survey_budget"):
        sv.survey(scene, clock=lambda: next(clock))


def test_no_turn_without_time_to_measure(monkeypatch, scene):
    fake(monkeypatch, "low_structural_support")
    with pytest.raises(Uncertain, match="survey_budget"):
        sv.survey(scene, budget=1.5, turn_camera=True)
    assert not scene.angles


def test_consume_last_observation_from_turn_exactly_once(monkeypatch, scene):
    seen = []

    def pair(views):
        seen.append(views.hud())
        if len(seen) == 1:
            raise Uncertain("unobservable_axis")
        seen.append(views.hud())
        return sv.Anchor((1.0, 1.0), 0.0)

    monkeypatch.setattr(sv, "first_lock", pair)
    turn = scene.frame.copy()
    scene.turn = lambda dx: turn
    out = sv.survey(scene, turn_camera=True)
    assert out.frames == 4 and scene.n == 3 and len(seen) == 3
    assert seen[1] is turn and seen[2] is scene.frame and seen[2] is not turn

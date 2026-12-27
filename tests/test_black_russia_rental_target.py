"""Synthetic BGR controls and state checks. No rental or device access."""

from dataclasses import replace

import numpy as np
import pytest

from scripts.pilot.black_russia_pickup import PANELS
from scripts.pilot.black_russia_rental_target import (
    Counter,
    RentalReader,
    Sight,
    approach,
    check_pair,
)


def sign(t=1.0, **changes):
    return replace(Sight(t, 970, 454, 0.98, 0.58, 176.0, "world_hud"), **changes)


def decide(a, b, **overrides):
    args = dict(now=1.35, stationary=True, on_foot=True, terminal_zone=True, path_clear=True)
    return approach(a, b, **(args | overrides))


@pytest.mark.parametrize(
    ("x", "expected"),
    [
        (365, "turn_left"),
        (804, "turn_left"),
        (827, "turn_left"),
        (828, "short_step"),
        (960, "short_step"),
        (1092, "short_step"),
        (1093, "turn_right"),
        (1242, "turn_right"),
    ],
)
def test_direction_uses_native_pixel_error(x, expected):
    a, b = sign(x=x), sign(1.25, x=x)
    decision = decide(a, b)
    assert decision.status == expected and decision.dx == x - 960 and decision.target is b


@pytest.mark.parametrize(
    "changes",
    [
        {"x": 347},
        {"x": 1573},
        {"y": 271},
        {"y": 677},
        {"x": 970.1},
        {"y": True},
        {"score": 0.889},
        {"score": float("nan")},
        {"runner_up": 0.89},
        {"prompt_contrast": 127.9},
        {"screen": "registration_notice"},
        {"screen": "scooter_offer_0"},
        {"screen": "scooter_counter"},
    ],
)
def test_invalid_or_ambiguous_second_read_never_yields_direction(changes):
    a, b = sign(), sign(1.25, **changes)
    assert check_pair(a, b) is None
    outcome = decide(a, b)
    assert outcome.status == "unknown" and outcome.target is outcome.dx is None


@pytest.mark.parametrize("t", [None, True, 0.5, 1.0, 1.16, 1.96, float("nan"), float("inf"), 2**54])
def test_requires_ordered_fresh_capture_times(t):
    assert check_pair(sign(), sign(t)) is None
    assert check_pair(Counter(1), Counter(t)) is None


def test_duplicates_changed_panel_missing_view_and_stale_decisions():
    a, b = sign(), sign(1.25)
    for left, right in ((None, b), (a, None), (a, a), (a, Counter(1.25)), (Counter(1), b)):
        assert check_pair(left, right) is None and decide(left, right).status == "unknown"
    for now in (1.24, 1.67, True, float("nan")):
        assert decide(a, b, now=now).reason == "stale"
    assert check_pair(a, sign(1.25, x=979)) is not None
    assert check_pair(a, sign(1.25, x=978, y=459)) is None


def test_threshold_crossing_is_not_a_stable_command():
    result = decide(sign(x=828), sign(1.25, x=827))
    assert result.status == "unknown" and result.reason == "threshold_crossing"


@pytest.mark.parametrize(
    "context",
    [
        {"stationary": False},
        {"stationary": 1},
        {"on_foot": False},
        {"on_foot": 1},
        {"terminal_zone": False},
        {"terminal_zone": 1},
        {"path_clear": False},
        {"path_clear": 1},
        {"progress": False},
        {"previous_step_at": 0.9},
        {"previous_step_at": 1.1, "progress": True},
        {"previous_step_at": float("nan"), "progress": True},
        {"cancelled": True},
    ],
)
def test_apparent_alignment_never_overrides_risk(context):
    assert decide(sign(), sign(1.25), **context).status == "unknown"


def test_recheck_uses_new_pair_and_independent_progress():
    assert decide(sign(), sign(1.25), previous_step_at=0.7, progress=True).status == "short_step"
    lost = decide(sign(), sign(1.25), previous_step_at=1.15, progress=True)
    assert lost.status == "unknown" and lost.reason == "pre_step_view"


def test_nearly_centred_title_at_a_distance_is_insufficient():
    a, b = sign(x=961, y=426), sign(1.25, x=961, y=426)
    assert decide(a, b).reason == "uncalibrated_height"
    assert approach(a, b, now=1.35).status == "unknown"
    assert decide(sign(x=880), sign(1.25, x=880), terminal_zone=False).status == "unknown"


def test_no_external_screen_returns_only_geometry():
    a, b = sign(screen=None), sign(1.25, screen=None)
    assert check_pair(a, b) == b
    assert decide(a, b).reason == "unverified_hud_or_motion"
    assert check_pair(a, replace(b, screen="world_hud")) is None


def test_counter_is_a_separate_event_and_cancel_is_terminal():
    a, b = Counter(1.0), Counter(1.25)
    observed = approach(a, b, now=1.35)
    assert observed.status == "counter" and observed.target is observed.dx is None
    assert approach(a, b, now=1.35, cancelled=True).status == "unknown"
    assert decide(sign(x=825, y=486), sign(1.25, x=825, y=486), cancelled=True).status == "unknown"


def draw_sign(frame, x=921, y=447, *, prompt=True):
    rng = np.random.default_rng(42)
    patch = frame[y - 17 : y + 17, x - 178 : x + 178]
    patch[rng.random(patch.shape[:2]) < 0.23] = (0, 255, 255)
    if prompt:
        text = frame[y + 18 : y + 47, x - 222 : x + 222]
        text[rng.random(text.shape[:2]) < 0.48] = (255, 255, 255)
    return frame


def blank():
    return np.zeros((1080, 1920, 3), np.uint8)


@pytest.fixture(scope="module")
def reader():
    return RentalReader.calibrate(draw_sign(blank()))


def test_detector_translates_both_lines_and_ignores_outside_search(reader):
    image = draw_sign(blank(), x=445, y=459)
    draw_sign(image, x=921, y=100)
    sight = reader.read(image, t=1.0, screen="world_hud")
    assert (sight.x, sight.y) == (445, 459) and sight.score > 0.99 and sight.prompt_contrast == 255
    assert reader.read(image, t=1.0, screen="scooter_counter") is None
    assert reader.read(image, t=1.0, screen="scooter_offer_0") is None
    assert reader.read(image, t=1.0, screen="unknown") is None


def test_multiple_peaks_are_rejected_even_when_only_one_has_a_prompt(reader):
    image = draw_sign(blank(), x=480)
    draw_sign(image, x=1220, prompt=False)
    assert reader.read(image, t=0) is None
    with pytest.raises(ValueError):
        RentalReader.calibrate(image, center=(480, 447))


def test_unreadable_prompt_masked_title_dimmed_and_wrong_colours(reader):
    image = draw_sign(blank())
    assert reader.read(image // 2, t=0.1) is None
    assert reader.read(image[:, :, ::-1], t=0.1) is None
    damaged = image.copy()
    damaged[430:464, 743:902] = 0
    assert reader.read(damaged, t=0.1) is None
    for start in (699, 847, 995):
        damaged = image.copy()
        damaged[465:494, start : start + 148] = 255
        assert reader.read(damaged, t=0.1) is None
    no_prompt = draw_sign(blank(), prompt=False)
    assert reader.read(no_prompt, t=0.1) is None
    with pytest.raises(ValueError):
        RentalReader.calibrate(no_prompt)


def test_native_counter_requires_external_panel_information_and_nondim_regions(reader):
    image = blank()
    assert reader.read(image, t=1.0, screen="scooter_counter") is None
    for x, y, u, v in PANELS["scooter_counter"][1:]:
        image[y:v:2, x:u] = 255
    assert reader.read(image, t=1.0) is None
    assert reader.read(image, t=1.0, screen="scooter_offer_100") is None
    assert reader.read(image, t=1.0, screen="scooter_counter") == Counter(1.0)
    assert reader.read(image, t=1.0, screen="world_hud") is None


def test_invalid_frames_times_and_profile_geometry(reader):
    image = draw_sign(blank())
    for bad in (None, image[:900], image[:, :, 0], image.astype(np.uint16)):
        assert reader.read(bad, t=1.0) is None
        with pytest.raises(ValueError):
            RentalReader.calibrate(bad)
    for center in (None, (120, 450), (960, 200), (921.0, 447), (False, 440), [921]):
        with pytest.raises(ValueError):
            RentalReader.calibrate(image, center)
    assert reader.read(image, t=True) is None
    with pytest.raises(ValueError):
        RentalReader.calibrate(blank())

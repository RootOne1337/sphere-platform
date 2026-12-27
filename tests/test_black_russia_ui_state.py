"""Synthetic numeric windows for the optional, read-only LDPlayer calibration check."""

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("cv2")
from scripts.pilot.black_russia_ui_state import REGIONS, inspect  # noqa: E402


@pytest.fixture
def frames():
    rng = np.random.default_rng(42)
    return [rng.integers(0, 256, (1080, 1920), dtype=np.uint8) for _ in range(3)]


def copy_region(source, target, region):
    x, y, right, bottom = REGIONS[region]
    target[y:bottom, x:right] = source[y:bottom, x:right]


def test_server_label_alone_cannot_confirm_tutorial(frames):
    tutorial, offline, query = frames
    copy_region(tutorial, query, "server")
    assert inspect(tutorial, offline, query)["state"] == "unknown"


def test_disconnect_overrides_all_hud_signals(frames):
    tutorial, offline, query = frames
    for name in REGIONS:
        copy_region(offline if name == "disconnect_banner" else tutorial, query, name)
    assert inspect(tutorial, offline, query)["state"] == "disconnected_banner"


def test_independent_hud_regions(frames):
    tutorial, offline, query = frames
    for name in ("server", "run", "tutorial_exit", "objective"):
        copy_region(tutorial, query, name)
    assert inspect(tutorial, offline, query)["state"] == "tutorial_visible"


@pytest.mark.parametrize("name", ["server", "run", "objective", "tutorial_exit"])
def test_missing_required_feature_is_unknown(frames, name):
    tutorial, offline, query = frames
    sample = tutorial.copy()
    copy_region(query, sample, name)
    assert inspect(tutorial, offline, sample)["state"] == "unknown"


def test_other_server_name_keeps_prologue_identifiable(frames):
    tutorial, offline, sample = frames
    query = tutorial.copy()
    query[1025:1055, 90:230] = sample[1025:1055, 90:230]
    assert inspect(tutorial, offline, query)["state"] == "tutorial_visible"
    copy_region(sample, query, "server")
    assert inspect(tutorial, offline, query)["state"] == "unknown"


def test_empty_regions_do_not_count_as_matches(frames):
    tutorial, offline, query = frames
    query.fill(0)
    assert inspect(tutorial, offline, query)["state"] == "unknown"
    assert inspect(query, query, tutorial)["state"] == "unknown"


@pytest.mark.parametrize("line", range(7))
def test_disconnect_can_move_to_any_chat_row(frames, line):
    tutorial, offline, sample = frames
    x, y, right, bottom = REGIONS["disconnect_banner"]
    dy = (line - 5) * 33
    sample[y + dy : bottom + dy, x:right] = offline[y:bottom, x:right]
    assert inspect(tutorial, offline, sample)["state"] == "disconnected_banner"


def test_identical_disconnect_prefix_is_insufficient(frames):
    tutorial, offline, sample = frames
    x, y, right, bottom = REGIONS["disconnect_banner"]
    sample[y:bottom, x : right - 90] = offline[y:bottom, x : right - 90]
    assert inspect(tutorial, offline, sample)["state"] == "unknown"


def panel_fixture(source, target, key):
    from scripts.pilot.black_russia_ui_state import PANELS

    for x, y, right, bottom in PANELS[key].values():
        target[y:bottom, x:right] = source[y:bottom, x:right]


@pytest.mark.parametrize(
    ("brightness", "expected"),
    [
        ((120, 45), "quest_restart_selected"),
        ((45, 120), "quest_stop_selected"),
        ((111, 121), "quest_selection_unclear"),
    ],
)
def test_modal_priority_and_highlighted_row(frames, brightness, expected):
    tutorial, offline, dialog = frames
    sample = tutorial.copy()
    panel_fixture(dialog, sample, "menu")
    for value, top in zip(brightness, (468, 530), strict=True):
        sample[top : top + 30, 1204:1212] = value
    assert inspect(tutorial, offline, sample, panels={"menu": dialog})["state"] == expected
    copy_region(offline, sample, "disconnect_banner")
    result = inspect(tutorial, offline, sample, panels={"menu": dialog})
    assert result["state"] == "disconnected_banner"


def test_android_9_selected_red_letters_and_white_number(frames):
    tutorial, offline, dialog = frames
    sample = tutorial.copy()
    panel_fixture(dialog, sample, "menu")
    sample[468:498, 1204:1212] = 45
    sample[530:560, 1204:1212] = 120
    sample[534:567, 725:1066] = 121 + dialog[534:567, 725:1066] // 40
    sample[538:557, 728:744] = 253
    assert (
        inspect(tutorial, offline, sample, panels={"menu": dialog})["state"]
        == "quest_stop_selected"
    )
    sample[534:567, 752:1069] = 121
    assert (
        inspect(tutorial, offline, sample, panels={"menu": dialog})["state"] == "ambiguous_overlay"
    )


def test_matching_quest_dialog_without_tutorial_is_a_different_story(frames):
    tutorial, offline, dialog = frames
    result = inspect(tutorial, offline, dialog, panels={"menu": dialog})
    assert result["state"] == "other_quest_menu"


@pytest.mark.parametrize(
    ("key", "expected"),
    [("events", "event_center"), ("lobby", "guest_lobby"), ("world", "world_hud")],
)
def test_complete_panels_only(frames, key, expected):
    from scripts.pilot.black_russia_ui_state import PANELS

    tutorial, offline, example = frames
    sample = np.zeros_like(example)
    panel_fixture(example, sample, key)
    assert inspect(tutorial, offline, sample, panels={key: example})["state"] == expected
    x, y, right, bottom = next(iter(PANELS[key].values()))
    sample[y:bottom, x:right] = 0
    assert inspect(tutorial, offline, sample, panels={key: example})["state"] == "unknown"


def test_incompatible_panels_do_not_pick_an_action(frames):
    tutorial, offline, example = frames
    result = inspect(tutorial, offline, example, panels={"world": example, "lobby": example})
    assert result["state"] == "ambiguous_overlay"


@pytest.fixture
def winter(frames):
    """Artificial layout primitives only. No calibration images or player data."""
    tutorial, offline, example = frames
    reference = np.zeros_like(example)
    sample = np.zeros_like(example)
    for x, y, right, bottom in ((42, 40, 265, 79), (48, 250, 222, 308), (48, 752, 213, 815)):
        reference[y:bottom, x:right] = example[y:bottom, x:right]
        sample[y:bottom, x:right] = example[y:bottom, x:right]
    for q in (sample, reference):
        q[23:92, 1806:1875] = 72
        q[25:90, 1808:1873] = 27
    # The ordinary reference carries an X. The winter control is empty.
    for i in range(-10, 11):
        for sign in (-1, 1):
            x = 1840 + sign * i
            reference[57 + i, x - 2 : x + 3] = 253
    sample[148:191, 1180:1855:5] = 225
    sample[555:595, 680:707] = 212
    sample[595:635, 730:746] = 212
    sample[635:675, 780:807] = 212
    sample[425:665, 870:1070:2] = 40
    sample[425:545, 870:950] += 45
    sample[545:585, 830:870] = 46
    sample[545:585, 910:950] = 37
    sample[545:585, 910:950:2] = 127
    for y in (468, 509, 562, 615, 669, 722):
        sample[y : y + 17, 976:1304:6] = 245
    return tutorial, offline, reference, sample


def test_winter_events_preserve_the_normal_x_score_and_bank_contract(winter):
    from scripts.pilot.black_russia_ui_state import PANELS

    tutorial, offline, reference, sample = winter
    panels = {"events": reference}
    assert PANELS["events"] == {
        "title": (42, 40, 265, 79),
        "dismiss": (1807, 24, 1873, 92),
    }
    legacy = inspect(tutorial, offline, reference, panels=panels)
    assert legacy["state"] == "event_center"
    assert legacy["scores"]["events"] == 1
    assert "events_winter_frame" not in legacy["scores"]
    assert inspect(tutorial, offline, sample)["state"] == "unknown"
    result = inspect(tutorial, offline, sample, panels=panels)
    assert result["state"] == "event_center"
    assert result["scores"]["events"] < 0.80
    assert result["scores"]["events_winter_frame"] >= 0.93


@pytest.mark.parametrize(
    ("bounds", "value"),
    [
        ((42, 40, 265, 79), 0),  # heading
        ((1801, 18, 1879, 97), 27),  # no outline
        ((1871, 18, 1879, 97), 0),  # damaged right edge
        ((1840, 57, 1844, 61), 89),  # unexpected control inside the frame
        ((48, 250, 222, 308), 0),  # upper tab
        ((48, 752, 213, 815), 0),  # lower tab
        ((680, 555, 730, 595), 0),  # first diagonal highlight
        ((730, 595, 780, 635), 0),
        ((780, 635, 830, 675), 0),
        ((680, 515, 830, 555), 230),  # bright overlay above artwork
        ((1180, 148, 1405, 191), 0),  # winter heading
        ((640, 385, 1313, 708), 45),  # another central modal
        ((835, 465, 995, 585), 38),  # smaller modal between artwork and text
        ((870, 425, 950, 545), 0),
        ((830, 545, 870, 585), 110),  # flat patch in the wrong shade
        ((910, 545, 950, 585), 215),  # missing transition to highlights
        ((976, 468, 1140, 485), 0),  # short first line
        ((976, 562, 1140, 579), 45),  # cropped line
        ((1140, 615, 1304, 632), 255),  # bright replacement
        ((976, 687, 1304, 694), 213),  # filled space between lines
    ],
)
def test_winter_frame_requires_every_independent_cue(winter, bounds, value):
    tutorial, offline, reference, sample = winter
    x, y, right, bottom = bounds
    sample[y:bottom, x:right] = value
    result = inspect(tutorial, offline, sample, panels={"events": reference})
    assert result["state"] == "unknown"
    assert "events_winter_frame" not in result["scores"]


def test_winter_frame_rejects_bad_calibration_or_dimmed_title(winter):
    tutorial, offline, reference, sample = winter
    dimmed = sample.copy()
    dimmed[40:79, 42:265] //= 2
    assert inspect(tutorial, offline, dimmed, panels={"events": reference})["state"] == "unknown"
    reference[18:97, 1801:1879] = 27
    assert inspect(tutorial, offline, sample, panels={"events": reference})["state"] == "unknown"


def test_winter_frame_rejects_textured_modal_with_matching_average_brightness(winter):
    tutorial, offline, reference, sample = winter
    sample[425:545, 870:950:2] = 120
    sample[425:545, 871:950:2] = 10
    assert inspect(tutorial, offline, sample, panels={"events": reference})["state"] == "unknown"


def test_winter_frame_still_defers_to_disconnect(winter):
    tutorial, offline, reference, sample = winter
    copy_region(offline, sample, "disconnect_banner")
    result = inspect(tutorial, offline, sample, panels={"events": reference})
    assert result["scores"]["events_winter_frame"] >= 0.93
    assert result["state"] == "disconnected_banner"


def test_winter_page_does_not_override_disconnect_or_a_quest_dialog(winter, frames):
    tutorial, offline, reference, sample = winter
    dialog = frames[2]
    panels = {"events": reference, "menu": dialog}
    panel_fixture(dialog, sample, "menu")
    assert inspect(tutorial, offline, sample, panels=panels)["state"] == "other_quest_menu"
    sample[534:567, 725:1066] = 0
    assert inspect(tutorial, offline, sample, panels=panels)["state"] == "ambiguous_overlay"
    copy_region(offline, sample, "disconnect_banner")
    assert inspect(tutorial, offline, sample, panels=panels)["state"] == "disconnected_banner"


def test_screens_classify_honors_the_winter_variant_and_competing_overlay(winter):
    from types import SimpleNamespace

    from scripts.pilot.black_russia_screens import Screens

    tutorial, offline, reference, sample = winter
    screens = Screens.__new__(Screens)
    screens.base = SimpleNamespace(
        tutorial=tutorial, disconnected=offline, panels={"events": reference}
    )
    screens.patches = {}
    assert screens.classify(sample) == "event_center"
    screens.patches["guest_lobby"] = [SimpleNamespace(strength=lambda gray: 1.0)]
    assert screens.classify(sample) == "ambiguous_overlay"

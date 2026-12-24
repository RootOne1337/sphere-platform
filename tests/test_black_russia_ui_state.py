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

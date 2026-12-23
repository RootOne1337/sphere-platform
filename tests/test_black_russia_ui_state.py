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


def test_empty_regions_do_not_count_as_matches(frames):
    tutorial, offline, query = frames
    query.fill(0)
    assert inspect(tutorial, offline, query)["state"] == "unknown"
    assert inspect(query, query, tutorial)["state"] == "unknown"

from datetime import datetime, timezone

import numpy as np
import pytest

from scripts.pilot.black_russia_frame_stamp import Caption, movie, saved

END = datetime(2026, 12, 27, 19, 0, 2, tzinfo=timezone.utc).timestamp()


def test_saved_uses_supplied_timezone_across_midnight():
    stamp = saved("capture-22", mtime=END, offset_minutes=300)
    assert stamp.time == "28.12.2026 00:00:02 UTC+05:00"
    assert "saved" in stamp.source


def test_estimated_time_preserves_the_clip_position_and_rolls_back():
    stamp = movie("clip", mtime=END, offset_minutes=300, frame_seconds=0.25, duration=4)
    assert stamp.time == "~27.12.2026 23:59:58 UTC+05:00"
    assert "+0.25s" in stamp.source


def test_first_frame_clock_beats_a_later_file_copy():
    stamp = movie(
        "clip",
        mtime=END + 86400,
        started_at=END,
        offset_minutes=-210,
        frame_seconds=1.02,
        duration=4,
    )
    assert stamp.time == "27.12.2026 15:30:03 UTC-03:30"


def test_no_duration_is_not_a_wall_clock():
    assert (
        movie("clip", mtime=END, offset_minutes=0, frame_seconds=1, duration=None).time
        == "Wall time unknown"
    )


@pytest.mark.parametrize(
    ("frame", "duration"),
    [(True, 1), (-1, 1), (3, 2), (0, -2), (0, 0), (0, float("nan")), (float("inf"), 5)],
)
def test_bad_stream_clock(frame, duration):
    with pytest.raises(ValueError):
        movie("clip", mtime=END, offset_minutes=0, frame_seconds=frame, duration=duration)


@pytest.mark.parametrize("offset", [None, True, 842, -841, 1.5])
def test_bad_offset(offset):
    with pytest.raises(ValueError):
        saved("clip", mtime=END, offset_minutes=offset)


@pytest.mark.parametrize("width", [300, 365, 670, 1920])
def test_panel_keeps_all_pixels_including_the_hud(width):
    raw = np.random.default_rng(42).integers(0, 256, (179, width, 3), dtype=np.uint8)
    ref = raw.copy()
    panel = movie(
        "clip-042", mtime=END, offset_minutes=300, frame_seconds=107.25, duration=130
    ).append(raw)
    assert np.array_equal(panel[:179], ref)
    assert np.array_equal(raw, ref)
    assert panel.shape[0] > 179 and panel.shape[1:] == (width, 3)
    assert panel[179:].max() > 180
    assert np.all(panel[179:, -3:] == (32, 27, 22))


def test_reject_invisible_or_unrenderable_text():
    with pytest.raises(ValueError):
        Caption("one\ntwo", "bad").append(np.zeros((40, 420, 3), dtype=np.uint8))
    with pytest.raises(ValueError):
        Caption("x" * 76, "time").append(np.zeros((40, 290, 3), dtype=np.uint8))
    with pytest.raises(ValueError):
        Caption("x", "time").append(np.zeros((40, 45), dtype=np.uint8))

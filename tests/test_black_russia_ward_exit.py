"""Original synthetic shapes and coordinate controls. No game assets."""

from __future__ import annotations

from dataclasses import replace

import cv2
import numpy as np
import pytest

from scripts.pilot import black_russia_ward_exit as module
from scripts.pilot.black_russia_interior import WalkMap
from scripts.pilot.black_russia_ward_exit import ExitReader, check_pair, confirm_arzamas


def _arrow(frame, x=1091, width=80):
    r = width // 2
    s = r // 2
    poly = np.array(
        [
            (x - s, 484),
            (x + s, 484),
            (x + s, 600),
            (x + r, 600),
            (x, 690),
            (x - r, 600),
            (x - s, 600),
        ],
        np.int32,
    )
    cv2.fillPoly(frame, [poly], (190, 127, 126))


def _image(*, width=80, x=1091, skip=(), shift=0, hud=True):
    frame = np.zeros((1080, 1920, 3), np.uint8)
    if hud:
        cv2.ellipse(frame, (160, 160), (127, 127), 0, 136, 188, (73, 71, 249), 5)
    if width:
        _arrow(frame, x, width)
    for i, (label, y) in enumerate((("TAG", 552), ("A01", 611), ("A02", 640))):
        if i not in skip:
            coord = (x - 119 + (shift if i == 1 else 0), y)
            cv2.putText(
                frame,
                label,
                coord,
                cv2.FONT_HERSHEY_SIMPLEX,
                0.65,
                (0, 255, 255) if i == 0 else (255, 255, 255),
                2,
            )
    return frame


@pytest.fixture(scope="module")
def reader(tmp_path_factory):
    path = tmp_path_factory.mktemp("sign") / "profile.npz"
    ExitReader.calibrate(_image()).save(path)
    return ExitReader.load(path)


def test_rotating_arrow_requires_title_and_both_aligned_instructions(reader):
    narrow = reader(_image(width=32))
    wide = reader(_image(width=126, x=1094))
    assert narrow.width < wide.width and narrow.ready and wide.ready
    assert check_pair(narrow, wide) is wide
    for missing in [(0,), (1,), (2,), (0, 1, 2)]:
        hint = reader(_image(skip=missing))
        assert hint is not None and not hint.ready
        assert check_pair(wide, hint) is None
    slipped = reader(_image(shift=7))
    assert slipped.title_score > 0.99 and slipped.prompt_score > 0.99
    assert not slipped.aligned and not slipped.ready


def test_reject_partial_duplicate_or_missing_arrow(reader):
    assert reader(_image(width=0)) is None
    duplicate = _image()
    _arrow(duplicate, x=520)
    assert reader(duplicate) is None
    false_shape = _image(width=0)
    false_shape[484:691, 1028:1156] = (190, 127, 126)
    assert reader(false_shape) is None
    assert reader(_image(x=1750)).ready is False
    assert reader(None) is None
    assert reader(_image()[:720]) is None
    assert reader(np.zeros((1080, 1920, 3), np.float32)) is None


def test_pair_requires_stationary_independent_samples(reader):
    first = reader(_image())
    assert check_pair(first, first) is None
    for bad in (
        None,
        replace(first, x=first.x + 12),
        replace(first, height=first.height + 30),
        replace(first, prompt_score=float("nan")),
    ):
        assert check_pair(first, bad) is None
        assert check_pair(bad, first) is None


def test_bad_profiles_rejected(tmp_path):
    with pytest.raises(ValueError, match="Invalid"):
        ExitReader.calibrate(_image()[:720])
    with pytest.raises(ValueError, match="Invalid"):
        ExitReader.calibrate(_image(skip=(2,)))
    with pytest.raises(ValueError, match="Invalid"):
        ExitReader.calibrate(_image(), (1091.5, 546))
    with pytest.raises(ValueError, match="arrow"):
        ExitReader.calibrate(_image(width=0))
    path = tmp_path / "wrong.npz"
    np.savez(path, unrelated=np.zeros(4))
    with pytest.raises(ValueError, match="Incomplete"):
        ExitReader.load(path)


def _outside_bundle(path):
    assert path.name == "arzamas"
    graph = WalkMap(
        np.array([[-286.98, 574.73, 11.077]]), np.full((1, 8), -1, dtype=np.int32), np.ones(1), 0.16
    )
    return graph, {"site": "arzamas", "type": "partial_exterior"}


def test_verified_street_position_and_two_nearby_independent_fixes(monkeypatch, reader, tmp_path):
    monkeypatch.setattr(module, "load_bundle", _outside_bundle)
    first, second = reader(_image(width=50)), reader(_image(width=100))
    outside = _image(width=0, skip=(0, 1, 2))
    visual = (-286.83, 574.77)
    measured = (-286.99, 574.75, 12.116)

    def confirm(frame=outside, xy=visual, xyz=measured, entry=first):
        return confirm_arzamas(entry, second, frame, visual_xy=xy, avatar_xyz=xyz, atlas=tmp_path)

    fix = confirm()
    assert fix.foot == (-286.98, 574.73, 11.077)
    assert fix.visual_error < 0.17 and fix.grid_error < 0.03
    assert confirm(entry=None) is None
    assert confirm(frame=_image()) is None
    assert confirm(frame=np.zeros_like(outside)) is None
    assert confirm(frame=_image(skip=(0, 1, 2))) is None
    assert confirm(xy=(0, 0)) is None
    assert confirm(xy=(np.nan, 574.77)) is None
    assert confirm(xyz=measured[:2]) is None
    assert confirm(xyz=None) is None
    assert confirm(xy=("unknown", 0.0)) is None
    assert confirm(xyz=(*measured[:2], 2501.04)) is None
    assert confirm(xy=(1, 2), xyz=(1, 2, 12.116)) is None

"""Only generated patterns are used for the target profile and observations."""

from dataclasses import replace

import cv2
import numpy as np
import pytest

from scripts.pilot.black_russia_marker import MarkerReader
from scripts.pilot.black_russia_mine_target import (
    BeltSceneReader,
    MineTargetReader,
    Target,
    check_pair,
    check_scene_pair,
)


def _draw_pin(frame, x, y, label, red=(65, 65, 254)):
    cv2.circle(frame, (x, y - 8), 18, red, -1)
    points = np.array([(x - 17, y - 3), (x + 17, y - 3), (x, y + 27)], np.int32)
    cv2.fillConvexPoly(frame, points, red)
    cv2.circle(frame, (x, y - 8), 9, (50, 50, 50), -1)
    centres = (-26, -9, 20) if len(label) == 2 else (-17, 12)
    for symbol, centre in zip(label + "M", centres, strict=True):
        mask = np.zeros((40, 40), np.uint8)
        cv2.putText(mask, symbol, (4, 28), cv2.FONT_HERSHEY_SIMPLEX, 1, 255, 2)
        left, top, w, h = cv2.boundingRect(mask)
        width = 20 if symbol == "M" else 14
        glyph = cv2.resize(
            mask[top : top + h, left : left + w], (width, 21), interpolation=cv2.INTER_NEAREST
        )
        x0 = x + centre - width // 2
        frame[y + 40 : y + 61, x0 : x0 + width][glyph > 0] = 255
    return frame


def _example(label="28", x=960, y=550):
    return _draw_pin(np.full((1080, 1920, 3), 50, np.uint8), x, y, label)


def _samples():
    for value in (10, 23, 45, 67, 8, 9):
        yield _example(str(value)), 960, 550, value


def _frame(kind="ore", dig=False):
    frame = np.full((1080, 1920, 3), 50, np.uint8)
    for x, y, key in (
        (1480, 288, "ACTIVE"),
        (1480, 344, kind),
        (860, 598, "DIG") if dig else (82, 608, "OK"),
    ):
        cv2.putText(frame, key, (x, y), cv2.FONT_HERSHEY_SIMPLEX, 1, (240, 240, 240), 3)
    return frame


def _occluded(frame, x, y, *, glow=True, pin=True):
    if glow:
        frame[y - 80 : y + 80, x - 100 : x + 100] = (17, 20, 154)
    if pin:
        _draw_pin(frame, x, y, "6")
    for line, base in (("XXXX YYYY", 0), ("YYYY XXXX", 20)):
        cv2.putText(
            frame, line, (x - 88, y + base), cv2.FONT_HERSHEY_SIMPLEX, 1.03, (10, 160, 160), 3
        )
    return frame


@pytest.fixture(scope="module")
def reader(tmp_path_factory):
    path = tmp_path_factory.mktemp("target")
    marker = MarkerReader.calibrate(_samples())
    examples = {
        "1030-outfit-end": _frame(),
        "1048-tap-end": _frame("belt"),
        "1040-spot-end": _frame(dig=True),
        "1075-between-end": _occluded(_frame(), 1124, 510),
        "1137-view-end": _draw_pin(_frame("belt"), 1090, 416, "14"),
    }
    for key, image in examples.items():
        assert cv2.imwrite(str(path / (key + ".png")), image)
    profile = path / "target.npz"
    MineTargetReader.calibrate(path, marker).save(profile)
    return MineTargetReader.load(profile, marker)


def test_partial_ore_must_keep_fragment_and_distance(reader):
    frame = _occluded(_frame(), 900, 510)
    first = reader(frame, expected="ore")
    second = reader.read(frame.copy())
    assert first and (first.evidence, first.metres, first.x, first.y) == ("ore_label", 6, 900, 510)
    assert check_pair(first, second) == second
    assert reader(frame, "belt") is None
    frame[548:576, 860:940] = 50
    assert reader(frame).metres is None
    assert check_pair(first, reader(frame)) is None


def test_zone_only_and_digging_never_give_bearing(reader):
    for dig, evidence in ((False, "ore_zone"), (True, "digging")):
        frame = _occluded(_frame(dig=dig), 670, 525, pin=dig)
        first = reader(frame)
        assert first and first.evidence == evidence and first.metres is None
        assert check_pair(first, reader(frame.copy())) is None
    assert reader(_occluded(_frame(), 670, 525, glow=False)) is None
    assert reader(_occluded(_frame("belt"), 670, 525)) is None


def test_full_active_pin_takes_priority_over_nearby_ore(reader):
    frame = _occluded(_frame(), 700, 600, pin=False)
    obs = reader(_draw_pin(frame, 1050, 610, "8"))
    assert obs and (obs.kind, obs.evidence, obs.x, obs.y, obs.metres) == (
        "ore",
        "pin",
        1050,
        610,
        8,
    )


def test_compressed_conveyor_requires_unique_target(reader):
    frame = _draw_pin(_frame("belt"), 970, 523, "14", (111, 52, 245))
    obs = reader(frame, "belt")
    assert obs and obs.evidence == "compressed_pin" and obs.metres == 14
    assert check_pair(obs, reader(frame.copy())) is not None
    assert reader(frame, "ore") is None
    _draw_pin(frame, 640, 523, "8", (111, 52, 245))
    assert reader(frame) is None


def test_pair_rejects_mismatches_and_edge_anchors(reader):
    frame = _draw_pin(_frame("belt"), 1853, 979, "14")
    edge = reader(frame)
    assert edge and edge.clipped and edge.metres == 14
    assert check_pair(edge, reader(frame.copy())) is None
    ref = Target("ore", 900, 550, 7, 0.99, 0.97, False, "pin")
    assert check_pair(ref, None) is None
    assert check_pair(ref, ref) is None
    for changes in (
        {"x": 907},
        {"kind": "belt"},
        {"digit_score": 0.92},
        {"metres": 8},
        {"metres": True},
        {"score": 0.85},
        {"clipped": True},
        {"evidence": "digging"},
    ):
        assert check_pair(ref, replace(ref, **changes)) is None


def test_masked_hud_and_bad_inputs_are_rejected(reader, tmp_path):
    frame = _draw_pin(_frame(), 1060, 620, "12")
    assert reader(frame)
    for y, x in ((270, 1480), (308, 1480), (550, 80)):
        masked = frame.copy()
        masked[y : y + 90, x : x + 240] = 0
        assert reader(masked) is None
    assert reader(frame, "unknown") is None
    assert reader(None) is None
    assert reader(frame[::2, ::2]) is None
    assert reader(frame.astype(np.int8)) is None
    bad = tmp_path / "empty.npz"
    np.savez(bad, unrelated=np.zeros(1))
    with pytest.raises(ValueError, match="Incomplete"):
        MineTargetReader.load(bad, MarkerReader.calibrate(_samples()))


def test_mixed_colour_pins_and_duplicate_labels_are_ambiguous(reader):
    frame = _draw_pin(_frame("belt"), 600, 518, "8")
    _draw_pin(frame, 940, 570, "6", (111, 52, 245))
    assert reader(frame) is None
    ore = _occluded(_occluded(_frame(), 670, 500), 1160, 520)
    assert reader(ore) is None


def _texture(seed):
    frame = np.full((1080, 1920, 3), 50, np.uint8)
    noise = np.random.default_rng(seed).integers(0, 255, (356, 1100, 1), dtype=np.uint8)
    frame[270:626, 280:1380] = noise
    return frame


def test_repeated_view_ignores_hud_and_avatar_but_needs_spread(tmp_path):
    ref = _texture(11)
    path = tmp_path / "view.npz"
    BeltSceneReader.calibrate(ref).save(path)
    scene = BeltSceneReader.load(path)
    first = scene(ref)
    assert first and first.inliers >= 22
    shifted = np.roll(ref, 8, axis=1)
    shifted[:261] = 0
    shifted[380:, 780:1110] = 110
    second = scene(shifted)
    assert second and check_scene_pair(first, second) == second
    assert check_scene_pair(first, first) is None
    assert check_scene_pair(first, None) is None
    assert check_scene_pair(first, replace(second, scale=0.82)) is None
    assert check_scene_pair(first, replace(second, shift_px=(90, 10))) is None
    assert scene(_texture(12)) is None
    isolated = _texture(13)
    isolated[300:412, 300:450] = ref[300:412, 300:450]
    assert scene(isolated) is None
    assert scene(ref[::2]) is None
    with pytest.raises(ValueError, match="Invalid"):
        BeltSceneReader.calibrate(np.zeros_like(ref))

import numpy as np
import pytest

from scripts.pilot.black_russia_posts import Upright, Warnings, edges, profile


def pole(center, width):
    im = np.full((1080, 1920, 3), 200, np.uint8)
    im[:500, center - width // 2 : center + width // 2] = 70
    return edges(profile(im))


def test_detect_and_warn_only_with_increasing_apparent_size():
    w = Warnings()
    codes = []
    for i, (center, width) in enumerate([(704, 20), (724, 23), (740, 28), (753, 34), (772, 42)]):
        items = pole(center, width)
        assert any(abs(v.center - center) < 3 and abs(v.width - width) < 4 for v in items)
        codes.append(w.step(i * 220, items))
    assert codes[0] == 0 and 1 in codes and codes[-1] == 2


def test_passing_at_side_or_missed_view_is_not_a_confirmed_threat():
    w = Warnings()
    for i, c in enumerate([1060, 1110, 1160, 1207, 1265]):
        assert w.step(i * 300, pole(c, 20 + i * 7)) == 0
    assert w.step(1700, [Upright(950, 39, 13)]) < 2
    assert w.step(2800, [Upright(960, 70, 13)]) == 0
    assert w.step(3000, []) == 0


def test_extra_pair_cannot_borrow_the_history_of_a_static_column():
    static = [
        Upright(799.5, 39, 10),
        Upright(812.5, 13, 10),
        Upright(868, 10, 12),
        Upright(897, 24, 9),
    ]
    w = Warnings()
    assert w.step(0, static) == w.step(180, static) == 0
    assert w.step(360, [Upright(886, 46, 9), *static, Upright(1176, 28, 8)]) == 0
    assert w.step(540, [*static, Upright(890, 51, 9)]) < 2
    assert w.step(720, [Upright(900, 59, 9), *static]) == 2


def test_sampling_bounds_exclude_hud():
    frame = np.zeros((1080, 1920, 3), np.uint8)
    frame[:265] = 255
    frame[430:] = 255
    assert not profile(frame).any()
    assert edges(profile(frame)) == []
    with pytest.raises(ValueError):
        edges(np.full((3, 1280), 255, np.uint8))
    with pytest.raises(ValueError):
        profile(frame[:720])

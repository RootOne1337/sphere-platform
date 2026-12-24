import cv2
import numpy as np

from scripts.pilot.black_russia_health import arc_fraction, bed_ready, confirm_pair


def hud(pct):
    img = np.zeros((1080, 1920, 3), np.uint8)
    cv2.ellipse(img, (160, 160), (127, 127), 0, 136, 136 + round(60 * pct), (73, 71, 249), 5)
    return img


def test_recognize_contiguous_health_without_guessing_an_absent_or_damaged_hud():
    assert abs(arc_fraction(hud(0.50)) - 0.5) < 0.055
    assert arc_fraction(hud(1)) == 1
    assert not arc_fraction(np.zeros((1080, 1920, 3), np.uint8))
    assert arc_fraction(np.zeros((234, 234), np.uint8)) is None
    a = hud(1)
    a[156:167, :75] = 0
    assert arc_fraction(a) is None


def test_no_repeat_on_discharge_even_when_interaction_icon_returns():
    rng = np.random.default_rng(42)
    hand = rng.integers(10, 250, (71, 68), dtype=np.uint8)
    word = rng.integers(10, 250, (34, 454), dtype=np.uint8)
    a = hud(0.25)
    b = hud(1)
    for pic in (a, b):
        pic[915:986, 1377:1445] = hand[:, :, None]
        assert not bed_ready(pic, word, hand)
        pic[426:460, 635:1089] = word[:, :, None]
    assert confirm_pair(a, a, 0.19, word, hand)
    assert not confirm_pair(a, b, 0.19, word, hand)
    assert not confirm_pair(a, a, 2, word, hand)
    assert not confirm_pair(a, a, 0.03, word, hand)
    assert not bed_ready(a, word, np.zeros_like(hand))

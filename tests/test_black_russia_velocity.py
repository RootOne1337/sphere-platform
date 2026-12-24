from types import SimpleNamespace

import numpy as np
import pytest

from scripts.pilot.black_russia_velocity import Contrast, Evidence, assist


def examples():
    gen = np.random.default_rng(42)
    for i in range(39):
        patch = np.full((40, 80), 74, np.uint8)
        patch[10:31, 23:57] = (
            np.repeat(np.repeat(gen.integers(0, 2, (7, 17), dtype=np.uint8), 3, 0), 2, 1) * 128 + 74
        )
        yield i, patch
        yield i, patch + 7


def test_observe_contrast_and_reject_blank_stationary_or_unsupported():
    data = list(examples())
    r = Contrast(data)
    for i, a in data[::2]:
        got = r.observe(a // 3 + 149)
        if 1 <= i <= 36:
            assert got.value == i and got.score > 0.99
        else:
            assert got is None
    for bad in [
        None,
        np.ones((40, 80), np.uint8),
        np.ones((39, 80), np.uint8),
        np.ones((40, 80)),
        np.zeros((1, 1)),
    ]:
        assert r.observe(bad) is None
    assert r.observe(data[2][1] // 2 + data[4][1] // 2) is None


def test_refuse_incomplete_and_duplicate_labels():
    data = list(examples())
    for invalid in [
        data[:-1],
        data + [(True, data[-1][1])],
        [(37, None)],
        data[2:] + [(0, data[2][1])] * 2,
        [(n, np.zeros_like(k)) for n, k in data],
    ]:
        with pytest.raises(ValueError):
            Contrast(invalid)


def test_bridge_needs_recent_real_speed_and_continuity():
    rows = [dict(ms=n, v=9) for n in (100, 200, 300)]

    def read(v, score=0.91, margin=0.05):
        return SimpleNamespace(observe=lambda _: Evidence(v, score, margin))

    assert assist(read(14), None, 430, rows) == 14
    for bad in [None, read(0), read(37), read(18), read(13, 0.79), read(13, 0.9, 0.025)]:
        assert assist(bad, None, 430, rows) is None
    assert assist(read(9), None, 430, rows[:2]) is None
    for n in range(4, 12):
        rows.append(dict(ms=n * 100, v=9, meter="contrast"))
    assert assist(read(9), None, 1200, rows) is None
    assert assist(read(9), None, 980, rows[:6]) == 9
    assert assist(read(9), None, 981, rows[:6]) is None


def test_evidence_age_is_stable_across_sampling_rates():
    r = SimpleNamespace(observe=lambda _: Evidence(12, 0.91, 0.05))
    for interval in [16, 20, 113, 125]:
        rows = [dict(ms=0, v=12)]
        rows.extend(dict(ms=t, v=12, meter="contrast") for t in range(interval, 850, interval))
        assert assist(r, None, 850, rows) == 12
        assert assist(r, None, 851, rows) is None
        assert assist(r, None, 850, rows + [rows[-1]]) is None

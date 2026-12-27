import cv2
import numpy as np
import pytest

from scripts.pilot import black_russia_correlation as corr
from scripts.pilot import black_russia_localizer as loc


def sample(seed=20, size=117):
    rng = np.random.default_rng(seed)
    source = rng.integers(-65, 191, (size + 18, size + 18)).astype("f")
    values = rng.standard_normal((size, size)).astype("f")
    mask = np.float32((values > -1) & (values < 1.5))
    return source, *loc.normalized(values, mask, 0.78)


def compare(window, src, arr, mask):
    want = corr.score_map(src, src * src, arr, mask, 7.5)
    got = window.score(arr, mask, 7.5)
    assert got.dtype == want.dtype and got.shape == want.shape
    assert got.tobytes() == want.tobytes()


@pytest.mark.parametrize("size", [33, 76, 116, 117, 118])
def test_scores_rounded_before_normalization(size):
    src, arr, mask = sample(size=size)
    window = corr.ScoreWindow(src)
    compare(window, src, arr, mask)
    for k in range(10):
        _, tpl, weight = sample(k, size)
        compare(window, src, tpl, weight)
    compare(window, src, arr.T, mask.T)


@pytest.mark.parametrize("value", [-65, -1, 0, 1, 190])
def test_sparse_and_constant_floor(value):
    src, arr, mask = sample()
    src.fill(value)
    compare(corr.ScoreWindow(src), src, arr, mask)
    src[42, 42] += 1
    compare(corr.ScoreWindow(src), src, arr, mask)


def test_no_source_alias_or_global_capture():
    src, tpl, mask = sample()
    prior = src.copy()
    window = corr.ScoreWindow(src)
    src.fill(0)
    compare(window, prior, tpl, mask)
    compare(corr.ScoreWindow(src), src, tpl, mask)


def test_disabled_and_failed_backend(monkeypatch):
    src, tpl, mask = sample()
    monkeypatch.setattr(corr, "_compatible", lambda: False)
    window = corr.ScoreWindow(src)
    assert window._spectra is None
    compare(window, src, tpl, mask)
    monkeypatch.setattr(corr, "_compatible", lambda: True)

    def broken(*args, **kwargs):
        raise cv2.error("test")

    window = corr.ScoreWindow(src)
    monkeypatch.setattr(cv2, "dft", broken)
    compare(window, src, tpl, mask)
    assert window._spectra is None
    compare(corr.ScoreWindow(src), src, tpl, mask)


def test_probe_disagreement_is_sticky(monkeypatch):
    calls = []

    def bad(a, b):
        calls.append(None)
        return np.zeros((19, 19), dtype=np.float32)

    corr._compatible.cache_clear()
    monkeypatch.setattr(corr, "_correlate", bad)
    try:
        assert not corr._compatible()
        assert not corr._compatible()
        assert len(calls) == 1
    finally:
        corr._compatible.cache_clear()


def test_ref_angles_and_bounds(monkeypatch):
    grid = np.random.default_rng(16).integers(0, 256, (360, 360), dtype="u1")
    src = cv2.resize(grid[63:180, 63:180], (234, 234))
    radar = np.stack([src] * 3, axis=-1)

    def layers(roi):
        return roi[:, :, 0].astype("f"), np.ones(roi.shape[:2], dtype="f")

    proposals = [
        (0.91, 91.0, 122.0, 122.0),
        (0.90, 90.0, 121.0, 120.0),
        (0.82, 133.0, 122.0, 122.0),
        (0.80, 24.0, 80.0, 115.0),
        (0.79, -1.0, 42.0, 50.0),
    ]
    live = loc.ref(radar, grid, proposals, signal=layers)
    monkeypatch.setattr(corr, "_compatible", lambda: False)
    base = loc.ref(radar, grid, proposals, signal=layers)
    assert live.shape == base.shape == (3, 5)
    assert live.tobytes() == base.tobytes()

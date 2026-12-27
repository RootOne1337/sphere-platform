from copy import deepcopy

import pytest

from scripts.pilot.black_russia_detection_gap import withhold_after_loss


def row(t, *boxes):
    return {"ms": t, "road": "watch", "source": "fit", "objects": list(boxes)}


def sample():
    return [row(100, [0, 0.44, 906, 429, 935, 477]), row(214, [0, 0.56, 907, 433, 936, 489])]


def test_two_missing_frames_are_not_two_new_windows():
    rows = sample()
    assert withhold_after_loss(rows, 328, [])
    rows.append(row(328))
    assert withhold_after_loss(rows, 453, [])
    rows.append(row(453))
    assert not withhold_after_loss(rows, 539, [])
    assert not withhold_after_loss(rows, 651, [])


def test_second_site_and_reappearance_as_a_rider():
    rows = [row(0, [0, 0.55, 1035, 420, 1052, 466]), row(124, [0, 0.68, 1040, 421, 1061, 474])]
    assert withhold_after_loss(rows, 252, [])
    assert not withhold_after_loss(rows + [row(252)], 382, [[3, 0.24, 1039, 445, 1068, 488]])


@pytest.mark.parametrize(
    "change",
    [
        {"source": "alignment"},
        {"broad": True},
        {"road": "coast"},
        {"road": "wait"},
        {"road": "brake"},
        {"departure": {"crossing": [1]}},
        {"landmark": [3, 618, 990]},
        {"source": "fallback"},
    ],
)
@pytest.mark.parametrize("which", [0, 1])
def test_untrusted_or_already_managed_history(change, which):
    rows = sample()
    rows[which].update(change)
    assert not withhold_after_loss(rows, 328, [])


@pytest.mark.parametrize(
    "new",
    [
        [0, 0.38, 907, 433, 936, 489],
        [0, 0.60, 907, 433, 936, 494],
        [0, 0.56, 907, 440, 936, 480],
        [0, 0.56, 907, 442, 936, 489],
        [0, 0.56, 938, 433, 960, 489],
        [0, 0.56, 928, 433, 955, 489],
        [3, 0.56, 907, 433, 936, 489],
    ],
)
def test_low_score_or_no_longitudinal_growth(new):
    rows = sample()
    rows[-1]["objects"] = [new]
    assert not withhold_after_loss(rows, 328, [])


def test_no_guesses_from_truncated_or_ambiguous_frames():
    rows = sample()
    b = rows[-1]["objects"][0]
    assert not withhold_after_loss(rows, 328, [b])
    assert not withhold_after_loss(rows, 328, [[2, 0.9, 200, 301, 302, 601]] * 24)
    rows[-1]["objects"].append(b)
    assert not withhold_after_loss(rows, 328, [])
    rows[-1]["objects"] = rows[-1]["objects"][:1] + [[1, 0.4, 0, 0, 30, 30]] * 23
    assert not withhold_after_loss(rows, 328, [])
    rows = sample()
    rows[0].pop("objects")
    assert not withhold_after_loss(rows, 328, [])
    assert not withhold_after_loss(rows + [row(328)], 453, [])
    rows = sample()
    for x in rows:
        x["objects"][0][0] = 3
    assert not withhold_after_loss(rows, 328, [])


@pytest.mark.parametrize("now", [154, 214, 285, 399, 449])
def test_frame_interval_limits(now):
    assert not withhold_after_loss(sample(), now, [])


def test_window_fully_expires_and_is_pure():
    rows = sample() + [row(359)]
    before = deepcopy(rows)
    assert withhold_after_loss(rows, 499, [])
    assert not withhold_after_loss(rows, 500, [])
    assert rows == before

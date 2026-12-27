from types import SimpleNamespace

import pytest

from scripts.pilot.black_russia_radar import Uncertain
from scripts.pilot.black_russia_yard_start import Slot, Yard

a = Slot(10, (0.0, 0.0), 30.0, 32.0)
b = Slot(11, (0.0, 4.0), 30.0, 32.0)
c = Slot(12, (39.0, 0.0), -48.0, -45.5)
catalog = Yard((a, b, c), (10, 12))


def pose(slot=a, **kw):
    values = dict(
        xy=slot.xy, arrow=slot.heading - 90.0, yaw=slot.yaw, luma=0.725, detail=0.89, broad=False
    )
    return SimpleNamespace(**(values | kw))


def test_opposite_row_does_not_depend_on_first_hypothesis():
    seen = []

    def fit(_, __, xy, yaw):
        seen.append(xy)
        if xy == a.xy:
            raise Uncertain("weak_acquisition")
        return pose(c)

    def fail():
        pytest.fail("unnecessary search")

    p = catalog.locate(None, None, cold=fail, fit=fit)
    assert seen == [a.xy, c.xy] and catalog.choose(p) == 12
    assert catalog.verify(p, pose(c), 12).xy == c.xy


def test_full_search_must_land_in_a_surveyed_slot():
    def miss(*a):
        raise Uncertain("low_align")

    assert catalog.choose(catalog.locate(None, None, cold=lambda: pose(b), fit=miss)) == 11
    with pytest.raises(Uncertain, match="unseen_slot"):
        catalog.locate(None, None, cold=lambda: pose(xy=(9, 1)), fit=miss)


def test_conflicting_matches_are_not_broken_by_confidence():
    def both(_, __, xy, yaw):
        return pose(c, luma=0.96) if xy == c.xy else pose(b)

    with pytest.raises(Uncertain, match="conflicting_slots"):
        catalog.locate(None, None, fit=both)


@pytest.mark.parametrize(
    "bad",
    [
        dict(xy=(0.40, 0)),
        dict(xy=(float("nan"), 0)),
        dict(arrow=-57),
        dict(yaw=35.1),
        dict(luma=0.64),
        dict(detail=0.6),
        dict(broad=True),
        dict(yaw=float("nan")),
    ],
)
def test_bad_repeat_is_not_a_launch(bad):
    with pytest.raises(Uncertain):
        catalog.verify(pose(), pose(**bad), 10)


def test_drift_between_good_observations():
    with pytest.raises(Uncertain, match="slot_changed"):
        catalog.verify(pose(xy=(-0.30, 0)), pose(xy=(0.32, 0)), 10)
    with pytest.raises(Uncertain, match="slot_changed"):
        catalog.verify(pose(), pose(b), 10)


def test_smallest_angle_and_bad_seeds():
    west = Slot(19, (2.0, 2.0), 179.2, -178.4)
    assert Yard((west,), (19,)).choose(pose(west, arrow=-269)) == 19
    with pytest.raises(Uncertain, match="uncovered_slot"):
        Yard((a, b, c), (10,))
    with pytest.raises(Uncertain, match="invalid_yard"):
        Yard((a, a), (10,))
    with pytest.raises(Uncertain):
        Slot(13, (0, 0), 30.0, 40.0)

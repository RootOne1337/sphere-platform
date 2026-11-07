from types import SimpleNamespace

import numpy as np
import pytest

from scripts.pilot.route_causal_retrieval import (
    CausalReferenceLocalizer,
    MeasuredArcReferenceLocalizer,
)


def shortlist(*, start_mode="recognized_route", has_localized=False, age=None):
    previous = None if age is None else (None, None, 3.2, 10 - age)
    tracker = SimpleNamespace(
        np=np, previous=previous, confirmations=3 if previous else 0, last_received=10,
        reference_times=np.arange(8) * .25, cumulative=np.arange(8),
        start_mode=start_mode, _has_localized=has_localized,
    )
    scores = np.array([10, 9, 8, 7, 6, 0, 1, 2])
    return CausalReferenceLocalizer._shortlist(tracker, scores)


def test_recent_pose_reserves_two_local_checks_and_keeps_best_global():
    assert shortlist(age=.15) == ([5, 4, 3], "recent_pose")


def test_explicit_start_reserves_one_check_only_before_first_localization():
    assert shortlist(start_mode="beginning") == ([5, 6, 1], "explicit_start")
    assert shortlist(start_mode="beginning", has_localized=True, age=.51) == ([5, 6, 7], "global")
    assert shortlist() == ([5, 6, 7], "global")


def measured_shortlist(anchors, *, now=10.0, speed=12.0):
    tracker = SimpleNamespace(np=np, anchors=anchors, last_received=now, cumulative=np.arange(8),
                              reference_speeds=np.full(7, speed))
    return MeasuredArcReferenceLocalizer._shortlist(tracker, np.array([10, 9, 8, 7, 6, 0, 1, 2]))


def test_measured_arc_search_keeps_global_leader_and_two_distinct_local_references():
    anchors = [(9.80, 2.5, "old"), (9.90, 3.5, "recent")]
    assert measured_shortlist(anchors, now=9.99) == ([5, 4, 3], "measured_arc")


@pytest.mark.parametrize("anchors,now,speed", [
    ([], 10.0, 12.0),
    ([(9.90, 3.5, "recent")], 10.0, 12.0),
    ([(9.80, 2.5, "old"), (9.90, 3.5, "recent")], 10.11, 12.0),
    ([(9.80, 2.5, "old"), (9.90, 3.5, "recent")], 10.0, 3.0),
    ([(9.50, 2.5, "old"), (9.90, 3.5, "recent")], 10.0, 12.0),
])
def test_measured_arc_search_returns_to_global_without_a_recent_plausible_prior(anchors, now, speed):
    assert measured_shortlist(anchors, now=now, speed=speed) == ([5, 6, 7], "global")

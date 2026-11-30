"""Physical constraints for a pedestrian leaving the pavement and returning to it."""

from types import SimpleNamespace

import numpy as np
import pytest

from scripts.pilot.world_map_lab import walk_roadside as planner
from scripts.pilot.world_map_lab.serve_world_navmesh import separate_walk_components


@pytest.mark.parametrize(
    ("start_label", "end_label", "expected"),
    [
        (0, 7, {"reason": "different_walk_components", "start": 0, "end": 7}),
        (7, 7, None),
        (None, 7, None),
        (7, None, None),
    ],
)
def test_walk_disconnection_requires_both_endpoint_labels(start_label, end_label, expected):
    start, end = (6, 4, 0), (6, 4, 4)
    nav = SimpleNamespace(labels=object(), component={start: start_label, end: end_label}.get)
    assert separate_walk_components(nav, start, end) == expected


def test_unindexed_walk_mesh_continues_to_geometric_search():
    nav = SimpleNamespace(labels=None)
    assert separate_walk_components(nav, (6, 4, 0), (6, 4, 4)) is None


def road():
    return planner.RoadEdges(
        np.array(
            [
                [[-40, -6, 0], [40, -6, 0], [40, 0, 0]],
                [[-40, -6, 0], [40, 0, 0], [-40, 0, 0]],
            ],
            dtype=float,
        )
    )


def surface(wet=False, obstruction=False):
    def measure(start, end, *, samples):
        profile = []
        blocked = False
        for x, y, z in np.linspace(start, end, samples):
            blocked |= obstruction and 3 < x < 4 and y > 1.7
            profile.append(
                dict(
                    floor=0,
                    referenceZ=z,
                    water=0 if wet and 3 < x < 4 else None,
                    footpath=0 if x <= 0 or x >= 8 else None,
                    road=0 if -6 <= y <= 0 else None,
                )
            )
        return dict(
            profile=profile, bodyIntersections=int(blocked), blockedFrom=0 if blocked else None
        )

    return SimpleNamespace(_measure=measure)


@pytest.fixture
def movement(monkeypatch):
    def move(nav, current, xy, mode):
        return {"position": [*xy, 0]}

    monkeypatch.setattr(planner, "movement_step", move)


def test_nearest_edge_respects_storey():
    edges = road()
    assert edges.distance([1, -2, 0]) == 0
    assert edges.distance([1, 1.4, 0]) == pytest.approx(1.4)
    assert np.isinf(edges.distance([1, -2, 4]))


def test_shoulder_rejoins_pavement(movement):
    path = [[-1, 1.4, 0], [9, 1.4, 0]]
    result, fault = planner.verify(surface(), None, path, road())
    assert fault is None
    assert len(result["shoulders"]) == 1
    section = result["shoulders"][0]
    assert 0 < section["entry"][0] < 0.2 and 7.8 < section["exit"][0] < 8
    assert result["crossings"] == []


@pytest.mark.parametrize(
    ("options", "start", "end", "expected"),
    [
        ({"wet": True}, [-1, 1.4, 0], [9, 1.4, 0], "missing_dry_floor"),
        ({"obstruction": True}, [-1, 1.4, 0], [9, 1.4, 0], "no_shoulder_width"),
        ({}, [-1, 8, 0], [9, 8, 0], "no_continuous_shoulder"),
        ({}, [-1, 0.2, 0], [9, 0.2, 0], "too_close_to_lane"),
        ({}, [-1, -3, 0], [9, -3, 0], "unverified_crossing"),
        ({}, [-1, 1.4, 0], [6, 1.4, 0], "no_pavement_landing"),
    ],
)
def test_rejects_unverified_detours(movement, options, start, end, expected):
    result, fault = planner.verify(surface(**options), None, [start, end], road())
    assert result is None and fault[0] == expected


def test_body_cannot_teleport_past_collision(monkeypatch):
    monkeypatch.setattr(planner, "movement_step", lambda nav, pos, target, mode: {"position": pos})
    result, fault = planner.verify(surface(), None, [[-1, 1.4, 0], [9, 1.4, 0]], road())
    assert result is None and fault[0] == "body_blocked"


def test_straight_spans_require_connected_ground_across_the_road():
    field = planner.WalkField.__new__(planner.WalkField)
    field.spacing = 0.5
    field.foot = np.ones((12, 18), bool)
    field.foot[:, 4:12] = False
    field.road = ~field.foot
    field.z = np.zeros(field.foot.shape)
    good = field.crossing_spans(field.foot)
    assert any(list(row) == [6, 3, 6, 12] for row in good)
    field.z[:, 7:9] = 5
    assert not len(field.crossing_spans(field.foot))

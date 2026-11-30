import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from scripts.pilot.world_map_lab.pedestrian_surface import FootSurface
from scripts.pilot.world_map_lab.source_pavement_support import (
    MeshSupportedFootSurface,
    PlannerSupportedFootSurface,
    supported_height,
)


class MaterialSupportTest(unittest.TestCase):
    row = dict(referenceZ=11.184, floor=None, road=None, paving=None, footpath=11.167, water=None)

    def test_height_agreement(self):
        self.assertEqual(supported_height(self.row, [11.184]), 11.184)

    def test_voxel_curb_requires_physical_bracket(self):
        row = dict(self.row, referenceZ=11.25, footpath=11.096)
        self.assertIsNone(supported_height(row, [11.25]))
        self.assertEqual(supported_height(row, [11.25], bracketed=True), 11.096)
        self.assertIsNone(supported_height(dict(row, footpath=10.8), [11.25], bracketed=True))

    def test_rejected_geometries(self):
        for change, levels in (
            ({}, []),
            ({}, [11.18, 13]),
            ({}, [13.2]),
            ({"footpath": None}, [11.184]),
            ({"footpath": 10.8}, [11.184]),
            ({"road": 11.17}, [11.184]),
            ({"water": 11.17}, [11.184]),
            ({"floor": 10.3}, [11.184]),
        ):
            with self.subTest(change=change, levels=levels):
                self.assertIsNone(supported_height(dict(self.row, **change), levels))

    def test_blockage_preserves_raw_sample(self):
        obj = object.__new__(MeshSupportedFootSurface)
        raw = dict(bodyIntersections=1, profile=[self.row])
        with patch(
            "scripts.pilot.world_map_lab.source_pavement_support.FootSurface._measure",
            return_value=raw,
        ):
            self.assertIs(obj._measure([0, 0, 11.18], [0, 0, 11.18]), raw)

    def test_controller_requires_planner_support_for_an_overlay_without_generic_floor(self):
        obj = object.__new__(PlannerSupportedFootSurface)
        levels = Mock(side_effect=[[11.875], [], OSError("planner unavailable")])
        obj.road = SimpleNamespace(levels=levels, walk_meta={"heightStep": .125})
        point = [-319.778, 499.844, 11.875]
        sample = dict(self.row, referenceZ=11.875, footpath=11.684)
        raw = dict(bodyIntersections=0, profile=[sample])
        with patch.object(FootSurface, "_measure", return_value=raw):
            self.assertEqual(obj._measure(point, point)["profile"][0]["floor"], 11.684)
            self.assertIsNone(obj._measure(point, point)["profile"][0]["floor"])
            self.assertIs(obj._measure(point, point), raw)
        levels.assert_called_with(*point[:2], mode="walk", surface="pavement")


if __name__ == "__main__":
    unittest.main()

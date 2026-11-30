from types import SimpleNamespace

import numpy as np

from scripts.pilot.world_map_lab.survey_clearance import measure
from scripts.pilot.world_map_lab.walk_geometry_index import WalkGeometryIndex


def test_local_index_preserves_surface_height_water_and_body_hits():
    floor = [[0, 0, 0], [25, 0, 0], [0, 25, 0]]
    wall = [[5, 0, 0], [5, 12, 0], [5, 0, 4]]
    tris = np.asarray([floor, floor, wall, floor], dtype="<f4")
    tris[3, :, 2] = -.2
    surface = SimpleNamespace(data=tris, index={(0, 0): list(range(4))},
                              chunks=[(i*36, 1, kind, tri[:, 2].min(), tri[:, 2].max())
                                      for i, (kind, tri) in enumerate(zip((0, 5, 1, 2), tris))],
                              origin=(0, 25))
    index = WalkGeometryIndex(surface)
    for a,b in (([2, 3, 0], [2, 3, 0]), ([4, 4, 0], [7, 4, 0]),
                ([12, 2, 0], [12, 2, 2]), ([25, 25, 0], [26, 26, 0])):
        expected = measure(dict(a=a, b=b, samples=7, mode="walk"),
                           surface.data, surface.index, surface.chunks, surface.origin)
        assert index.walk(a,b,7) == expected

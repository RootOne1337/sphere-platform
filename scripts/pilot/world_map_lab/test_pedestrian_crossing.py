import numpy as np

from scripts.pilot.world_map_lab.pedestrian_crossing import (
    crossing_target,
    surface_kind,
    transverse_exit,
    verified_crossings,
)


def test_small_paving_seam_requires_dry_level_support_on_both_sides():
    path = np.array([[-1., 0., 0.], [1., 0., 0.]])

    def measure(a, b, *, samples, width=.06, missing_floor=False, water=False):
        profile = []
        for x, _, z in np.linspace(a, b, samples):
            seam = abs(x) < width
            profile.append(dict(
                referenceZ=z, floor=None if seam and missing_floor else 0.,
                road=None, paving=0. if not seam or missing_floor else None,
                water=0. if seam and water else None,
            ))
        return dict(profile=profile, bodyIntersections=0)

    assert surface_kind({"floor": None, "paving": 0.}) is None
    assert verified_crossings(path, measure) == []
    assert verified_crossings(path, lambda a, b, **kw: measure(a, b, **kw, missing_floor=True)) == []
    assert verified_crossings(path, lambda a, b, **kw: measure(a, b, **kw, width=.1)) == []
    assert verified_crossings(
        path, lambda a, b, **kw: measure(a, b, **kw, width=.1, missing_floor=True)
    ) is None
    assert verified_crossings(path, lambda a, b, **kw: measure(a, b, **kw, width=.14)) is None
    assert verified_crossings(path, lambda a, b, **kw: measure(a, b, **kw, water=True)) is None


def test_route_rejects_unclassified_strip_that_fits_between_coarse_samples():
    path = np.array([[0.0, 0.0, 0.0], [2.0, 0.0, 0.0]])

    def measure(a, b, *, samples):
        rows = [
            dict(referenceZ=z, floor=0., water=None, road=None,
                 paving=None if 0.06 < x < 0.29 else 0.)
            for x, _, z in np.linspace(a, b, samples)
        ]
        return dict(profile=rows, bodyIntersections=0)

    assert verified_crossings(path, measure, spacing=.35) == []
    assert verified_crossings(path, measure) is None


def street(a, b, *, samples, wall=False, gap=False):
    profile = []
    for x, y, z in np.linspace(a, b, samples):
        road = abs(x) < 4 and abs(y) < 35
        pavement = (4 <= abs(x) <= 8 or abs(y) >= 35) and not (gap and y > 0)
        profile.append(
            dict(
                floor=0,
                referenceZ=z,
                water=None,
                road=0 if road else None,
                paving=0 if pavement else None,
            )
        )
    return dict(profile=profile, bodyIntersections=int(wall))


def test_transverse_crossing_and_pavement_only():
    path = np.array([[-6, 0, 0], [0, 0, 0], [6, 0, 0]])
    crossing = verified_crossings(path, street)
    assert crossing and len(crossing) == 1
    assert crossing[0]["entry"][0] <= -4 and crossing[0]["exit"][0] >= 4
    assert crossing[0]["path"][0] == crossing[0]["entry"]
    assert crossing[0]["path"][-1] == crossing[0]["exit"]
    assert verified_crossings(np.array([[-6, 0, 0], [-6, 4, 0]]), street) == []


def test_reject_longitudinal_travel_a_diagonal_wall_and_unmarked_exit():
    assert verified_crossings(np.array([[0, -37, 0], [0, 37, 0]]), street) is None
    assert verified_crossings(np.array([[-5, -10, 0], [5, 10, 0]]), street) is None
    assert verified_crossings(np.array([[-5, 0, 0], [0, 0, 0]]), street) is None
    road = np.array([[-6, -1, 0], [6, 1, 0]])
    assert verified_crossings(road, lambda a, b, **kw: street(a, b, wall=True, **kw)) is None
    assert verified_crossings(road, lambda a, b, **kw: street(a, b, gap=True, **kw)) is None


def test_crossing_command_stays_between_verified_curbs():
    entry, exit = [-4.1, 0, 0], [4.1, 0, 0]
    assert np.allclose(crossing_target([-4.4, 0, 0], entry, exit, street), exit)
    assert np.allclose(crossing_target([0, 0.28, 0], entry, exit, street), exit)
    assert crossing_target([0, 1.1, 0], entry, exit, street) is None
    assert crossing_target([5, 0, 0], entry, exit, street) is None
    assert (
        crossing_target([0, 0, 0], entry, exit, lambda a, b, **kw: street(a, b, wall=True, **kw))
        is None
    )


def test_short_exit_when_already_in_traffic_lane():
    start, curb = [0, 0, 0], [4.5, 0, 0]
    oncoming = [0, 4.5, 0]
    assert transverse_exit(start, curb, street(start, curb, samples=17)["profile"], street)
    assert not transverse_exit(start, oncoming, street(start, oncoming, samples=17)["profile"], street)
    assert not transverse_exit(curb, start, street(curb, start, samples=17)["profile"], street)


def test_one_step_egress_at_a_corner_still_requires_dry_support_and_exit_angle():
    def corner(a, b, *, samples):
        rows = []
        for x, y, z in np.linspace(a, b, samples):
            road = -5 < x < .6 and -20 < y < 1.3
            rows.append(dict(referenceZ=z, floor=0, water=None, road=0 if road else None,
                             paving=None if road else 0))
        return dict(profile=rows, bodyIntersections=0)

    start, edge = [0, 0, 0], [1, 0, 0]
    profile = corner(start, edge, samples=17)["profile"]
    assert transverse_exit(start, edge, profile, corner)
    profile[4]["water"] = 0
    assert not transverse_exit(start, edge, profile, corner)
    far_edge = [1.4, 0, 0]
    assert not transverse_exit(start, far_edge, corner(start, far_edge, samples=17)["profile"], corner)


def test_short_egress_resolves_a_curb_smaller_than_the_sample_spacing():
    def curb(a, b, *, samples):
        profile = [
            dict(referenceZ=z, floor=0, water=None, road=0 if road else None,
                 paving=None if road else 0)
            for x, y, z in np.linspace(a, b, samples)
            for road in [x < .28 and y < .18]
        ]
        return dict(profile=profile, bodyIntersections=0)

    start = [0, 0, 0]
    near, tangential = [.65, 0, 0], [.35, -.95, 0]
    assert transverse_exit(start, near, curb(start, near, samples=17)["profile"], curb)
    assert not transverse_exit(start, tangential, curb(start, tangential, samples=17)["profile"], curb)


def test_short_exit_accepts_only_a_narrow_solid_curb_gap():
    start, curb = [0, 0, 0], [5, 0, 0]
    row = street(start, curb, samples=17)
    profile = row["profile"]
    for sample in profile[13:15]:
        sample["paving"] = None
    assert transverse_exit(start, curb, profile, street)
    profile[13]["water"] = 0
    assert not transverse_exit(start, curb, profile, street)
    profile[13]["water"] = None
    profile[12]["road"] = None
    assert not transverse_exit(start, curb, profile, street)
    profile[12]["road"] = 0
    profile[6]["road"] = None
    assert not transverse_exit(start, curb, profile, street)


def test_driveway_ends_before_a_continuous_street():
    def driveway(a, b, *, samples):
        result = street(a, b, samples=samples)
        for point, row in zip(np.linspace(a, b, samples), result["profile"]):
            if point[1] > 6:
                row["road"] = None
        return result

    path = np.array([[-6, 0, 0], [0, 0, 0], [6, 0, 0]])
    assert verified_crossings(path, driveway) is None

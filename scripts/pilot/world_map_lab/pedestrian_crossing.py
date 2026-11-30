"""Check short, transverse crossings against the original road and pavement geometry."""

import math

import numpy as np

from scripts.pilot.world_map_lab.pedestrian_clearance import continuous_floor


ROUTE_SAMPLE_STEP = 0.12


def on_verified_samples(point, strips):
    """Same 3-D tolerance when planning a route and when following it."""
    return any(len(line) and np.any(np.linalg.norm(np.asarray(line) - point, axis=1) <= .56)
               for line in strips)


def surface_kind(point):
    floor = point.get("floor")
    if floor is None:
        return None

    def overlaps(kind):
        value = point.get(kind)
        return value is not None and abs(value - floor) < 0.40

    if overlaps("footpath") or overlaps("paving"):
        return "pavement"
    if overlaps("road"):
        return "road"
    return None


def walk_surface_profile(start, end, measure, *, samples):
    """Resolve narrow seams only between two supported pieces of pavement."""
    result = measure(start, end, samples=samples)
    profile = result["profile"]
    if result["bodyIntersections"] or not profile:
        return result
    if continuous_floor(result) and all(surface_kind(row) is not None for row in profile):
        return result
    span = math.dist(start[:2], end[:2])
    if span < .001:
        return result
    direction = (np.asarray(end) - start) / span
    updated = list(profile)
    for i, (point, row) in enumerate(zip(np.linspace(start, end, len(profile)), profile)):
        if continuous_floor({"profile": [row]}) and surface_kind(row) is not None:
            continue
        repaired = pavement_seam(point, direction, row, measure)
        if repaired is None:
            return result
        updated[i] = repaired
    return dict(result, profile=updated)


def pavement_seam(point, direction, row, measure):
    # Allow an 18 cm seam in physical support or a 22 cm seam in its marking.
    offsets = .2 * direction
    patch = measure(point - offsets, point + offsets, samples=41)
    if patch["bodyIntersections"]:
        return None
    profile = patch["profile"]
    if len(profile) != 41:
        return None

    def dry_paving(index):
        sample = profile[index]
        return continuous_floor({"profile": [sample]}) and surface_kind(sample) == "pavement"

    left = next((i for i in range(19, -1, -1) if dry_paving(i)), None)
    right = next((i for i in range(21, 41) if dry_paving(i)), None)
    if left is None or right is None or right - left > 22:
        return None
    a, b = profile[left]["floor"], profile[right]["floor"]
    if abs(a - b) > .15:
        return None
    section = profile[left:right + 1]
    if right - left > 18:
        if not continuous_floor({"profile": section}):
            return None
        heights = [sample["floor"] for sample in section]
        if max(heights) - min(heights) > .08:
            return None
    if any(
        (sample["water"] is not None and sample["water"] >= min(a, b) - .05)
        or (sample["floor"] is not None and abs(sample["floor"] - sample["referenceZ"]) >= .40)
        or surface_kind(sample) == "road"
        for sample in section
    ):
        return None
    height = (a * (right - 20) + b * (20 - left)) / (right - left)
    floor = row["floor"]
    if floor is None:
        if not any(
            row.get(kind) is not None and abs(row[kind] - height) < .15
            for kind in ("paving", "footpath")
        ):
            return None
        floor = height
    if abs(floor - height) >= .15:
        return None
    return dict(row, floor=floor, footpath=height)


def road_width(profile, spacing):
    """Measure the marked road on both sides of the centre of a cross-section."""
    center = len(profile) // 2
    road = [q["road"] is not None and abs(q["road"] - q["referenceZ"]) < 0.65 for q in profile]
    if not road[center]:
        return 0.0, 0.0
    left = right = center
    while left > 0 and road[left - 1]:
        left -= 1
    while right + 1 < len(road) and road[right + 1]:
        right += 1
    return (center - left + 0.5) * spacing, (right - center + 0.5) * spacing


def transverse(crossing, measure, width_limit=22):
    offsets = np.diff(crossing, axis=0)
    length = np.linalg.norm(offsets[:, :2], axis=1).sum()
    a, b = crossing[0], crossing[-1]
    span = np.linalg.norm((b - a)[:2])
    if not 0.7 <= span <= width_limit or length > span * 1.2:
        return False
    middle = (a + b) / 2
    direction = (b - a)[:2] / span
    side = np.array([-direction[1], direction[0]])
    # The road must extend appreciably farther along its own axis. This rejects
    # following a lane and ambiguous diagonals through broad intersections.
    widths = []
    for degrees in (0, -45, 45):
        angle = math.radians(degrees)
        axis = math.cos(angle) * direction + math.sin(angle) * side
        distance = 1.6 * span
        offset = np.r_[axis * distance, 0.0]
        profile = measure(middle - offset, middle + offset, samples=49)["profile"]
        widths.append(sum(road_width(profile, distance / 24)))
    along_offset = np.r_[side * max(20.0, 1.6 * span), 0.0]
    along_profile = measure(middle - along_offset, middle + along_offset, samples=49)["profile"]
    along_widths = road_width(along_profile, np.linalg.norm(along_offset) / 24)
    across, oblique_left, oblique_right = widths
    return (
        0.55 * span <= across <= 1.25 * span
        and min(along_widths) >= max(11.0, 0.72 * across)
        and min(oblique_left, oblique_right) >= 0.85 * across
    )


def transverse_exit(start, end, profile, measure):
    """An already exposed pedestrian can leave the road by its nearby edge."""
    start, end = np.asarray(start, dtype=float), np.asarray(end, dtype=float)
    direction = (end - start)[:2]
    length = np.linalg.norm(direction)
    if not 0.5 <= length <= 5.0:
        return False
    kinds = list(map(surface_kind, profile))
    if len(kinds) < 2 or kinds[0] != "road" or kinds[-1] != "pavement":
        return False
    first_pavement = kinds.index("pavement")
    if any(kind != "pavement" for kind in kinds[first_pavement:]):
        return False
    last_road = len(kinds) - kinds[::-1].index("road") - 1
    if last_road >= first_pavement or any(kind != "road" for kind in kinds[:last_road + 1]):
        return False
    if last_road + 1 < first_pavement:
        # Texture classifications can miss a narrow curb. Bound the entire
        # gap between classified samples and require continuous solid ground.
        gap_bound = length * (first_pavement - last_road) / (len(kinds) - 1)
        if gap_bound > 0.95 or not continuous_floor({"profile": profile}):
            return False

    direction /= length
    side = np.array([-direction[1], direction[0]])

    def extents(axis, metres):
        offset = np.r_[axis * metres, 0.0]
        section = measure(start - offset, start + offset, samples=49)["profile"]
        return road_width(section, metres / 24)

    along = extents(side, 20.0)
    oblique = [extents((direction + sign * side) / math.sqrt(2), 8.0)[1] for sign in (-1, 1)]
    exit_distance = length * first_pavement / (len(kinds) - 1)
    if min(along) >= 7.0 and min(oblique) >= 0.9 * exit_distance:
        return True
    # A corner breaks the longitudinal street profile. A one-step exit still
    # has evidence of an edge if both oblique directions remain on the road longer.
    if (
        length <= 1.25
        and min(oblique) >= max(0.5, 1.12 * exit_distance)
        and continuous_floor({"profile": profile})
    ):
        return True
    if length > 1.25 or exit_distance > .45 or not continuous_floor({"profile": profile}):
        return False
    # At the curb the 33 cm cross-section grid can miss most of the road under
    # the pedestrian. Check the local edge at 2.5 cm spacing and leave towards
    # the near edge only when neither adjacent heading exits appreciably sooner.
    for sign in (-1, 1):
        axis = np.r_[(direction + sign * side) / math.sqrt(2), 0.]
        scan = measure(start, start + axis, samples=41)
        for i, point in enumerate(scan["profile"]):
            if surface_kind(point) == "pavement":
                if i * .025 + .075 < exit_distance:
                    return False
                break
    return True


def crossing_target(ground, entry, exit, measure):
    """Keep a walking command inside the previously verified crossing strip."""
    start = np.asarray(ground, dtype=float)
    beginning = np.asarray(entry, dtype=float)
    finish = np.asarray(exit, dtype=float)
    axis = (finish - beginning)[:2]
    length = np.linalg.norm(axis)
    if length < 0.7:
        return None
    direction = axis / length
    offset = (start - beginning)[:2]
    along = offset @ direction
    if not -0.75 <= along < length or np.linalg.norm(offset - direction * along) > 0.75:
        return None
    # The endpoint is rechecked along the actual predicted foot line, also after
    # a small lateral displacement from the planned line.
    check = measure(start, finish, samples=max(3, math.ceil((length - along) / 0.25) + 1))
    if check["bodyIntersections"] or not continuous_floor(check):
        return None
    kinds = [surface_kind(point) for point in check["profile"]]
    if None in kinds or kinds[-1] != "pavement":
        return None
    return finish


def verified_crossings(path, measure, *, on_unclassified=None, spacing=ROUTE_SAMPLE_STEP):
    """Return crossing entry and exit points, or None when any segment is unproven."""
    crossings = []
    last_pavement = None
    strip = []
    for a, b in zip(path[:-1], path[1:]):
        if np.linalg.norm(b[:2] - a[:2]) < 0.001:
            continue
        length = np.linalg.norm(b[:2] - a[:2])
        check = walk_surface_profile(a, b, measure, samples=max(3, math.ceil(length / spacing) + 1))
        if check["bodyIntersections"] or not continuous_floor(check):
            return None
        points = np.linspace(a, b, len(check["profile"]))
        for row, point in zip(check["profile"], points):
            kind = surface_kind(row)
            if kind == "pavement":
                if strip:
                    strip.append(point)
                    if not transverse(np.asarray(strip), measure):
                        return None
                    crossings.append({
                        "entry": strip[0].tolist(),
                        "exit": point.tolist(),
                        "path": np.asarray(strip).tolist(),
                    })
                    strip.clear()
                last_pavement = point
            elif kind == "road" and last_pavement is not None:
                if not strip:
                    strip.append(last_pavement)
                strip.append(point)
            else:
                if kind is None and on_unclassified:
                    on_unclassified(point)
                return None
    return crossings if last_pavement is not None and not strip else None

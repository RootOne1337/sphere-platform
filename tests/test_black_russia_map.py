"""Geometric tests use generated points, no private screenshots or game files."""

import json
from zipfile import ZipFile

import cv2
import numpy as np
import pytest

from scripts.pilot.black_russia_map import ICONS, FullMap, color_marker, coordinates, fit_map

LANDMARKS = [(15, 25), (30, 200), (300, 180), (400, 0), (500, 300), (600, 145)]


def constellation(s=0.6, dx=195.0, dy=716.0):
    return [(i, s * x + dx, dy - s * y) for i, (x, y) in enumerate(LANDMARKS)]


@pytest.mark.parametrize("scale,x,y", [(0.6, 195, 716), (0.88, 450, 602), (1.6, 486, 704)])
def test_resolve_shift_scale_north_and_outliers(scale, x, y):
    table = {i: [p, (-i * 19.0, 555.0)] for i, p in enumerate(LANDMARKS)}
    observations = constellation(scale, x, y)
    observations[2] = (2, observations[2][1] + 0.5, observations[2][2] - 0.5)
    observations.extend([(4, 15, 45), (8, 86, 8)])
    count, err, s, offset, _ = fit_map(observations, table)
    assert count == 6 and err < 1 and abs(s - scale) < 0.003
    assert np.allclose(offset, [x, y], atol=1)


def test_refuse_competing_city_one_fewer_and_exact_tie():
    for k in (5, 6):
        table = {
            i: [(x, y)] + ([(x - 500, y + 124)] if i < k else [])
            for i, (x, y) in enumerate(LANDMARKS)
        }
        assert fit_map(constellation(), table) is None


def test_repeated_types_out_of_frame_and_collinear_do_not_count():
    table = {i: [p] for i, p in enumerate(LANDMARKS)}
    assert fit_map(constellation()[:4] * 4, table) is None
    assert fit_map([*constellation(), (0, -1, 50)], table) is None
    points = [(i * 100, i * 100) for i in range(7)]
    assert (
        fit_map(
            [(i, x, 800 - y) for i, (x, y) in enumerate(points)],
            {i: [p] for i, p in enumerate(points)},
        )
        is None
    )
    assert fit_map([(i, x, 100 + y) for i, (x, y) in enumerate(LANDMARKS)], table) is None


def test_isolated_notched_arrow_not_square_or_duplicate():
    image = np.zeros((600, 800, 3), np.uint8)
    gold = (10, 179, 255)
    cv2.rectangle(image, (70, 220), (101, 249), gold, -1)
    assert color_marker(image) is None
    shape = np.array([[200, 270], [219, 278], [237, 270], [219, 308]], np.int32)
    cv2.fillPoly(image, [shape], gold)
    point = color_marker(image)
    assert point is not None and np.linalg.norm(np.subtract(point, (219.5, 289.5))) < 1.5
    cv2.fillPoly(image, [shape + [135, 0]], gold)
    assert color_marker(image) is None


def test_fixed_player_does_not_move_with_camera_rotation():
    center = np.array([202, 196])
    source = np.array([[-18, -19], [0, -12], [18, -19], [0, 18]], float)
    pivots = []
    for angle in range(0, 360, 10):
        theta = np.deg2rad(angle)
        c, s = np.cos(theta), np.sin(theta)
        shape = np.rint(source @ np.array([[c, -s], [s, c]]) + center).astype(np.int32)
        img = np.zeros((400, 400, 3), np.uint8)
        cv2.fillPoly(img, [shape], (10, 179, 255))
        point = color_marker(img)
        assert point is not None, angle
        pivots.append(point)
    assert np.max(np.linalg.norm(np.array(pivots) - (center + 0.5), axis=1)) < 1.6


def test_map_requires_native_frame():
    m = FullMap.__new__(FullMap)
    with pytest.raises(ValueError):
        m.estimate(np.zeros((720, 1280, 3), np.uint8))


@pytest.mark.parametrize("fault", ["missing", "nonfinite", "excess", "ok"])
def test_accept_only_known_legend_structure(tmp_path, fault):
    path = tmp_path / "local.zip"
    items = [dict(legendId=k, coords=[0, 0, 20]) for k, *_ in ICONS]
    if fault == "missing":
        items.pop()
    elif fault == "nonfinite":
        items[0]["coords"][0] = float("nan")
    elif fault == "excess":
        items.extend([items[-1]] * 165)
    with ZipFile(path, "w") as archive:
        archive.writestr("map-legend.json", json.dumps({"objects": items}))
    if fault == "ok":
        assert coordinates(path) == {k: [(0.0, 0.0)] for k, *_ in ICONS}
    else:
        with pytest.raises(ValueError):
            coordinates(path)


def test_recover_remote_anchors_from_a_noisy_short_baseline():
    xy = [(120, 100), (80, 286), (-1325, 20), (180, 170), (-1130, -231)]
    legend = {
        i: [p] if i < 2 else [p] + [(j * 105 + 11, i * 570 - 34 * j) for j in range(12)]
        for i, p in enumerate(xy)
    }
    hits = [
        (i, round(960 + x * 0.55), round(800 - y * 0.55) + (1 if i == 1 else 0))
        for i, (x, y) in enumerate(xy)
    ]
    fit = fit_map(hits, legend)
    assert fit and fit[0] == 5 and abs(fit[2] - 0.55) < 0.002
    # The coarse gate is not the final one.
    assert fit_map(hits[:-1] + [(4, hits[-1][1], hits[-1][2] + 18)], legend) is None

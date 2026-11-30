"""Compare oriented edges above the camera in rendered reference depth and observed RGB."""
import math
import cv2
import numpy as np


def edge_angles(gray):
    smooth = cv2.GaussianBlur(gray, (3, 3), .6)
    gx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0)
    gy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1)
    return cv2.Canny(smooth, 9, 24) > 0, np.arctan2(gy, gx) % math.pi


def target_distances(image, size):
    gray = cv2.resize(cv2.cvtColor(image, cv2.COLOR_RGB2GRAY), size, interpolation=cv2.INTER_AREA)
    edges, angles = edge_angles(gray)
    distances = []
    for bin_id in range(8):
        delta = abs((angles - bin_id * math.pi / 8 + math.pi / 2) % math.pi - math.pi / 2)
        matches = edges & (delta < .32)
        distances.append(cv2.distanceTransform(np.uint8(~matches), cv2.DIST_L2, 5))
    return distances


def supported_cells(gray, depth, axes, focal, distances):
    height, width = depth.shape
    y, x = np.indices(depth.shape)
    elevation = depth * (axes[0, 2] * (x - (width-1)/2) / focal
                         + axes[1, 2] * (y - (height-1)/2) / focal + axes[2, 2])
    edges, angles = edge_angles(gray)
    eligible = edges & (depth > 2) & (depth < 148) & (elevation > .55)
    eligible &= (x >= 8) & (x < width-8) & (y >= 8) & (y < height-8)
    bins = ((angles[eligible] * 8/math.pi + .5).astype(int) % 8)
    ys, xs = np.nonzero(eligible)
    if len(xs) == 0:
        return [0, 0]
    matches = np.stack(distances)[bins, ys, xs] <= 1.45
    cells = (ys // 28) * (width // 32 + 1) + xs // 32
    total = np.bincount(cells)
    agreed = np.bincount(cells, weights=matches, minlength=len(total))
    return [int(np.count_nonzero(total >= 4)), int(np.count_nonzero((total >= 4) & (agreed >= .72 * total)))]


def distributed(counts):
    votes = [row[1] for row in counts]
    return sum(votes) >= 20 and sum(v >= 3 for v in votes) >= 3 and max(votes) <= .65 * sum(votes)

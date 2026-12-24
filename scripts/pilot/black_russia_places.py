"""Read the installed client's public map legend. No game files are bundled.

A point is a candidate site. Availability, rent, traffic and eligibility are
live game state, not facts encoded by this index. Distances are planar.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


def ident(number):
    if type(number) is not int or number < 0:
        raise ValueError("invalid_index")
    return number


def title(name):
    if not isinstance(name, str) or not name.strip():
        raise ValueError("invalid_caption")
    return name.strip()


def numbers(seq, dims):
    if not isinstance(seq, (list, tuple)) or len(seq) not in dims:
        raise ValueError("invalid_dimension")
    if any(type(n) not in (float, int) or not math.isfinite(n) for n in seq):
        raise ValueError("invalid_coordinate")
    return tuple(seq)


def index(records, key):
    if not isinstance(records, list):
        raise ValueError("missing_records")
    result = {}
    for rec in records:
        if not isinstance(rec, dict):
            raise ValueError("invalid_record")
        code = ident(rec.get(key))
        if code in result:
            raise ValueError("duplicate_record")
        result[code] = rec
    return result


@dataclass(frozen=True)
class Site:
    item_id: int
    legend: int
    category: int
    section: str
    name: str
    coords: tuple[float, ...]

    def distance(self, origin):
        return math.dist(self.coords[:2], numbers(origin, (2,)))


def sites(data):
    if not isinstance(data, dict):
        raise ValueError("legend_required")
    categories = index(data.get("categories"), "categoryId")
    labels = index(data.get("legend"), "legendId")
    objects = index(data.get("objects"), "uid")
    out = []
    for item_id, rec in objects.items():
        symbol = ident(rec.get("legendId"))
        if symbol not in labels:
            raise ValueError("unknown_symbol")
        label = labels[symbol]
        category = ident(label.get("categoryId"))
        name = title(label.get("name"))
        section = (
            title(categories[category].get("name")) if category in categories else f"#{category}"
        )
        position = numbers(rec.get("coords"), (3, 4))
        out.append(Site(item_id, symbol, category, section, name, position))
    return tuple(out)


def nearest(points, origin, *, limit=6, legend=None, category=None, query=""):
    numbers(origin, (2,))
    if type(limit) is not int or not 1 <= limit <= 100 or not isinstance(query, str):
        raise ValueError("invalid_query")
    if legend is not None:
        ident(legend)
    if category is not None:
        ident(category)
    pattern = query.strip().casefold().replace("ё", "е")
    result = [
        (pt.distance(origin), pt)
        for pt in points
        if (legend is None or pt.legend == legend)
        and (category is None or pt.category == category)
        and pattern in (pt.name + " " + pt.section).casefold().replace("ё", "е")
    ]
    return sorted(result, key=lambda r: (r[0], r[1].item_id))[:limit]

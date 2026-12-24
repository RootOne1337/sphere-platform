import pytest

from scripts.pilot.black_russia_places import nearest, sites


def sample():
    return dict(
        categories=[dict(categoryId=21, name="Прокат")],
        legend=[
            dict(legendId=4, categoryId=21, name="Зелёный"),
            dict(legendId=9, categoryId=35, name="Прочее"),
        ],
        objects=[
            {"uid": 32, "legendId": 4, "coords": [3, 4, 0, 45]},
            {"uid": 31, "legendId": 4, "coords": [-4, 3, 200]},
            {"uid": 1, "legendId": 9, "coords": [1, 1, 1]},
        ],
    )


def test_planar_search_and_retained_optional_value():
    p = sites(sample())
    assert p[0].coords[-1] == 45 and p[-1].section == "#35"
    hits = nearest(p, (0, 0), legend=4, query="зелен")
    assert [a.item_id for d, a in hits] == [31, 32] and hits[0][0] == 5
    assert nearest(p, (0, 0), query="Прокат") == hits
    assert nearest(p, (0, 0), category=21, limit=1) == hits[:1]
    assert nearest(p, (0, 0), category=3) == []


@pytest.mark.parametrize(
    "change",
    [
        {"uid": 1},
        {"legendId": 7},
        {"coords": [0, 1]},
        {"coords": [False, 0, 1]},
        {"coords": [1, 2, float("nan")]},
        {"coords": [1, 2, 3, 4, 5]},
    ],
)
def test_bad_locations_do_not_produce_partial_catalogues(change):
    d = sample()
    d["objects"][0].update(change)
    with pytest.raises(ValueError):
        sites(d)


@pytest.mark.parametrize("origin", [[1, 2, 3], [float("inf"), 2], [], [True, 1]])
def test_invalid_origin_rejected_even_without_candidates(origin):
    with pytest.raises(ValueError):
        nearest([], origin)

from math import dist

import pytest

from tempo_simulator import generate
from tempo_simulator.catalog import scenario
from tempo_simulator.layout import draw


@pytest.mark.parametrize("seed", [1, 42, 308])
def test_districts(seed, tmp_path):
    cfg = scenario("grid", "regular", seed)
    cfg["city"].update(
        topology="districts",
        cols=6,
        rows=4,
        signalized_ratio=0.75,
        one_way_ratio=0.2,
        main_roads=3,
    )
    _, layout = draw(
        seed=seed,
        topology="districts",
        cols=6,
        rows=4,
        main_roads=3,
        min_road_length=100,
        max_road_length=180,
    )
    assert all(
        100 - 1e-6 <= dist(layout.points[a], layout.points[b]) <= 180 + 1e-6
        for a, b in layout.streets
    )
    s = generate(cfg, tmp_path / "scenario")
    assert s["signals"] == 18 and s["intersections"] == 24
    assert s["tees"] and s["one_way"] and s["crossings"]


def test_small_districts_rejected():
    with pytest.raises(ValueError, match="three"):
        draw(seed=0, topology="districts", cols=2, rows=6)

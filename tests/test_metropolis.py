from itertools import combinations

import pytest

from tempo_simulator import generate
from tempo_simulator.layout import draw


@pytest.mark.parametrize("options", [{}, {"river": True}, {"interchanges": 2}])
def test_metropolis(tmp_path, options):
    cfg = dict(topology="metropolis", cols=5, rows=4, seed=43, **options)
    layout = draw(**cfg)[1]
    assert layout == draw(**cfg)[1]
    assert layout.streets != draw(**(cfg | {"seed": 144}))[1].streets
    if options.get("river"):
        x = sum(layout.points[n][0] for n in layout.bridge) / 2
        assert (
            sum(
                (layout.points[a][0] - x) * (layout.points[b][0] - x) < 0
                for a, b in layout.streets
            )
            == 2
        )
    result = generate(
        {
            "city": dict(cfg, signalized_ratio=0.6, pedestrian_crossings=True),
            "traffic": {
                "seed": 42,
                "duration_s": 60,
                "vehicles_per_hour": 2400,
                "pedestrians_per_hour": 600,
                "profile": "steady" if "interchanges" in options else "morning",
            },
        },
        tmp_path / "city",
    )
    assert result["signals"] == round(0.6 * result["intersections"])
    assert result["tees"] and result["vehicles"] and result["crossings"]
    if "interchanges" in options:
        routes = result["interchange_paths"]
        assert len(routes) == 8
        for node in ("s0", "n0", "s1", "n1"):
            choices = {
                r["destination"]: r["edges"] for r in routes if r["exit"] == node
            }
            assert choices["city"][-1].startswith("s" + node[1] + "_c")
            assert choices["outside"][-1].startswith("q" + node[1] + "_g")
            assert all(p[0] == f"{node}off_{node}" for p in choices.values())
        assert all("in_" in layout.gates[i][0] for i in layout.axis)
        assert all(
            k.startswith("g") or k in layout.uncontrolled
            for pair, role in layout.directed.items()
            if role == "express"
            for k in pair
        )


def test_gallery_seeds():
    from tools.city_explorer import sample_cities

    examples = list(sample_cities(3, 12))
    assert examples == list(sample_cities(3, 12))
    assert examples != list(sample_cities(4, 12))
    assert len({c["city"]["seed"] for c in examples}) == 12
    assert sum("interchanges" in c["city"] for c in examples) == 4
    assert sum("river" in c["city"] for c in examples) == 4


def test_no_unconnected_surface_crossings():
    for seed in range(24):
        net = draw(
            topology="metropolis",
            seed=seed,
            cols=3 + seed % 5,
            rows=3 + seed % 4,
            river=seed % 3 == 0,
            interchanges=2 if seed % 3 == 1 else None,
        )[1]

        def side(a, b, c, net=net):
            x, y = net.points[a]
            u, v = net.points[b]
            p, q = net.points[c]
            return (u - x) * (q - y) - (v - y) * (p - x)

        surface = [pair for pair in net.streets if net.directed.get(pair) != "express"]
        for (a, b), (c, d) in combinations(surface, 2):
            assert (
                side(a, b, c) * side(a, b, d) >= 0 or side(c, d, a) * side(c, d, b) >= 0
            ), (seed, a, b, c, d)

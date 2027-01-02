import math
import xml.etree.ElementTree as ET

import pytest

from tempo_simulator import generate
from tempo_simulator.layout import draw, orient


@pytest.mark.parametrize(
    "kind,options,n",
    [
        ("isolated", {}, 1),
        ("corridor", {"intersections": 7}, 7),
        ("grid", {"cols": 5, "rows": 3}, 15),
        ("irregular", {"intersections": 23}, 23),
        ("downtown", {"intersections": 20}, 20),
        ("river", {"cols": 6, "rows": 4}, 24),
        ("radial", {"arms": 5, "rings": 3}, 16),
    ],
)
def test_geometry(kind, options, n):
    _, layout = draw(seed=42, topology=kind, **options)
    assert len(layout.junctions) == n
    for a, b in layout.streets:
        assert 50 - 1e-6 <= math.dist(layout.points[a], layout.points[b]) <= 250 + 1e-6
    removed, _ = orient(layout, 42, 0.95)
    assert all(not a.startswith("g") and not b.startswith("g") for a, b in removed)
    if kind == "river":
        assert (
            layout.bridge
            and layout.bridge not in removed
            and layout.bridge[::-1] not in removed
        )
        assert (
            sum(
                (a.startswith("n2x") and b.startswith("n3x")) for a, b in layout.streets
            )
            == 1
        )


def test_pedestrians_and_signals(tmp_path):
    spec = {
        "city": {"topology": "isolated", "seed": 1, "pedestrian_crossings": True},
        "traffic": {
            "seed": 2,
            "duration_s": 50,
            "vehicles_per_hour": 200,
            "profile": "steady",
        },
    }
    assert generate(spec, tmp_path / "single")["crossings"] == 4
    spec["city"].update(topology="radial", arms=5, rings=2, signalized_ratio=0.6)
    result = generate(spec, tmp_path / "radial")
    assert result["five_way"] == 1 and result["signals"] == 7
    spec["city"] = {
        "topology": "downtown",
        "seed": 42,
        "intersections": 20,
        "signalized_ratio": 0,
        "max_lanes": 3,
        "turning_lanes": True,
    }
    result = generate(spec, tmp_path / "centre")
    assert result["one_way"] == result["one_way_requested"] > 0
    assert result["signals"] == 0 and result["turn_only_lanes"] > 0
    assert not ET.parse(tmp_path / "centre" / "city.net.xml").findall("tlLogic")


@pytest.mark.parametrize(
    "settings",
    [
        {"topology": "river", "cols": 1, "rows": 3},
        {"topology": "radial", "intersections": 10},
        {"topology": "isolated", "intersections": 3},
        {"topology": "grid", "rows": 3, "cols": 2, "intersections": 6},
    ],
)
def test_reject_inconsistent_size(settings):
    with pytest.raises(ValueError):
        draw(seed=2, **settings)

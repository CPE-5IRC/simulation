import json
import xml.etree.ElementTree as ET

import pytest

from tempo_simulator import generate
from tempo_simulator.catalog import FAMILIES, scenario
from tempo_simulator.control import run
from tempo_simulator.demand import flow_windows


@pytest.mark.parametrize("kind", FAMILIES)
def test_catalog(tmp_path, kind):
    root = tmp_path / kind
    cfg = scenario(kind, "school")
    summary = generate(cfg, root)
    demand = json.loads((root / "demand.json").read_text())
    assert demand["pedestrian_bursts"][0]["requested"] > 0
    assert summary["signals"] and summary["crossings"]
    net = ET.parse(root / "city.net.xml")
    if kind == "bypass":
        assert summary["signals"] == 6
        axis = {k for k, v in summary["directed_roles"].items() if v == "express"}
        assert axis and not any(
            c.get("tl") and c.get("from") in axis for c in net.findall("connection")
        )
        for k in axis:
            lanes = net.findall(f"edge[@id='{k}']/lane")
            assert len(lanes) == 3 and all(float(l.get("speed")) > 20 for l in lanes)
        assert sum(r["requested"] for r in demand["reserved_flows"][2:]) > 0
    if kind == "roundabout":
        assert summary["signals"] == 5
        for i in range(5):
            a, b = f"r{i}", f"r{(i + 1) % 5}"
            assert net.find(f"edge[@id='{a}_{b}']") is not None
            assert net.find(f"edge[@id='{b}_{a}']") is None
    if kind == "crossing":
        assert summary["crossings"] == 1
    stats = run(root, save=False)
    assert stats["collisions"] == stats["teleports"] == 0
    assert stats["arrived"] == summary["vehicles"]
    assert stats["pedestrians_arrived"] == summary["pedestrians"]


def test_flows_and_departure_clock(tmp_path):
    cfg = scenario("boulevard", "regular")
    cfg["traffic"].pop("axis_share")

    def compile_case(name):
        generate(cfg, tmp_path / name)
        return ET.parse(tmp_path / name / "traffic.rou.xml").findall("vehicle")

    baseline = compile_case("base")
    cfg["traffic"]["flows"] = [
        {"origin": 0, "destination": 1, "share": 1, "start_s": 60, "end_s": 240}
    ]
    special = compile_case("special")
    for a, b in zip(baseline, special, strict=True):
        assert a.get("depart") == b.get("depart")
        if 60 <= int(a.get("depart")) < 240:
            assert b.get("route") == "r0_1"
        else:
            assert a.get("route") == b.get("route")


def test_overlapping_flows():
    a = {"origin": 0, "destination": 1, "share": 0.7, "end_s": 90}
    b = {"origin": 1, "destination": 0, "share": 0.5, "start_s": 90}
    flow_windows([a, b], 300, 2)
    with pytest.raises(ValueError):
        flow_windows([a, {**b, "start_s": 89}], 300, 2)

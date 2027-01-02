import json
import xml.etree.ElementTree as ET
from pathlib import Path

from tempo_simulator import generate
from tempo_simulator.control import actuated, run
from tempo_simulator.sensors import LaneReading
from tempo_simulator.signals import KEEP, Controller, Plan, Rules, Service


def isolated(tmp_path):
    cfg = json.loads(Path("examples/isolated.json").read_text())
    folder = tmp_path / "junction"
    generate(cfg, folder)
    return folder


def test_stopped_car_on_red_is_not_an_exit(tmp_path):
    folder = isolated(tmp_path)
    path = folder / "traffic.rou.xml"
    tree = ET.parse(path)
    vehicles = tree.findall("vehicle")
    for car in vehicles[1:]:
        tree.getroot().remove(car)
    vehicles[0].set("depart", "0")
    tree.write(path)
    observations = []

    def policy(obs):
        assert sum(obs.estimated_by_approach.values()) == sum(
            r.estimated_vehicles for row in obs.readings for r in row
        )
        for row in obs.readings:
            for r in row:
                if r.entries:
                    observations.append(r)
        if obs.mode == "rest" and obs.elapsed < 45:
            return KEEP
        return actuated(obs)

    stats = run(folder, policy, decision=1)
    waiting = [r for r in observations if r.stop_present and not r.exits]
    assert len(waiting) > 10
    assert all(r.estimated_vehicles == 1 for r in waiting)
    assert any(r.exits == 1 and r.estimated_vehicles == 0 for r in observations)
    assert all(r.entries == 1 and not r.upstream_present for r in waiting)
    assert any(r.upstream_present for r in observations)
    assert any(
        not r.upstream_present and not r.stop_present and not r.exits
        for r in observations
    )
    assert stats["arrived"] == 1
    assert sum(x["entries"] for x in stats["loop_totals"].values()) == 1
    assert sum(x["exits"] for x in stats["loop_totals"].values()) == 1


def test_lane_change_cancels_only_within_the_same_approach():
    service = Service("GGG", ("road_a_1", "road_a_2", "road_b_1"), (), 6, 2)
    controller = Controller(Plan((service,), (), Rules()))
    row = (
        LaneReading(False, False, 1, 0, None),
        LaneReading(False, False, 0, 1, None),
        LaneReading(False, False, 3, 1, None),
    )
    obs = controller.observe(((0, 0, 0),), (row,))
    assert [r.estimated_vehicles for r in row] == [1, 0, 2]
    assert obs.estimated_by_approach == {"road_a": 0, "road_b": 2}
    assert obs.counts == ((0, 0, 0),)


def test_two_loops_count_all_passages_across_cycles(tmp_path):
    folder = isolated(tmp_path)
    stats = run(folder, decision=5, save=True)
    lengths = {
        l.get("id"): float(l.get("length"))
        for l in ET.parse(folder / "tempo.net.xml").findall("edge/lane")
    }
    loops = ET.parse(folder / "tempo.add.xml").findall("inductionLoop")
    assert len(loops) == 8
    for lane, totals in stats["loop_totals"].items():
        positions = sorted(float(l.get("pos")) for l in loops if l.get("lane") == lane)
        assert positions == [-2, lengths[lane] - 20]
        assert totals["entries"] == totals["exits"] > 0
    assert (
        sum(x["entries"] for x in stats["loop_totals"].values())
        == stats["requested"]
        == stats["arrived"]
    )

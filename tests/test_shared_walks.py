import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from tempo_simulator import generate
from tempo_simulator.signals import (
    KEEP,
    Controller,
    Rules,
    compile_plans,
    prepare,
)
from tempo_simulator.simulator import Simulator, sim


@pytest.fixture
def isolated(tmp_path):
    folder = tmp_path / "city"
    generate(json.loads(Path("examples/isolated.json").read_text()), folder)
    prepare(folder / "city.net.xml", folder / "paired.xml")
    return folder


def plan(folder, **kw):
    return compile_plans(folder / "paired.xml", Rules(**kw))["n0x0"]


def observe(c, *ped):
    return c.observe(((1,), (0,), tuple(int(i in ped) for i in range(4))))


def test_west_crossing_and_perpendicular_conflict(isolated):
    p = plan(isolated)
    c = Controller(p)
    assert 2 not in observe(c).legal
    assert 2 in observe(Controller(plan(isolated, shared_walks=False))).legal
    state = c.advance(observe(c, 0, 3), 0)
    # South to west turns left and yields. The north crossing stays red.
    assert state[8] == "g" and state[15] == "G" and state[12:15] == "rrr"
    assert state[7] == "G" and state[4] == "r"
    for _ in range(1, 7):
        o = observe(c, 0)
        assert o.legal == (KEEP,) and o.waiting[2] == c.t
        c.advance(o, KEEP)
    assert c.advance(observe(c, 0), 1)[15] == "r"
    for _ in range(7):
        state = c.advance(observe(c, 0), KEEP)
        assert state[4] == "r"
    assert c.advance(observe(c, 0), KEEP, True) == "r" * 16
    assert c.advance(observe(c, 0), KEEP)[12] == "G"


def test_no_phantom_request_or_late_green(isolated):
    c = Controller(plan(isolated))
    c.advance(observe(c), 0)
    for _ in range(8):
        assert c.advance(observe(c, 3), KEEP)[15] == "r"
    c.advance(observe(c, 3), 2)
    for _ in range(10):
        state = c.advance(observe(c), KEEP)
        assert state[15] == "r"
    assert c.mode == "rest"


def test_shared_priority_and_separate_fallback(isolated):
    c = Controller(plan(isolated, walk_priority_s=1))
    c.advance(observe(c, 3), KEEP)
    assert observe(c, 3).legal == (0,)
    c = Controller(plan(isolated, walk_priority_s=1))
    c.advance(observe(c, 3, 0), KEEP)
    assert observe(c, 3, 0).legal == (2,)
    assert c.advance(observe(c, 3, 0), 2) == "r" * 12 + "GrrG"


def test_turning_vehicle_yields_in_sumo(isolated):
    root = ET.parse(isolated / "traffic.rou.xml").getroot()
    for e in list(root):
        if e.tag != "vType":
            root.remove(e)
    ET.SubElement(root, "route", id="left", edges="g3_n0x0 n0x0_g1")
    ET.SubElement(
        root,
        "vehicle",
        id="v",
        type="car",
        route="left",
        depart="0",
        departPos="170",
        departLane="1",
    )
    person = ET.SubElement(root, "person", id="p", depart="0", departPos="2")
    ET.SubElement(
        person,
        "walk",
        **{"from": "n0x0_g1", "to": "g1_n0x0", "arrivalPos": "80", "speed": "1.0"},
    )
    ET.ElementTree(root).write(isolated / "traffic.rou.xml")
    states = []
    with Simulator(isolated) as city:
        f = city.reset(seed=42)
        while not f.done:
            o = f.signals["n0x0"]
            action = 0 if o.mode == "rest" and o.pending[-1] else KEEP
            f = city.step(f, {k: action for k in f.required})
            if (
                not f.done
                and "v" in sim.vehicle.getIDList()
                and "p" in sim.person.getIDList()
            ):
                states.append(
                    (
                        f.time_s,
                        sim.person.getRoadID("p"),
                        sim.vehicle.getRoadID("v"),
                        sim.vehicle.getSpeed("v"),
                        sim.trafficlight.getRedYellowGreenState("n0x0"),
                    )
                )
        result = city.metrics()
    assert any(
        p == ":n0x0_c3"
        and v.startswith(":n0x0_")
        and speed < 0.1
        and state[8] == "g"
        and state[15] == "G"
        for _, p, v, speed, state in states
    )
    assert any(v == "n0x0_g1" and speed > 1 for _, _, v, speed, _ in states)
    assert (
        not result["collisions"]
        and not result["unfinished_walks"]
        and not result["unfinished"]
    )
    assert result["shared_openings"] == 1


def test_deadline_counts_concurrent_walk_once(isolated):
    c = Controller(plan(isolated, max_wait=10))
    c.t = 9
    c.walk_since = {c.plan.crossings[3].edge: 0}
    c.calls = {2: 0}
    assert c._allows_wait(0)
    assert not c._allows_wait(1)
    # A different car phase cannot start before the 7+8 seconds are up.
    c = Controller(plan(isolated, max_wait=12))
    c.walk_since = {c.plan.crossings[3].edge: 0}
    c.calls = {1: 0, 2: 0}
    assert not c._allows_wait(0)

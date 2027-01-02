import json
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import sumo

from tempo_simulator import generate
from tempo_simulator.control import run
from tempo_simulator.signals import (
    KEEP,
    REST,
    Controller,
    Plan,
    Rules,
    Service,
    compile_plans,
    prepare,
)


def controller(priority=None):
    return Controller(
        Plan(
            (Service("Gr", ("a",), (), 7, 2), Service("rG", (), ("b",), 9, 9)),
            (),
            Rules(min_red=10, walk_priority_s=priority),
        )
    )


def tick(c, active=(), action=KEEP, busy=False):
    return c.advance(
        c.observe(tuple((int(i in active),) for i in range(2))), action, busy
    )


def test_rest_and_mandatory_clearance():
    c = controller()
    for _ in range(3600):
        assert tick(c) == "rr"
    assert tick(c, [0], 0) == "Gr"
    with pytest.raises(ValueError):
        tick(c, [1], 1)
    for _ in range(6):
        assert tick(c) == "Gr"
    assert tick(c, action=1) == "yr"
    for _ in range(2):
        assert tick(c) == "yr"
    for _ in range(2):
        assert tick(c) == "rr"
    for _ in range(5):
        assert tick(c, busy=True) == "rr"
    assert tick(c) == "rG"
    for _ in range(8):
        assert tick(c, [0]) == "rG"
    assert tick(c, action=0) == "rr"
    for _ in range(8):
        assert tick(c) == "rr"
    assert tick(c) == "Gr"


def test_red_cooldown_and_priority():
    c = controller()
    tick(c, [0], 0)
    for _ in range(100):
        assert tick(c) == "Gr"
    assert tick(c, action=REST) == "yr"
    for _ in range(2):
        assert tick(c) == "yr"
    for _ in range(10):
        assert tick(c, [0]) == "rr"
    assert tick(c, [0], 0) == "Gr"
    for _ in range(115):
        assert tick(c, [1]) == "Gr"
    with pytest.raises(ValueError):
        tick(c)
    assert tick(c, action=1) == "yr"


@pytest.mark.parametrize("threshold", [45, 60])
def test_walk_priority_preserves_clearance(threshold):
    c = controller(threshold)
    tick(c, [0], 0)
    for _ in range(threshold):
        assert tick(c, [1]) == "Gr"
    obs = c.observe(((1,), (1,)))
    assert obs.waiting[1] == threshold
    assert obs.legal == (1,)
    assert c.advance(obs, 1) == "yr"
    for _ in range(2):
        assert tick(c) == "yr"
    for _ in range(2):
        assert tick(c) == "rr"
    for _ in range(8):
        assert tick(c, busy=True) == "rr"
    assert tick(c) == "rG"
    assert c.forced_walks == 1


def test_walk_priority_does_not_skip_minimum_or_apply_to_cars():
    c = controller(1)
    tick(c, [0], 0)
    for _ in range(6):
        assert tick(c, [1]) == "Gr"
    assert c.observe(((0,), (1,))).legal == (1,)
    c = controller(1)
    for _ in range(15):
        assert tick(c, [0]) == "rr"
    assert c.forced_walks == 0


@pytest.mark.parametrize("invalid", [0, -1, 121, True, 45.5])
def test_invalid_walk_priority(invalid):
    with pytest.raises(ValueError):
        Rules(walk_priority_s=invalid)


def test_mask_is_not_reusable():
    c = controller()
    obs = c.observe(((1,), (0,)))
    with pytest.raises(ValueError):
        c.advance(obs, 2)
    c.advance(obs, 0)
    with pytest.raises(ValueError):
        c.advance(obs, 0)


def test_policy_can_anticipate_and_hold_red_with_demand():
    c = controller()
    empty = c.observe(((0,), (0,)))
    assert set(empty.legal) == {KEEP, 0}
    assert c.advance(empty, 0) == "Gr"
    for _ in range(70):
        assert tick(c, [1]) == "Gr"
    assert tick(c, [1], REST) == "yr"
    for _ in range(6):
        tick(c, [1])
    assert c.mode == "rest"
    assert tick(c, [1]) == "rr"
    assert tick(c, [1], 1) == "rG"


def test_policy_can_choose_a_newer_call_but_cannot_starve_others():
    c = controller()
    for _ in range(40):
        tick(c, [0])
    assert tick(c, [0, 1], 1) == "rG"
    while c.t < 111:
        tick(c, [0])
    assert c.observe(((1,), (0,))).legal == (0,)
    for _ in range(10):
        obs = c.observe(((1,), (0,)))
        c.advance(obs, obs.legal[0])
    assert c.current == 0 and c.max_wait == 120


def test_pairing_and_replay(tmp_path):
    cfg = json.loads(Path("examples/isolated.json").read_text())
    cfg["traffic"].update(duration_s=300, pedestrians_per_hour=210)
    folder = tmp_path / "case"
    generate(cfg, folder)
    prepare(folder / "city.net.xml", tmp_path / "opposite.xml")
    plan = next(iter(compile_plans(tmp_path / "opposite.xml").values()))
    assert len(plan.services) == 3
    assert len(plan.services[-1].crossings) == 4
    assert all(
        s.state.count("G") == 2 and s.state.count("g") == 4 for s in plan.services[:2]
    )
    stats = run(folder, save=True)
    assert (
        stats["collisions"]
        == stats["teleports"]
        == stats["unfinished"]
        == stats["unfinished_walks"]
        == 0
    )
    assert stats["pedestrians_arrived"] > 0
    result = subprocess.run(
        [
            str(Path(sumo.SUMO_HOME) / "bin" / "sumo"),
            "-c",
            "tempo.sumocfg",
            "--tripinfo-output",
            "trips.xml",
            "--no-step-log",
        ],
        cwd=folder,
        check=True,
        capture_output=True,
        timeout=30,
    )
    assert b"mutual conflict" not in result.stderr
    trip = ET.parse(folder / "trips.xml")
    assert len(trip.findall("personinfo")) == stats["pedestrians_arrived"]
    assert len(trip.findall("tripinfo")) == stats["arrived"]
    assert (
        sum(
            float(v.get("duration")) + float(v.get("departDelay"))
            for v in trip.findall("tripinfo")
        )
        == stats["vehicle_seconds"]
    )

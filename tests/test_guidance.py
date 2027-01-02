from types import SimpleNamespace as Obj

import pytest

from tempo_simulator.guidance import Delay, Guidance, Navigator, recommend
from tempo_simulator.sensors import LaneReading


def test_time_margin_legal_turns_and_final_link():
    graph = {"a": {"b": 4, "c": 9}, "b": {"z": 6}, "c": {"z": 6}, "z": {}}
    assert not recommend(graph, {}, ["a", "b", "z"], 0)
    assert not recommend(graph, {"b": 20}, ["a", "b", "z"], 15)
    assert recommend(graph, {"b": 21, "z": 90}, ["a", "b", "z"], 15) == (
        ["a", "c", "z"],
        16,
    )
    assert not recommend(graph, {"a": 30}, ["a", "b", "z"], 0)


def test_only_loop_history_with_decay():
    d = Delay()
    for _ in range(60):
        d.update([LaneReading(True, True, 4, 0, None)], False)
    assert d.estimate > 50
    for _ in range(120):
        d.update([LaneReading(False, False, 4, 4, None)], True)
    assert d.estimate < 1 and d.blocked_s == 0


def test_preserve_first_turn_destination_and_replay():
    gps = Navigator.__new__(Navigator)
    gps.config = Guidance(100)
    gps.graph = {"a": {"b": 4, "c": 9}, "b": {"z": 6}, "c": {"z": 6}, "z": {}}
    gps.delays = {"b": 21}
    gps.guided = gps.rerouted = gps.predicted_s = 0
    applied = []
    sim = Obj(
        simulation=Obj(getDepartedIDList=lambda: ["v"]),
        vehicle=Obj(
            getRoute=lambda _: ("start", "a", "b", "z"),
            getRouteIndex=lambda _: 0,
            getLaneID=lambda _: "start_0",
            setRoute=lambda v, r: applied.append(r),
        ),
    )
    (event,) = gps.depart(sim, 20)
    assert applied == [["start", "a", "c", "z"]]
    assert event["replacement"] == applied[0] and event["time"] == 20
    gps.config = Guidance(0)
    assert not list(gps.depart(sim, 21))


def test_nested_adoption():
    ids = [f"v{i}" for i in range(500)]
    assert {v for v in ids if Guidance(25).enabled(v)} < {
        v for v in ids if Guidance(50).enabled(v)
    }
    with pytest.raises(ValueError):
        Guidance(101)

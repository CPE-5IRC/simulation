from types import SimpleNamespace as Obj

import pytest

from tempo_simulator.zone_cost import Zones, pedestrian_rate


def test_pedestrian_rate():
    limits = (25, 45, 65)
    assert [pedestrian_rate(t, limits) for t in (0, 25, 35, 45, 55, 65, 85)] == [
        0,
        0,
        0.5,
        1,
        2.75,
        8,
        29,
    ]
    with pytest.raises(ValueError):
        pedestrian_rate(10, (5, 5, 10))


def test_base_and_capped_progression():
    limits = (35, 49, 73)
    assert [
        pedestrian_rate(t, limits, base=1, cap=8) for t in (0, 1, 35, 49, 73, 100, 200)
    ] == [0, 1, 1, 2, 9, 9, 9]
    assert pedestrian_rate(97, limits, base=1) == 30
    with pytest.raises(ValueError):
        pedestrian_rate(10, limits, base=-1)


def test_queue_approach_transfer_and_exit():
    z = Zones.__new__(Zones)
    z.keys = ("a", "b")
    z.car = {"queued": "a", "moving": "a", "exit": "b"}
    z.walk = {"p": "b"}
    z.incoming = {"ab": "b"}
    roads = {"moving": "ab", "exit": "external"}
    sim = Obj(vehicle=Obj(getIDList=roads.keys, getRoadID=roads.get))
    cars = Obj(
        open=set(z.car),
        wait={"exit": 0, "queued": 8},
        extra=lambda n: n / 2,
        config=Obj(cap_s=6),
    )
    people = Obj(open={"p"}, wait={"p": 4}, extra=lambda n: n / 2, config=Obj(cap_s=6))
    reward = Obj(cars=cars, walkers=people, last=Obj(value=-9), config=Obj(cap_s=6))
    assert z.split(sim, reward, {"moving", "exit"}, set()) == {"a": -4, "b": -5}
    assert z.waiting_walkers == {"a": 0, "b": 1}
    assert z.walk_adjustment((2, 4, 6)) == {"a": 0, "b": 2}
    settings = {"limits": (2, 4, 6), "base": 1, "cap": 8}
    assert z.walk_adjustment(settings) == {"a": 0, "b": 1}
    assert z.walk_cost == {"a": 0, "b": 3}
    reward.last.value = -7
    z.split(sim, reward, {"moving", "exit"}, {"p"})
    assert z.walk_adjustment((2, 4, 6)) == {"a": 0, "b": 1}
    assert z.walk_adjustment(settings) == {"a": 0, "b": 1}
    reward.last.value = -8
    with pytest.raises(ValueError):
        z.split(sim, reward, {"moving", "exit"}, set())

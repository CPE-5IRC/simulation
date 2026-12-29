import numpy as np
import pytest

from tempo_sim import Demand, Simulation, grid


def crossing():
    return grid(rows=1, cols=1)


def entered(sim, seconds):
    sim.advance(None, seconds)
    return sim._source.arrivals.numpy()


def test_a_day_can_start_at_any_hour():
    net = crossing()
    sim = Simulation(net, Demand.uniform(net, (0.0, 600.0), bin_seconds=600.0), cities=2)
    sim.reset(0, start=[0.0, 600.0])
    came = entered(sim, 300.0).sum(1)
    assert came[0] == 0 and came[1] > 0


def test_each_entry_has_its_own_level():
    net = crossing()
    sim = Simulation(net, Demand.uniform(net, 600.0), cities=2)
    level = np.ones((2, len(sim.entries)))
    level[1, 0] = 0.0
    sim.reset([5, 5], scale=level)
    came = entered(sim, 600.0)
    assert came[1, 0] == 0 and came[0, 0] > 0
    assert (came[0, 1:] == came[1, 1:]).all()


def test_destinations_may_change_during_the_day(tmp_path):
    net = crossing()
    here = net.entries[0]
    a, b = [x for x in net.exits if x.split(":")[-1] != here.split(":")[-1]][:2]
    od = {e: {x: 1.0 for x in net.exits if x.split(":")[-1] != e.split(":")[-1]} for e in net.entries}
    od[here] = {a: (1.0, 0.0), b: (0.0, 1.0)}
    flows = dict.fromkeys(net.entries, (0.0,)) | {here: (600.0,)}
    Demand(flows, od=od, bin_seconds=600.0).save(tmp_path / "day.json")
    sim = Simulation(net, Demand.load(tmp_path / "day.json"), cities=2)
    sim.reset([3, 3], start=[0.0, 600.0])
    sim.advance(None, 500.0)
    exits = sim.departures()[:, [sim.compiled.edge_ids.index(x) for x in (a, b)]]
    assert exits[0, 0] > 0 and exits[0, 1] == 0
    assert exits[1, 1] > 0 and exits[1, 0] == 0


def test_an_hour_without_destination_is_refused():
    net = crossing()
    od = {e: {net.exits[0]: (1.0, 0.0)} for e in net.entries}
    with pytest.raises(ValueError, match="destination"):
        Simulation(net, Demand(dict.fromkeys(net.entries, (100.0,)), od=od))

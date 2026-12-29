import numpy as np
import pytest
from helpers import conflict_pairs, make, random_orders

from tempo_sim import Demand, Simulation, grid
from tempo_sim.network.model import Conflict, Edge, Junction, Movement, Network


def test_vehicles_never_vanish_overlap_or_meet_in_a_conflict():
    sim = make(2, 2, vehicles=900, walkers=200, cities=3)
    rng, pairs = np.random.default_rng(0), conflict_pairs(sim)
    length = sim.compiled.tables["el_len"]
    for _ in range(400):
        sim.advance(random_orders(sim, rng), 3)
        for city in range(sim.cities):
            s = sim.snapshot(city)
            assert (s["pos"] <= length[s["element"]] + 1e-3).all()
            order = np.lexsort((s["pos"], s["element"]))
            el, pos, size = s["element"][order], s["pos"][order], s["length"][order]
            same = el[1:] == el[:-1]
            assert (pos[1:] - size[1:] - pos[:-1])[same].min(initial=1) > 0
            used = np.bincount(s["element"], minlength=len(length)) > 0
            assert not (used[pairs[:, 0]] & used[pairs[:, 1]]).any()
    m = sim.metrics()
    assert (m["entered"] == m["arrived"] + m["inside"]).all()
    assert (m["arrived"] > 500).all() and not m["full"].any() and not m["dropped"].any()


def test_same_seed_gives_same_demand_under_any_controller():
    a, b = make(vehicles=300), make(vehicles=300)
    rng = np.random.default_rng(1)
    for _ in range(200):
        a.advance(None, 5)
        b.advance(random_orders(b, rng), 5)
    total = [s.metrics()["entered"] + s.metrics()["outside"] for s in (a, b)]
    assert (total[0] == total[1]).all()
    assert len(set(total[0])) > 1  # different seeds differ


def test_a_city_does_not_depend_on_its_batch():
    batch, alone = make(cities=5), make(cities=1)
    alone.reset([3])
    batch.advance(None, 600)
    alone.advance(None, 600)
    x, y = batch.snapshot(3), alone.snapshot(0)
    for key in x:
        np.testing.assert_array_equal(x[key], y[key])


def test_partial_reset_only_touches_chosen_cities():
    sim, ref = make(cities=3), make(cities=3)
    for s in (sim, ref):
        s.advance(None, 300)
    sim.reset([9], cities=[1])
    assert sim.metrics()["entered"][1] == 0 and sim.time.tolist() == [300, 0, 300]
    np.testing.assert_array_equal(sim.snapshot(2)["pos"], ref.snapshot(2)["pos"])


def test_destinations_are_reached_and_closures_avoided():
    net = grid(2, 2)
    exits = net.exits
    demand = Demand({e: (200.0,) for e in net.entries}, od={e: dict.fromkeys(exits, 1.0) for e in net.entries})
    sim = make(2, 2, demand=demand, cities=2)
    closed = sim.compiled.edge_ids.index("J00>J01")
    sim.set_closed("J00>J01", cities=[1])
    seen = [0, 0]
    for _ in range(120):
        sim.advance(None, 5)
        for city in range(2):
            el = sim.snapshot(city)["element"]
            seen[city] += (sim.compiled.tables["el_edge"][el] == closed).sum()
    assert seen[0] > 0 and seen[1] == 0
    assert (sim.metrics()["arrived"] > 100).all()


@pytest.mark.parametrize("rate", [120.0, 600.0])
def test_arrivals_follow_the_requested_flow(rate):
    sim = make(vehicles=rate, walkers=rate, cities=16)
    sim.advance(None, 900)
    m = sim.metrics()
    expected = 4 * rate / 4 * 16
    assert (m["entered"] + m["outside"]).sum() == pytest.approx(expected, rel=0.1)
    assert m["walk_arrived"].sum() == pytest.approx(expected, rel=0.12)


def test_every_approach_advances_when_priorities_are_chained():
    """The middle street gives way to one street and has priority over another."""
    streets = ("main", "middle", "minor")
    net = Network(
        "merge",
        (*(Edge(s, 1, 100.0, 10.0) for s in streets), Edge("out", 1, 100.0, 10.0)),
        (Junction("j", (0.0, 0.0)),),
        tuple(Movement(s, "j", s, 0, "out", 0, "through", 12.0, 8.0) for s in streets),
        (Conflict("middle", "main"), Conflict("minor", "main"), Conflict("minor", "middle")),
    )
    sim = Simulation(net, Demand.uniform(net, 300.0, 0.0), cities=4)
    sim.advance(None, 600.0)
    before = sim.departures()
    sim.advance(None, 600.0)
    assert ((sim.departures() - before)[:, :3] > 20).all()  # 50 asked on average


def test_vehicles_kept_outside_are_never_forgotten():
    net = grid(lanes=1)
    city = Simulation(net, Demand.uniform(net, 3600.0, 0.0))
    city.advance(None, 900.0)
    m = city.metrics()
    assert m["outside"][0] > 4 * 256 and m["dropped"][0] == 0
    assert m["entered"][0] + m["outside"][0] == city._source.arrivals.numpy()[0].sum()

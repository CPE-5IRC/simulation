"""Speed near the lights: drivers who rush, what sensors see of it, and lights that rest in red."""

from dataclasses import replace

import numpy as np
import pytest
from helpers import make, perfect_sensors, random_orders

from tempo_sim import Demand, SimConfig, Simulation, grid, with_rest
from tempo_sim.core.types import GREEN, RED


def drivers(**changes) -> SimConfig:
    cfg = perfect_sensors()
    return replace(cfg, driver=replace(cfg.driver, **changes))


def one_street(vehicles, cities=8, config=None, seconds=3600, rest=False):
    """Traffic on the main axis only, whose light stays green or rests in red. Returns the metrics."""
    net = grid(1, 1)
    net = with_rest(net) if rest else net
    demand = Demand({e: (vehicles if e.endswith((":N", ":S")) else 0.0,) for e in net.entries}, {})
    sim = Simulation(net, demand, config or perfect_sensors(), cities=cities)
    green = next(p for p, phase in enumerate(net.junctions[0].phases) if "NS" in phase.green)
    order = len(net.junctions[0].phases) - 1 if rest else green
    sim.advance(np.full((cities, 1), order), seconds)
    return sim.metrics()


def fast_share(m):
    return m["crossed_fast"].sum() / m["crossed"].sum()


def rest_orders(sim):
    return (sim.compiled.tables["n_phases"] - 1)[None].repeat(sim.cities, 0)


def test_free_speeds_match_french_city_streets():
    """ONISR 2024 at night, streets at 50 km/h: 47.9 km/h on average, 81 % between 40 and 60."""
    sim = make(vehicles=60.0, walkers=0.0, cities=32, config=drivers(rush_share=0.0))
    sim.advance(None, 1200)
    lanes = sim.compiled.n_lanes
    wanted = (sim._vehicles.factor.numpy()[sim._vehicles.uid.numpy() > 0]) * sim.compiled.tables["el_free"][0] * 3.6
    assert wanted.mean() == pytest.approx(47.9, abs=1.0)
    assert ((wanted > 40) & (wanted < 60)).mean() == pytest.approx(0.81, abs=0.05)
    slow = Simulation(grid(1, 1, speed=30 / 3.6), Demand.uniform(sim.network, 0.0)).compiled.tables
    assert slow["el_free"][:lanes] == pytest.approx(33 / 3.6)


def test_drivers_speed_up_towards_a_green_light():
    calm, rushed = (fast_share(one_street(60.0, config=drivers(rush_share=p))) for p in (0.0, 1.0))
    assert rushed > calm + 0.05


def test_the_camera_sees_the_fastest_vehicle():
    sim = make(vehicles=300.0, walkers=0.0, cities=2, config=perfect_sensors())
    for _ in range(100):
        sim.step(np.zeros((2, 1), int))
        o = sim.observe()
        fastest, empty = o.fastest.numpy(), (o.stopped.numpy() + o.moving.numpy()) == 0
        assert (fastest[empty] == 0).all() and fastest.max() < 30
    assert fastest.max() > 5


def test_an_empty_junction_rests_in_red_and_wakes_up_for_a_vehicle():
    net = with_rest(grid(1, 1))
    sim = Simulation(net, Demand.uniform(net, 0.0))
    sim.advance(rest_orders(sim), 60)
    assert (sim.snapshot(0)["light"] == RED).all()
    m = one_street(60.0, rest=True)
    assert m["arrived"].sum() > 0.9 * m["entered"].sum()
    assert m["waiting_time"].sum() / m["entered"].sum() < 2.0  # nobody has to stop for long


def test_resting_in_red_slows_fast_drivers():
    green, rest = (one_street(60.0, rest=rest) for rest in (False, True))
    assert fast_share(rest) < 0.6 * fast_share(green)


def test_a_light_never_goes_to_rest_in_front_of_someone():
    net = with_rest(grid(1, 1))
    sim = Simulation(net, Demand.uniform(net, 500.0, 100.0), cities=4)
    allowed = []
    for _ in range(300):
        sim.step(rest_orders(sim))
        o = sim.observe()
        allowed.append(
            (o.allowed.numpy()[:, 0, -1] == 1) & (o.phase.numpy()[:, 0] != 2) & (o.changing.numpy()[:, 0] == 0)
        )
    assert np.mean(allowed) < 0.2


def test_clearances_hold_through_the_rest_phase():
    net = with_rest(grid(1, 1))
    sim = Simulation(net, Demand.uniform(net, 60.0, 5.0), cities=8)
    groups, rng = sim.compiled.group_ids[0], np.random.default_rng(0)
    ns, ew = groups.index("NS"), groups.index("EW")
    last = np.full((8, 2), -100)
    for t in range(3000):
        sim.step(random_orders(sim, rng))
        for c in range(8):
            light = sim.snapshot(c)["light"][0]
            on = [light[ns] == GREEN, light[ew] == GREEN]
            for k in (0, 1):
                if on[k]:
                    assert t - last[c, 1 - k] >= 8  # yellow and at least a second of red
                    last[c, k] = t


def test_the_rest_phase_comes_last():
    net = with_rest(grid(1, 1))
    j = net.junctions[0]
    with pytest.raises(ValueError, match="rest in red"):
        replace(net, junctions=(replace(j, phases=j.phases[::-1]),))
    assert with_rest(net) == net

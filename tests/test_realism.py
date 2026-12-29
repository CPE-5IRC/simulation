"""Targets measured on real junctions. Sources are listed in the README."""

from dataclasses import replace

import numpy as np
import pytest
from helpers import make

from tempo_sim import Demand, SimConfig, Simulation, grid
from tempo_sim.core.types import GREEN
from tempo_sim.network.model import Conflict, Edge, Junction, Movement, Network

THROUGH = {"through": 1.0, "right": 0.0, "left": 0.0}


def discharge(config=None, cities=12) -> np.ndarray:
    """Vehicles per lane crossing the stop line, for each half second of a saturated green."""
    net = grid(plan_green=40)
    demand = Demand.uniform(net, 2500, default_split=THROUGH)
    sim = make(demand=demand, cities=cities, config=config, plan_green=40)
    sim.advance(None, 200)
    t, c = sim.compiled.tables, sim.compiled
    first = t["edge_lane0"][c.edge_ids.index("in:J:N")]
    group = c.group_ids[0].index("NS")

    def crossed(s) -> int:
        el = s["element"]
        return ((s["pos"] < s["moved"]) & (el >= c.n_lanes) & np.isin(t["el_from"][el], [first, first + 1])).sum()

    greens: list[list[int]] = []
    before = GREEN
    for _ in range(800):
        sim.step()
        views = [sim.snapshot(e) for e in range(cities)]
        light = views[0]["light"][0, group]  # the plan is the same in every city
        if light == GREEN and before != GREEN:
            greens.append([])
        if light == GREEN and greens:
            greens[-1].append(sum(crossed(s) for s in views))
        before = light
    return np.mean([g[:76] for g in greens if len(g) >= 76], 0) / (2 * cities)


def test_discharge_matches_urban_measurements():
    flow = discharge()
    assert 2.8 <= flow[:20].sum() <= 5.0  # vehicles in the first 10 s
    assert 1200 <= flow[20:].sum() / 28 * 3600 <= 1400  # vehicles per hour of green


def test_isolated_junction_delay_is_close_to_webster():
    """One lane, fixed plan, moderate flow: the case the formula was made for, with drivers who look at the light."""
    cfg = SimConfig()
    attentive = replace(cfg, driver=replace(cfg.driver, distraction_share=0.0))
    saturation = discharge(attentive)
    per_second = saturation[20:].sum() / 28
    lost = 10 - saturation[:20].sum() / per_second  # start-up lost time, about 2 s
    assert 1.0 <= lost <= 3.0

    flow, net = 400.0, grid(lanes=1, crosswalks=False)

    def delay(entries, orders):
        demand = Demand(dict.fromkeys(entries, (flow,)), default_split=THROUGH)
        sim = make(demand=demand, cities=16, config=attentive, lanes=1, crosswalks=False)
        sim.advance(orders, 600)
        start = sim.metrics()
        sim.advance(orders, 2400)
        end = sim.metrics()
        return sim, (end["delay"] - start["delay"]).sum() / (end["entered"] - start["entered"]).sum()

    # The formula only covers the light: remove what drivers lose on an always green road.
    _, open_road = delay(["in:J:N", "in:J:S"], np.zeros((16, 1), int))
    sim, measured = delay(net.entries, None)
    measured -= open_road

    t = sim.compiled.tables
    plan, change = t["plan_green"][0, 0] / 2, t["change_steps"][0, 0, 1] / 2
    cycle, green = 2 * (plan + change), plan - lost + 2.0  # about 2 s of the yellow are used
    q, share = flow / 3600, green / cycle
    x = q / (per_second * share)
    webster = cycle * (1 - share) ** 2 / (2 * (1 - share * x)) + x**2 / (2 * q * (1 - x))
    webster -= 0.65 * (cycle / q**2) ** (1 / 3) * x ** (2 + 5 * share)
    assert 0.8 * webster <= measured <= 1.2 * webster, (measured, open_road, webster)


@pytest.mark.parametrize("main", [200.0, 400.0, 600.0])
def test_capacity_of_a_minor_street_follows_the_highway_capacity_manual(main):
    """Gap acceptance formula, with a critical gap of 6.2 s and a follow-up time of 3.3 s."""
    net = Network(
        "crossing",
        tuple(Edge(e, 1, 150.0, 13.9) for e in ("main", "minor", "ahead", "across")),
        (Junction("j", (0.0, 0.0)),),
        (
            Movement("main", "j", "main", 0, "ahead", 0, "through", 12.0, 13.9),
            Movement("minor", "j", "minor", 0, "across", 0, "through", 12.0, 8.0),
        ),
        (Conflict("minor", "main"),),
    )
    sim = Simulation(net, Demand({"main": (main,), "minor": (1500.0,)}, {}), cities=8)
    sim.advance(None, 300.0)
    before = sim.departures()
    sim.advance(None, 1200.0)
    capacity = 3.0 * (sim.departures() - before)[:, 1].mean()
    flow = main / 3600.0
    expected = 3600.0 * flow * np.exp(-flow * 6.2) / (1.0 - np.exp(-flow * 3.3))
    assert capacity == pytest.approx(expected, rel=0.2)

"""Shared builders. ``perfect_sensors`` removes the sensor defects to test one mechanism at a time."""

from dataclasses import replace

import numpy as np

from tempo_sim import Demand, SimConfig, Simulation, grid


def perfect_sensors(**kwargs) -> SimConfig:
    cfg = SimConfig(**kwargs)
    return replace(cfg, sensor=replace(cfg.sensor, miss_near=0.0, miss_far=0.0, latency=0.0))


def make(rows=1, cols=1, vehicles=500.0, walkers=100.0, cities=4, config=None, demand=None, **network):
    net = grid(rows, cols, **network)
    return Simulation(net, demand or Demand.uniform(net, vehicles, walkers), config, cities=cities)


def random_orders(sim, rng):
    n = sim.compiled.tables["n_phases"]
    return rng.integers(0, n, (sim.cities, len(n)))


def conflict_pairs(sim):
    """Element indices of the conflicting movements."""
    t = sim.compiled.tables
    return np.array([
        (m, o)
        for m in range(sim.compiled.n_lanes, sim.compiled.n_elements)
        for o in t["conf_other"][t["conf0"][m] : t["conf0"][m + 1]]
    ])  # fmt: skip

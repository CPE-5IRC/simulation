"""Energy of the trips, distracted drivers and demand that changes every day."""

from dataclasses import replace

import numpy as np
import pytest
from helpers import make

from tempo_sim import Demand, SimConfig, Simulation, grid


def per_100km(m):
    """Litres of petrol and kWh."""
    distance = m["distance"].sum() / 1e5
    return m["petrol"].sum() / 32.2 / distance, m["electricity"].sum() / 3.6 / distance


def test_consumption_is_plausible_and_grows_with_stops():
    """A car uses about 4 to 5 l/100 km at a steady 50 km/h, and close to twice as much in busy streets."""
    net = grid(1, 1, crosswalks=False)
    free = Simulation(
        net, Demand({"in:J:N": (100.0,)}, default_split={"through": 1.0, "right": 0.0, "left": 0.0}), cities=4
    )
    free.advance(np.zeros((4, 1), int), 1200)
    busy = make(vehicles=600.0, cities=4)
    busy.advance(None, 1200)
    (petrol, power), (petrol_busy, power_busy) = per_100km(free.metrics()), per_100km(busy.metrics())
    assert 3.0 < petrol < 6.0 and 7.0 < power < 16.0
    assert petrol_busy > 1.4 * petrol and power_busy > power


def test_distracted_drivers_start_late():
    def arrived(share):
        cfg = SimConfig()
        sim = make(vehicles=1500.0, cities=8, config=replace(cfg, driver=replace(cfg.driver, distraction_share=share)))
        sim.advance(None, 1800)
        return sim.metrics()["arrived"].sum()

    assert 0.75 * arrived(0.0) < arrived(0.5) < 0.98 * arrived(0.0)


def test_every_day_has_its_own_demand():
    net = grid(1, 1)
    asked = {}
    for variation in (0.0, 0.3):
        sim = Simulation(net, replace(Demand.uniform(net, 400.0), variation=variation), cities=64)
        sim.advance(None, 900)
        m = sim.metrics()
        asked[variation] = m["entered"] + m["outside"]
    assert asked[0.3].mean() == pytest.approx(asked[0.0].mean(), rel=0.08)
    assert asked[0.3].std() > 1.5 * asked[0.0].std()

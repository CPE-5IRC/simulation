import numpy as np
from helpers import make, random_orders

from tempo_sim import SimConfig
from tempo_sim.core.types import GREEN, RED, YELLOW


def lights(sim, orders, steps):
    """Light of every group at every step, ``[step, city, junction, group]``."""
    out = []
    for _ in range(steps):
        sim.step(orders() if callable(orders) else orders)
        out.append(np.stack([sim.snapshot(c)["light"] for c in range(sim.cities)]))
    return np.array(out)


def test_clearances_hold_under_random_orders():
    sim = make(vehicles=600, walkers=200, protected_left=True)
    rng = np.random.default_rng(0)
    seq = lights(sim, lambda: random_orders(sim, rng), 2400)[:, :, 0]
    groups = sim.compiled.group_ids[0]
    ns, ew, walk_ns = (groups.index(g) for g in ("NS", "EW", "walk-NS"))
    assert not ((seq[..., ns] != RED) & (seq[..., ew] != RED)).any()
    assert not ((seq[..., walk_ns] == GREEN) & (seq[..., ew] != RED)).any()
    for city in range(sim.cities):
        for g in range(len(groups)):
            line = seq[:, city, g]
            cut = np.flatnonzero(np.diff(line)) + 1
            for part in np.split(line, cut)[1:-1]:
                if part[0] == YELLOW:
                    assert len(part) == 6
                if part[0] == GREEN:
                    assert len(part) >= (28 if g == walk_ns else 12)  # 14 m at 1 m/s, or 6 s
        # Pedestrians have the time to finish before the conflicting green.
        end = np.flatnonzero((seq[:-1, city, walk_ns] == GREEN) & (seq[1:, city, walk_ns] == RED))
        for t in end:
            assert not (seq[t + 1 : t + 1 + 30, city, ew] == GREEN).any()


def test_watchdog_falls_back_then_recovers():
    sim = make(vehicles=0.0, walkers=0.0, cities=1)
    hold = np.zeros((1, 1), int)
    sim.advance(hold, 120)
    assert sim.observe().phase.numpy()[0, 0] == 0  # nobody waits: the order is obeyed
    sim.advance(None, 4)
    assert sim.observe().fallback.numpy()[0, 0] == 0
    sim.advance(None, 60)
    assert sim.observe().fallback.numpy()[0, 0] == 1
    sim.advance(hold, 29)
    assert sim.observe().fallback.numpy()[0, 0] == 1
    sim.advance(hold, 2)
    assert sim.observe().fallback.numpy()[0, 0] == 0


def test_invalid_and_early_orders_are_refused():
    sim = make(vehicles=0.0, walkers=0.0, cities=1)
    sim.step([[7]])
    sim.step([[1]])  # before the minimum green
    assert sim.metrics()["refused_orders"][0] == 2
    assert sim.observe().phase.numpy()[0, 0] == 0


def test_nobody_waits_beyond_the_limits():
    for kwargs in ({}, {"protected_left": True}):
        sim = make(vehicles=600, walkers=150, cities=8, **kwargs)
        hold = np.zeros((8, 1), int)
        worst = np.zeros(len(sim.compiled.group_ids[0]))
        for _ in range(1500):
            sim.step(hold)
            worst = np.maximum(worst, np.max([sim.snapshot(c)["wait"][0] for c in range(8)], 0))
        walk = np.array(["walk" in g for g in sim.compiled.group_ids[0]])
        assert worst[~walk].max() / 2 <= 120
        assert worst[walk].max() / 2 <= 90
        assert sim.metrics()["forced_changes"].min() > 0


def test_timings_scale_with_the_step():
    for dt in (0.25, 1.0):
        sim = make(vehicles=0.0, walkers=0.0, cities=1, config=SimConfig(dt=dt))
        seq = lights(sim, None, round(80 / dt))[:, 0, 0]
        ns = sim.compiled.group_ids[0].index("NS")
        assert (seq[:, ns] == YELLOW).sum() * dt == 3.0

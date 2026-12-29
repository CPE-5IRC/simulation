"""Reference signal plans: what a city without adaptive control would run.

Every junction has the same cycle. Greens follow the busiest lane of each phase. Offsets between
junctions minimise the delay of platoons, estimated by a queue over one cycle on every street
between two lights, as in TRANSYT (Robertson, 1969).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, replace

import numpy as np

from ..config import SimConfig
from ..core.types import GREEN
from ..network.compiled import CompiledNetwork, compile_network
from ..network.model import Network


@dataclass(frozen=True)
class PlanConfig:
    cycle: float = 80.0  # s
    offsets: bool = True  # coordinate the junctions, otherwise all start together
    saturation: float = 1300.0  # vehicles per hour and per lane at green
    starts: int = 20  # random starts of the search


def fit_plans(net: Network, turns: dict[tuple[str, str], float], sim: SimConfig, cfg: PlanConfig) -> Network:
    """Greens and offsets for the given flows, in vehicles per hour from street to street."""
    load = _lane_flows(net, turns)
    t = compile_network(net, sim).tables
    junctions = []
    for k, j in enumerate(net.junctions):
        n = len(j.phases)
        if n < 2:
            junctions.append(j)
            continue
        need = np.array([max((load[j.id, g] for g in p.green if (j.id, g) in load), default=0.0) for p in j.phases])
        lost = sum(int(t["change_steps"][k, a, (a + 1) % n]) + 1 for a in range(n))
        greens = _split(sim.steps(cfg.cycle) - lost, t["min_green"][k, :n], need) * sim.dt
        phases = tuple(replace(p, plan_green=float(g)) for p, g in zip(j.phases, greens, strict=True))
        junctions.append(replace(j, phases=phases))
    net = replace(net, junctions=tuple(junctions))
    if not cfg.offsets:
        return net
    offsets = _coordinate(list(_links(compile_network(net, sim), turns, sim, cfg)), cfg.starts)
    return replace(net, junctions=tuple(replace(j, plan_offset=offsets.get(j.id, 0) * sim.dt) for j in net.junctions))


def _lane_flows(net: Network, turns: dict[tuple[str, str], float]) -> dict[tuple[str, str], float]:
    """Vehicles per hour on the busiest lane of every signal group, by junction and group."""
    shared = Counter((m.from_edge, m.to_edge) for m in net.movements)
    lanes: dict[tuple[str, str, str, int], float] = defaultdict(float)
    for m in net.movements:
        if m.group:
            turn = m.from_edge, m.to_edge
            lanes[m.junction, m.group, m.from_edge, m.from_lane] += turns.get(turn, 0.0) / shared[turn]
    busiest: dict[tuple[str, str], float] = defaultdict(float)
    for (junction, group, *_), flow in lanes.items():
        busiest[junction, group] = max(busiest[junction, group], flow)
    return busiest


def _split(steps: int, shortest: np.ndarray, need: np.ndarray) -> np.ndarray:
    """Shares ``steps`` in proportion to ``need``, each part keeping its minimum."""
    out = shortest.astype(int)
    free = need > 0
    while free.any():
        room = steps - out[~free].sum()
        share = np.floor(room * need / need[free].sum()).astype(int)
        short = free & (share < shortest)
        if not short.any():
            out[free] = share[free]
            out[np.argmax(need)] += max(0, steps - out.sum())
            break
        free &= ~short
    return out


@dataclass(frozen=True)
class _Link:
    """Traffic from one light to the next."""

    up: str
    down: str
    delay: np.ndarray  # for each number of steps the downstream plan is ahead


def _links(
    compiled: CompiledNetwork, turns: dict[tuple[str, str], float], sim: SimConfig, cfg: PlanConfig
) -> Iterator[_Link]:
    """One link per street and per light that feeds it."""
    net, size = compiled.network, sim.steps(cfg.cycle)
    lights = {j.id: _lights(compiled, k, size) for k, j in enumerate(net.junctions) if len(j.phases) > 1}
    source = {(m.from_edge, m.to_edge): m for m in net.movements}
    ends = {m.from_edge: m for m in net.movements}
    arriving: dict[tuple[str, str], np.ndarray] = defaultdict(lambda: np.zeros(size))  # by street and upstream light
    for (a, b), flow in turns.items():
        up, down = source[a, b], ends.get(b)
        if flow > 0 and down and up.junction in lights and down.junction in lights and up.junction != down.junction:
            green = lights[up.junction][up.group]
            arriving[b, up.junction] += green * flow * cfg.cycle / 3600 / max(green.sum(), 1)
    edges = {e.id: e for e in net.edges}
    for (b, up), profile in arriving.items():
        street, down = edges[b], ends[b]
        leaving = lights[down.junction][down.group] * street.lanes * cfg.saturation / 3600 * sim.dt
        room = street.lanes * street.length / 7.0  # vehicles that fit in the street
        platoon = np.roll(profile, sim.steps(street.length / street.speed))
        yield _Link(up, down.junction, _delays(platoon, leaving, room))


def _coordinate(links: list[_Link], starts: int) -> dict[str, int]:
    """Offsets, in steps, found by moving one junction at a time from several random plans."""
    if not links:
        return {}
    names = sorted({x for link in links for x in (link.up, link.down)})
    up, down = (np.array([names.index(getattr(link, side)) for link in links]) for side in ("up", "down"))
    delay = np.stack([link.delay for link in links])
    rows, size = np.arange(len(links)), delay.shape[1]
    every = np.arange(size)
    fed, feeds = ([np.flatnonzero(side == i)[:, None] for i in range(len(names))] for side in (down, up))
    rng, best, found = np.random.default_rng(0), np.inf, np.zeros(len(names), int)
    for start in range(starts):
        at = rng.integers(0, size, len(names)) if start else found.copy()
        cost, last = delay[rows, (at[down] - at[up]) % size].sum(), np.inf
        while cost < last - 1e-6:
            for i in rng.permutation(len(names)):
                total = delay[fed[i], (every - at[up[fed[i]]]) % size].sum(0)
                total += delay[feeds[i], (at[down[feeds[i]]] - every) % size].sum(0)
                at[i] = total.argmin()
            last, cost = cost, delay[rows, (at[down] - at[up]) % size].sum()
        if cost < best:
            best, found = cost, at
    return dict(zip(names, found.tolist(), strict=True))


def _lights(compiled: CompiledNetwork, j: int, size: int) -> dict[str, np.ndarray]:
    """Green of every group at each step of the cycle, for a plan that starts with its first phase."""
    t, groups = compiled.tables, compiled.group_ids[j]
    n = len(compiled.network.junctions[j].phases)
    out, step = np.zeros((len(groups), size)), 0
    for a in range(n):
        b = (a + 1) % n
        hold = int(t["plan_green"][j, a]) + 1
        change = int(t["change_steps"][j, a, b])
        for g in np.flatnonzero(t["phase_green"][j, a, : len(groups)] == GREEN):
            stays = change if t["phase_green"][j, b, g] == GREEN else int(t["hold_steps"][j, a, b, g])
            out[g, np.arange(step, step + hold + stays) % size] = 1.0
        step += hold + change
    return dict(zip(groups, out, strict=True))


def _delays(arriving: np.ndarray, leaving: np.ndarray, room: float) -> np.ndarray:
    """Vehicles waiting, summed over a cycle, when the light downstream is 0, 1, 2... steps ahead.

    Vehicles that no longer fit in the street count ten times: they block the junction upstream.
    """
    size = len(arriving)
    shift = np.arange(size)
    queue, total = np.zeros(size), np.zeros(size)
    for step in range(3 * size):  # the first cycles fill the queue
        # A plan with offset ``o`` is ``o`` steps ahead, so it shows at ``step`` its light of ``step + o``.
        queue = np.maximum(0.0, queue + arriving[step % size] - leaving[(step + shift) % size])
        if step >= 2 * size:
            total += queue + 10.0 * np.maximum(0.0, queue - room)
    return total

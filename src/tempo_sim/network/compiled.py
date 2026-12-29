"""Turns a :class:`Network` into flat integer and float tables shared by every simulated city."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from ..config import SimConfig
from .model import Network

CELL = 4.0  # m, shorter than any vehicle so that a cell holds at most one front bumper


@dataclass(frozen=True)
class CompiledNetwork:
    """Elements are road lanes first, then movements. ``*_ids`` give the order of the axes."""

    network: Network
    edge_ids: list[str]
    movement_ids: list[str]
    group_ids: list[list[str]]  # per junction
    tables: dict[str, np.ndarray]

    @property
    def n_lanes(self) -> int:
        return len(self.tables["lane_nm"])

    @property
    def n_elements(self) -> int:
        return len(self.tables["el_len"])


def compile_network(net: Network, cfg: SimConfig) -> CompiledNetwork:
    if cfg.vehicle.length - 1.5 * cfg.vehicle.length_std < CELL:
        raise ValueError(f"vehicles must be longer than {CELL} m")
    edges = {e.id: i for i, e in enumerate(net.edges)}
    junctions = {j.id: i for i, j in enumerate(net.junctions)}
    walks = {c.id: i for i, c in enumerate(net.crosswalks)}
    lane0 = np.cumsum([0] + [e.lanes for e in net.edges]).astype(int)
    n_lanes = int(lane0[-1])
    # Movements leaving the same lane are contiguous.
    movements = sorted(net.movements, key=lambda m: (lane0[edges[m.from_edge]] + m.from_lane, m.id))
    element = {m.id: n_lanes + i for i, m in enumerate(movements)}
    n_el = n_lanes + len(movements)
    t: dict[str, np.ndarray] = {}

    def ints(n, fill=-1):
        return np.full(n, fill, np.int32)

    t["el_len"] = np.zeros(n_el, np.float32)
    t["el_speed"] = np.zeros(n_el, np.float32)
    for key in ("el_edge", "el_from", "el_to", "el_junction", "el_group"):
        t[key] = ints(n_el)
    t["lane_m0"], t["lane_nm"] = ints(n_lanes, 0), ints(n_lanes, 0)
    t["edge_lane0"], t["edge_lanes"] = lane0[:-1].astype(np.int32), np.diff(lane0).astype(np.int32)

    for e in net.edges:
        i = edges[e.id]
        lanes = slice(lane0[i], lane0[i + 1])
        t["el_len"][lanes], t["el_speed"][lanes], t["el_edge"][lanes] = e.length, e.speed, i

    # Signal groups and phases, padded to the largest junction.
    group_ids = [sorted({g for p in j.phases for g in p.green}) for j in net.junctions]
    nj = len(net.junctions)
    np_, ng = max([1, *(len(j.phases) for j in net.junctions)]), max([1, *map(len, group_ids)])
    t["phase_green"] = np.zeros((nj, np_, ng), np.int32)
    t["n_phases"] = np.array([len(j.phases) for j in net.junctions], np.int32)
    t["n_plan"] = np.zeros(nj, np.int32)
    t["rest"] = np.full(nj, -1, np.int32)
    t["n_groups"] = np.array([len(g) for g in group_ids], np.int32)
    t["group_ped"] = np.zeros((nj, ng), np.int32)
    t["group_phase"] = np.zeros((nj, ng), np.int32)
    t["min_green"] = np.zeros((nj, np_), np.int32)
    t["plan_green"] = np.zeros((nj, np_), np.int32)
    t["plan_phase"] = np.zeros(nj, np.int32)  # where the plan starts
    t["plan_timer"] = np.zeros(nj, np.int32)
    t["change_steps"] = np.zeros((nj, np_, np_), np.int32)
    t["hold_steps"] = np.zeros((nj, np_, np_, ng), np.int32)

    for k, m in enumerate(movements):
        i = n_lanes + k
        j = junctions[m.junction]
        t["el_len"][i], t["el_speed"][i], t["el_junction"][i] = m.length, m.speed, j
        a = lane0[edges[m.from_edge]] + m.from_lane
        t["el_from"][i], t["el_to"][i] = a, lane0[edges[m.to_edge]] + m.to_lane
        t["el_junction"][lane0[edges[m.from_edge]] : lane0[edges[m.from_edge] + 1]] = j
        if m.group is not None:
            t["el_group"][i] = group_ids[j].index(m.group)
        if t["lane_nm"][a] == 0:
            t["lane_m0"][a] = i
        t["lane_nm"][a] += 1

    # Drivers choose their speed in the streets, curves impose it inside a junction.
    limits, ratios = zip(*sorted(cfg.driver.free_speed), strict=True)
    t["el_free"] = t["el_speed"].copy()
    t["el_free"][:n_lanes] *= np.interp(t["el_speed"][:n_lanes] * 3.6, limits, ratios).astype(np.float32)

    # Conflicts, listed for both movements. ``yield`` is 1 on the side that gives way.
    lists: list[list[tuple[int, int]]] = [[] for _ in range(n_el)]
    for c in net.conflicts:
        lists[element[c.yields]].append((element[c.over], 1))
        lists[element[c.over]].append((element[c.yields], 0))
    t["conf0"] = np.cumsum([0] + [len(x) for x in lists]).astype(np.int32)
    flat = [x for items in lists for x in items] or [(-1, 0)]
    t["conf_other"] = np.array([x[0] for x in flat], np.int32)
    t["conf_yield"] = np.array([x[1] for x in flat], np.int32)

    # Conflicting movements enter an uncontrolled conflict in turn: the first turn no rival has.
    t["el_turn"], t["el_turns"] = np.zeros(n_el, np.int32), np.ones(n_el, np.int32)
    turns = np.ones(len(net.junctions), np.int32)
    for i in range(n_lanes, n_el):
        rivals = {int(t["el_turn"][other]) for other, _ in lists[i] if other < i}
        t["el_turn"][i] = next(k for k in range(n_el) if k not in rivals)
        j = t["el_junction"][i]
        turns[j] = max(turns[j], t["el_turn"][i] + 1)
    t["el_turns"][n_lanes:] = turns[t["el_junction"][n_lanes:]]

    t["el_walk"] = ints(n_el)
    for m in movements:
        if m.crosswalk is not None:
            t["el_walk"][element[m.id]] = walks[m.crosswalk]
    t["walk_len"] = np.array([c.length for c in net.crosswalks] or [1.0], np.float32)
    t["walk_junction"] = np.array([junctions[c.junction] for c in net.crosswalks] or [0], np.int32)
    t["walk_group"] = np.array(
        [group_ids[junctions[c.junction]].index(c.group) if c.group else -1 for c in net.crosswalks] or [-1],
        np.int32,
    )

    _signals(net, cfg, group_ids, t)

    # Following edges, for route choice.
    follow: list[dict[int, str]] = [{} for _ in net.edges]
    for m in movements:
        follow[edges[m.from_edge]].setdefault(edges[m.to_edge], m.turn)
    t["edge_n0"] = np.cumsum([0] + [len(f) for f in follow]).astype(np.int32)
    t["next_edge"] = np.array([e for f in follow for e in f] or [-1], np.int32)

    length = np.ceil(t["el_len"] / CELL).astype(np.int32) + 1
    t["el_cell0"] = np.cumsum(np.concatenate([[0], length])).astype(np.int32)
    return CompiledNetwork(net, list(edges), [m.id for m in movements], group_ids, t)


def _signals(net: Network, cfg: SimConfig, group_ids: list[list[str]], t: dict[str, np.ndarray]) -> None:
    """Minimum greens and change times between every pair of phases."""
    s = cfg.signal
    by_id = {m.id: m for m in net.movements}
    for j, junction in enumerate(net.junctions):
        groups = group_ids[j]
        walk_time = {g: 0.0 for g in groups}
        for c in net.crosswalks:
            if c.junction == junction.id and c.group:
                t["group_ped"][j, groups.index(c.group)] = 1
                walk_time[c.group] = max(walk_time[c.group], c.length / s.pedestrian_speed)
        longest = {g: 0.0 for g in groups}
        for m in net.movements:
            if m.junction == junction.id and m.group:
                longest[m.group] = max(longest[m.group], m.length)
        clash = set()
        for c in net.conflicts:
            a, b = by_id[c.yields], by_id[c.over]
            if a.junction == junction.id and a.group and b.group:
                clash |= {(a.group, b.group), (b.group, a.group)}

        for k, p in enumerate(junction.phases):
            green = max([s.min_green, *(walk_time[g] for g in p.green)]) if p.green else 0.0
            t["min_green"][j, k] = cfg.steps(green)
            t["plan_green"][j, k] = cfg.steps(max(green, p.plan_green))
            for g in p.green:
                t["phase_green"][j, k, groups.index(g)] = 1
        for a, pa in enumerate(junction.phases):
            for b, pb in enumerate(junction.phases):
                if a == b:
                    continue
                need = {}
                for g in set(pa.green) - set(pb.green):
                    if walk_time[g] > 0:
                        need[g] = walk_time[g] + s.pedestrian_margin
                    elif not pb.green or any((g, h) in clash or walk_time[h] > 0 for h in pb.green):
                        need[g] = s.yellow + longest[g] / s.clearance_speed
                    else:
                        need[g] = s.yellow
                total = max([1, *(cfg.steps(x) for x in need.values())])
                t["change_steps"][j, a, b] = total
                # Vehicles keep their green while pedestrians, who need more time, finish crossing.
                for g, x in need.items():
                    t["hold_steps"][j, a, b, groups.index(g)] = total - cfg.steps(x)
        for g, gid in enumerate(groups):
            t["group_phase"][j, g] = next(k for k, p in enumerate(junction.phases) if gid in p.green)
        t["n_plan"][j] = n = sum(bool(p.green) for p in junction.phases)
        t["rest"][j] = n if n < len(junction.phases) else -1
        if n > 1:
            _start_plan(t, j, n, cfg.steps(junction.plan_offset))
            # One full cycle at minimum greens must fit in the longest allowed wait.
            cycle = cfg.dt * sum(t["min_green"][j, k] + t["change_steps"][j, k, (k + 1) % n] for k in range(n))
            if cycle > s.max_wait:
                raise ValueError(
                    f"junction {junction.id}: shortest cycle {cycle:.0f} s exceeds the {s.max_wait:.0f} s limit"
                )


def _start_plan(t: dict[str, np.ndarray], j: int, n: int, position: int) -> None:
    """Phase and time spent in it at a given position of the plan. Negative while it is not green yet."""
    ends = np.cumsum([t["plan_green"][j, k] + t["change_steps"][j, k, (k + 1) % n] + 1 for k in range(n)])
    position %= int(ends[-1])
    k = int(np.searchsorted(ends, position, side="right"))
    position -= int(ends[k - 1]) if k else 0
    if position > t["plan_green"][j, k]:
        position -= int(ends[k] - (ends[k - 1] if k else 0))
        k = (k + 1) % n
    t["plan_phase"][j], t["plan_timer"][j] = k, position


def next_hops(compiled: CompiledNetwork, closed: frozenset[int] = frozenset()) -> np.ndarray:
    """``[exit, edge]`` -> following edge on the fastest open path, or -1."""
    t, exits = compiled.tables, compiled.network.exits
    n = len(compiled.edge_ids)
    cost = np.array([e.length / e.speed for e in compiled.network.edges])
    out = np.full((max(1, len(exits)), n), -1, np.int32)
    for d, target in enumerate(exits):
        dist = np.full(n, math.inf)
        dist[compiled.edge_ids.index(target)] = 0.0
        for _ in range(n):
            changed = False
            for e in range(n):
                for k in range(t["edge_n0"][e], t["edge_n0"][e + 1]):
                    f = t["next_edge"][k]
                    if f in closed or dist[f] + cost[f] + 5.0 >= dist[e]:
                        continue
                    dist[e], out[d, e], changed = dist[f] + cost[f] + 5.0, f, True
            if not changed:
                break
    return out

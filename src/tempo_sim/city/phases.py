"""Signal phases and crosswalks deduced from the geometry of a junction.

Real signal plans are not published. Opposite approaches share a phase, other approaches get their
own, and pedestrians cross while no vehicle comes straight at them.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable
from dataclasses import replace

from ..geometry import LANE_WIDTH, heading, turn_angle
from ..network.model import Crosswalk, Edge, Junction, Movement, Network, Phase


def add_signals(net: Network, controlled: set[str], divided: set[str], cycle: float) -> Network:
    """Adds lights and crosswalks to the ``controlled`` junctions.

    Streets in ``divided`` have a refuge between their two directions, so pedestrians cross in two steps.
    """
    edges = {e.id: e for e in net.edges}
    by_junction = defaultdict(list)
    for m in net.movements:
        by_junction[m.junction].append(m)
    crossing = {frozenset((c.yields, c.over)) for c in net.conflicts}
    movements, junctions, crosswalks = [], [], []
    for j in net.junctions:
        ours = by_junction[j.id]
        if j.id not in controlled:
            movements += ours
            junctions.append(j)
            continue
        stages = _stages(ours, edges, crossing)
        ours, walks, phases = _phases(j, ours, stages, edges, divided, cycle)
        movements += ours
        crosswalks += walks
        junctions.append(replace(j, phases=phases))
    return replace(net, junctions=tuple(junctions), movements=tuple(movements), crosswalks=tuple(crosswalks))


def _stages(movements: list[Movement], edges: dict[str, Edge], crossing: set[frozenset[str]]) -> list[set[str]]:
    """Approaches that may be green together: opposite ones first, then those that never meet."""
    approaches = sorted({m.from_edge for m in movements})
    every = {a: [m.id for m in movements if m.from_edge == a] for a in approaches}
    through = {a: [m.id for m in movements if m.from_edge == a and m.turn == "through"] for a in approaches}

    def compatible(a: str, b: str) -> bool:
        return not any(frozenset((x, y)) in crossing for x in through[a] for y in through[b])

    def strangers(a: str, b: str) -> bool:
        return not any(frozenset((x, y)) in crossing for x in every[a] for y in every[b])

    def apart(a: str, b: str) -> float:
        return abs(turn_angle(heading(edges[a].shape, end=True), heading(edges[b].shape, end=True)))

    stages = [{a} for a in approaches]

    def join(a: str, b: str, allowed: Callable[[str, str], bool]) -> None:
        sa, sb = (next(s for s in stages if x in s) for x in (a, b))
        if sa is not sb and all(allowed(x, y) for x in sa for y in sb):
            stages.remove(sb)
            sa |= sb

    pairs = [(abs(apart(a, b) - 180), a, b) for i, a in enumerate(approaches) for b in approaches[i + 1 :]]
    pairs += [(apart(a, b), a, b) for _, a, b in pairs]  # parallel approaches too
    for gap, a, b in sorted(pairs):
        join(a, b, compatible if gap <= 40 else strangers)
    return stages


def _phases(
    j: Junction,
    movements: list[Movement],
    stages: list[set[str]],
    edges: dict[str, Edge],
    divided: set[str],
    cycle: float,
) -> tuple[list[Movement], list[Crosswalk], tuple[Phase, ...]]:
    names = [chr(ord("A") + k) for k in range(len(stages))]
    stage_of = {a: name for name, stage in zip(names, stages, strict=True) for a in stage}
    arms = [part for arm in _arms(movements, edges) for part in ([[e] for e in arm] if divided >= set(arm) else [arm])]
    walks, over = [], {}
    for k, arm in enumerate(arms):
        # Vehicles leave or enter straight through this crosswalk during these phases.
        busy = {stage_of[e] for e in arm if e in stage_of}
        busy |= {stage_of[m.from_edge] for m in movements if m.to_edge in arm and m.turn == "through"}
        free = [n for n in names if n not in busy]
        length = LANE_WIDTH * sum(edges[e].lanes for e in arm)
        walks.append(Crosswalk(f"{j.id}:walk:{k}", j.id, arm[0], length, "walk-" + ("".join(free) or "only")))
        over |= {e: walks[-1] for e in arm}
    if any(w.group == "walk-only" for w in walks) or len(stages) == 1:
        names.append("walk")
    groups = {w.group for w in walks}

    def green(name: str) -> tuple[str, ...]:
        if name == "walk":
            return tuple(sorted(groups))
        return (name, *sorted(g for g in groups if g != "walk-only" and name in g.removeprefix("walk-")))

    share = math.floor(cycle / len(names))
    phases = tuple(Phase(n, green(n), 8.0 if n == "walk" else share) for n in names)
    movements = [
        replace(m, group=stage_of[m.from_edge], crosswalk=None if m.turn == "through" else over[m.to_edge].id)
        for m in movements
    ]
    return movements, walks, phases


def _arms(movements: list[Movement], edges: dict[str, Edge]) -> list[list[str]]:
    """Streets around the junction: an approach and the exit beside it are one arm."""
    arriving = sorted({m.from_edge for m in movements})
    leaving = sorted({m.to_edge for m in movements})
    arms = []
    for a in arriving:
        back = [
            (math.dist(edges[a].shape[-1], edges[b].shape[0]), b)
            for b in leaving
            if abs(turn_angle(heading(edges[a].shape, end=True), heading(edges[b].shape, end=False))) > 145
        ]
        if back and min(back)[0] < 25:
            arms.append([a, min(back)[1]])
            leaving.remove(min(back)[1])
        else:
            arms.append([a])
    return arms + [[b] for b in leaving]

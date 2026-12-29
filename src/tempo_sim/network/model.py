"""Road network description. Plain data, readable and serialisable, with no simulation logic."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path

Point = tuple[float, float]
LANE_WIDTH = 3.2  # m, used for shapes and crosswalks


@dataclass(frozen=True)
class Edge:
    """One direction of a street. Lane 0 is the rightmost lane."""

    id: str
    lanes: int
    length: float
    speed: float  # m/s
    shape: tuple[Point, ...] = ()
    name: str = ""
    kind: str = ""  # class of street, such as primary or residential


@dataclass(frozen=True)
class Movement:
    """A path through a junction, from one lane to another."""

    id: str
    junction: str
    from_edge: str
    from_lane: int
    to_edge: str
    to_lane: int
    turn: str  # "through", "left", "right"
    length: float
    speed: float
    group: str | None = None  # signal group, None when the movement has no light
    crosswalk: str | None = None  # crossed when leaving the junction, pedestrians go first


@dataclass(frozen=True)
class Conflict:
    """Two movements that cannot be used together. ``yields`` gives way to ``over``."""

    yields: str
    over: str


@dataclass(frozen=True)
class Crosswalk:
    id: str
    junction: str
    edge: str
    length: float
    group: str | None = None


@dataclass(frozen=True)
class Phase:
    id: str
    green: tuple[str, ...]  # signal groups. None in the rest phase, which must be the last one
    plan_green: float  # duration in the local fixed plan, s


@dataclass(frozen=True)
class Junction:
    id: str
    position: Point
    phases: tuple[Phase, ...] = ()
    plan_offset: float = 0.0  # time already spent in the fixed plan when the city starts, s


@dataclass(frozen=True)
class Network:
    id: str
    edges: tuple[Edge, ...]
    junctions: tuple[Junction, ...]
    movements: tuple[Movement, ...]
    conflicts: tuple[Conflict, ...] = ()
    crosswalks: tuple[Crosswalk, ...] = ()

    def __post_init__(self) -> None:
        validate(self)

    @property
    def entries(self) -> list[str]:
        """Edges where traffic enters the network."""
        reached = {m.to_edge for m in self.movements}
        return [e.id for e in self.edges if e.id not in reached]

    @property
    def exits(self) -> list[str]:
        left = {m.from_edge for m in self.movements}
        return [e.id for e in self.edges if e.id not in left]

    @property
    def lanes(self) -> list[tuple[str, int]]:
        """Every (edge, lane), in the order used by the simulation and its sensors."""
        return [(e.id, k) for e in self.edges for k in range(e.lanes)]

    @property
    def neighbours(self) -> list[tuple[str, str]]:
        """Junctions (from, to) linked by an edge."""
        start = {m.from_edge: m.junction for m in self.movements}
        links = {(m.junction, start[m.to_edge]) for m in self.movements if m.to_edge in start}
        return sorted((a, b) for a, b in links if a != b)

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(asdict(self), indent=1))

    @staticmethod
    def load(path: str | Path) -> Network:
        raw = json.loads(Path(path).read_text())

        def tup(value):
            return tuple(tup(v) for v in value) if isinstance(value, list) else value

        def make(cls, items):
            return tuple(cls(**{k: tup(v) for k, v in item.items()}) for item in items)

        return Network(
            id=raw["id"],
            edges=make(Edge, raw["edges"]),
            junctions=tuple(
                Junction(j["id"], tup(j["position"]), make(Phase, j["phases"]), j.get("plan_offset", 0.0))
                for j in raw["junctions"]
            ),
            movements=make(Movement, raw["movements"]),
            conflicts=make(Conflict, raw["conflicts"]),
            crosswalks=make(Crosswalk, raw["crosswalks"]),
        )


def _index(items, what: str) -> dict:
    out = {i.id: i for i in items}
    if len(out) != len(items):
        raise ValueError(f"duplicate {what} id")
    return out


def with_rest(net: Network) -> Network:
    """The same network, whose signals may also rest in red until someone comes."""
    rest = Phase("rest", (), 0.0)
    junctions = [replace(j, phases=(*j.phases, rest)) if j.phases and j.phases[-1].green else j for j in net.junctions]
    return replace(net, junctions=tuple(junctions))


def validate(net: Network) -> None:
    """Refuse a network the simulation could not run safely."""
    edges, junctions = _index(net.edges, "edge"), _index(net.junctions, "junction")
    movements, crosswalks = _index(net.movements, "movement"), _index(net.crosswalks, "crosswalk")
    for e in net.edges:
        if e.lanes < 1 or e.length < 20 or e.speed <= 0:
            raise ValueError(f"edge {e.id}: needs a lane, at least 20 m and a positive speed")
    ends: dict[str, str] = {}
    for m in net.movements:
        if m.junction not in junctions or m.from_edge not in edges or m.to_edge not in edges:
            raise ValueError(f"movement {m.id}: unknown junction or edge")
        if not (0 <= m.from_lane < edges[m.from_edge].lanes and 0 <= m.to_lane < edges[m.to_edge].lanes):
            raise ValueError(f"movement {m.id}: unknown lane")
        if m.length < 8:
            raise ValueError(f"movement {m.id}: shorter than 8 m")
        if ends.setdefault(m.from_edge, m.junction) != m.junction:
            raise ValueError(f"edge {m.from_edge} ends at two junctions")
        if m.crosswalk is not None and m.crosswalk not in crosswalks:
            raise ValueError(f"movement {m.id}: unknown crosswalk")
    used_lanes = {(m.from_edge, m.from_lane) for m in net.movements}
    for edge, lane in net.lanes:
        if edge in ends and (edge, lane) not in used_lanes:
            raise ValueError(f"edge {edge}: lane {lane} leads nowhere")
    pairs = set()
    for c in net.conflicts:
        if c.yields not in movements or c.over not in movements or c.yields == c.over:
            raise ValueError(f"invalid conflict {c}")
        pair = frozenset((c.yields, c.over))
        if pair in pairs:
            raise ValueError(f"conflict declared twice: {sorted(pair)}")
        pairs.add(pair)
    for j in net.junctions:
        _index(j.phases, f"phase in {j.id}")
        if any(not p.green for p in j.phases[:-1]) or (j.phases and not j.phases[0].green):
            raise ValueError(f"junction {j.id}: only the last phase may rest in red, after another one")
        ours = [m for m in net.movements if m.junction == j.id]
        walks = [c for c in net.crosswalks if c.junction == j.id]
        used = {x.group for x in [*ours, *walks] if x.group is not None}
        served = {g for p in j.phases for g in p.green}
        if used != served:
            raise ValueError(f"junction {j.id}: groups and phases do not match: {sorted(used ^ served)}")
        for p in j.phases:
            for c in net.conflicts:
                a, b = movements[c.yields], movements[c.over]
                if a.junction != j.id or a.group not in p.green or b.group not in p.green:
                    continue
                if a.turn == "through" and b.turn == "through" and a.from_edge != b.from_edge:
                    raise ValueError(f"junction {j.id}, phase {p.id}: {a.id} and {b.id} are both green")
            for w in walks:
                if w.group in p.green and any(m.from_edge == w.edge and m.group in p.green for m in ours):
                    raise ValueError(f"junction {j.id}, phase {p.id}: crosswalk {w.id} faces a green")

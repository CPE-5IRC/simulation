"""OpenStreetMap streets as a :class:`Network`.

Close crossings are merged into one junction, streets become directed edges, and every allowed turn
becomes a movement. What OpenStreetMap does not say (lanes, speeds) comes from the configuration.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from fractions import Fraction
from itertools import combinations

import numpy as np

from ..geometry import LANE_WIDTH, Projection, cut, distances, heading, lane_end, path, shift, turn_angle
from ..network.model import Conflict, Edge, Junction, Movement, Network
from .phases import add_signals


@dataclass(frozen=True)
class RoadConfig:
    """How to read the streets."""

    kinds: tuple[str, ...] = ("primary", "secondary", "tertiary", "unclassified", "residential", "living_street")
    lanes: dict[str, int] = field(default_factory=lambda: {"primary": 2, "secondary": 2})  # per direction, else 1
    speed: float = 30.0  # km/h, when the street does not say
    merge_distance: float = 25.0  # crossings closer than this are one junction, m
    min_length: float = 20.0  # and so are those with less room than this between their stop lines, m
    side_detour: float = 1.4  # a side road at most this much longer belongs to the main road
    entry_length: float = 100.0  # shortest edge at the border, where traffic enters, m
    signal_distance: float = 40.0  # a light this close before a crossing controls it, m
    straight_angle: float = 45.0  # below this, a movement goes straight on, degrees
    turn_speed: float = 22.0  # km/h, in a right or left turn
    left_lane: int = 3  # streets with at least this many lanes keep one for left turns
    refuges: bool = True  # pedestrians may wait between two carriageways that the map draws apart
    edge_lanes: dict[str, int] = field(default_factory=dict)  # corrections, by edge id


@dataclass
class _Way:
    id: int
    nodes: list[int]
    tags: dict[str, str]

    @property
    def directions(self) -> tuple[bool, bool]:
        """Open forwards, open backwards."""
        oneway = self.tags.get("oneway", "yes" if self.tags.get("junction") == "roundabout" else "no")
        return oneway != "-1", oneway not in ("yes", "true", "1")

    def lanes(self, forward: bool, default: int) -> int:
        """Lanes open to cars in one direction."""
        both = all(self.directions)
        side = self.tags.get("lanes:forward" if forward else "lanes:backward") if both else None
        total = side or self.tags.get("lanes")
        if total is None or not total.isdigit():
            return default
        count = int(total) if side or not both else int(total) // 2
        count -= any(self.tags.get(f"busway:{x}") == "lane" for x in ("right", "both"))
        return max(1, count)

    def speed(self, default: float) -> float:
        value = self.tags.get("maxspeed", "")
        return (float(value) if value.isdigit() else default) / 3.6


@dataclass
class _Chain:
    """A street from one junction (or the border) to the next one."""

    nodes: list[int]
    ways: list[tuple[_Way, bool]]  # one per segment, with the direction of travel
    points: np.ndarray

    @property
    def length(self) -> float:
        return float(distances(self.points)[-1])

    def then(self, other: _Chain) -> _Chain:
        """This street followed by another one."""
        link = [] if self.nodes[-1] == other.nodes[0] else other.ways[:1]
        skip = 0 if link else 1
        return _Chain(
            self.nodes + other.nodes[skip:],
            self.ways + link + other.ways,
            np.concatenate([self.points, other.points[skip:]]),
        )

    def main(self) -> tuple[_Way, bool]:
        """The way that covers most of the street."""
        covered: dict[tuple[int, bool], float] = defaultdict(float)
        known = {}
        for (way, forward), a, b in zip(self.ways, self.points, self.points[1:], strict=False):
            covered[way.id, forward] += math.dist(a, b)
            known[way.id, forward] = way, forward
        return known[max(covered, key=covered.get)]


class _Streets:
    """Directed street graph in local metres."""

    def __init__(self, elements: Iterable[dict], bbox: tuple[float, float, float, float], roads: RoadConfig) -> None:
        self.roads = roads
        project = Projection(bbox)
        self.xy: dict[int, tuple[float, float]] = {}
        self.inside: set[int] = set()
        self.tags: dict[int, dict] = {}
        ways, self.restrictions = [], []
        for e in elements:
            if e["type"] == "node":
                self.xy[e["id"]] = project(e["lon"], e["lat"])
                self.tags[e["id"]] = e.get("tags", {})
                if project.contains(e["lon"], e["lat"]):
                    self.inside.add(e["id"])
            elif e["type"] == "way" and e.get("tags", {}).get("highway") in roads.kinds:
                ways.append(_Way(e["id"], e["nodes"], e["tags"]))
            elif e["type"] == "relation" and e.get("tags", {}).get("type") == "restriction":
                self.restrictions.append(e)
        self.next: dict[int, dict[int, tuple[_Way, bool]]] = defaultdict(dict)
        near = defaultdict(set)
        for way in ways:
            forward, backward = way.directions
            for a, b in zip(way.nodes, way.nodes[1:], strict=False):
                if a in self.inside or b in self.inside:
                    near[a].add(b), near[b].add(a)
                    if forward:
                        self.next[a][b] = way, True
                    if backward:
                        self.next[b][a] = way, False
        self.crossings = {n for n, others in near.items() if len(others) > 2 and n in self.inside}
        self.border = {n for n in near if n not in self.inside}

    def chains(self) -> Iterator[_Chain]:
        """Streets between crossings or borders. Dead ends carry no through traffic and are left out."""
        for start in sorted(self.crossings | self.border):
            for after in sorted(self.next[start]):
                nodes = [start, after]
                while nodes[-1] not in self.crossings and nodes[-1] not in self.border:
                    options = [n for n in self.next[nodes[-1]] if n != nodes[-2]]
                    if len(options) != 1 or options[0] in nodes[1:]:
                        break
                    nodes.append(options[0])
                else:
                    ways = [self.next[a][b] for a, b in zip(nodes, nodes[1:], strict=False)]
                    yield _Chain(nodes, ways, np.array([self.xy[n] for n in nodes]))

    def controlled(self, chain: _Chain) -> bool:
        """A traffic light faces the end of the street."""
        distance = 0.0
        for k in range(len(chain.nodes) - 1, 0, -1):
            tags = self.tags[chain.nodes[k]]
            if tags.get("highway") == "traffic_signals":
                side = tags.get("traffic_signals:direction")
                if side is None or side == "both" or (side == "forward") == chain.ways[k - 1][1]:
                    return True
            distance += math.dist(chain.points[k], chain.points[k - 1])
            if distance > self.roads.signal_distance:
                break
        return False


class _Groups:
    """Crossings merged into junctions (union-find). Every junction is named after one of them."""

    def __init__(self, crossings: Iterable[int]) -> None:
        self.parent = {i: i for i in crossings}

    def of(self, node: int) -> int | None:
        """Junction of a crossing, None at the border."""
        if node not in self.parent:
            return None
        while self.parent[node] != node:
            node = self.parent[node]
        return node

    def join(self, a: int, b: int) -> None:
        a, b = sorted((self.of(a), self.of(b)))
        self.parent[b] = a

    def ends(self, c: _Chain) -> tuple[int | None, int | None]:
        return self.of(c.nodes[0]), self.of(c.nodes[-1])


@dataclass
class _Street:
    """An edge and the chains it was made of, the main one first."""

    edge: Edge
    chains: list[_Chain]
    start: int | None  # junctions, None at the border
    stop: int | None
    rank: int  # 0 for the most important kind of street


def _name(node: int) -> str:
    return f"n{node}"


def build(
    elements: Iterable[dict], bbox: tuple[float, float, float, float], roads: RoadConfig, name: str, plan_cycle: float
) -> Network:
    """Network of the streets inside ``bbox`` (south, west, north, east)."""
    streets = _Streets(elements, bbox, roads)
    groups = _Groups(streets.crossings)
    chains, parts = _merge_crossings(list(streets.chains()), groups, roads)
    found = _streets_between(parts, groups, roads)
    turns = list(_turns(found, streets.restrictions, _inside(chains, groups)))
    found, turns = _drop_dead_ends(found, turns)

    edges = {eid: s.edge for eid, s in found.items()}
    rank = {eid: s.rank for eid, s in found.items()}
    members = defaultdict(list)
    for n in streets.crossings:
        members[groups.of(n)].append(n)
    by_junction = defaultdict(list)
    for turn in turns:
        by_junction[found[turn[0]].stop].append(turn)
    controlled = {s.stop for s in found.values() if any(streets.controlled(c) for c in s.chains)}
    controlled |= {groups.of(n) for n in streets.crossings if streets.tags[n].get("highway") == "traffic_signals"}

    junctions, movements, conflicts = [], [], []
    for g, mine in sorted(by_junction.items()):
        center = np.mean([streets.xy[n] for n in members[g]], 0).round(2)
        ours = list(_movements(_name(g), mine, edges, roads))
        junctions.append(Junction(_name(g), tuple(center.tolist())))
        movements += ours
        conflicts += _conflicts(ours, edges, rank)
    net = Network(name, tuple(edges.values()), tuple(junctions), tuple(movements), tuple(conflicts))
    divided = {eid for eid, s in found.items() if roads.refuges and not all(s.chains[0].main()[0].directions)}
    return add_signals(net, {_name(g) for g in controlled & by_junction.keys()}, divided, plan_cycle)


def _lanes(c: _Chain, roads: RoadConfig) -> int:
    way, forward = c.main()
    return way.lanes(forward, roads.lanes.get(way.tags["highway"], 1))


def _merge_crossings(
    chains: list[_Chain], groups: _Groups, roads: RoadConfig
) -> tuple[list[_Chain], list[tuple[_Chain, tuple[float, float]]]]:
    """Joins the crossings of one junction. Also gives the streets left, with the length hidden by both ends."""
    for c in chains:
        if None not in groups.ends(c) and c.length < roads.merge_distance:
            groups.join(c.nodes[0], c.nodes[-1])
    while True:
        chains = _join_passages(chains, groups)
        outer = [c for c in chains if groups.ends(c)[0] is None or groups.ends(c)[0] != groups.ends(c)[1]]
        reach: dict[int | None, float] = defaultdict(float)  # from the middle of a junction to its stop lines
        for c in outer:
            for g in groups.ends(c):
                reach[g] = max(reach[g], 4.0 + LANE_WIDTH * _lanes(c, roads))
        reach[None] = 0.0
        parts = [(c, tuple(reach[g] for g in groups.ends(c))) for c in outer]
        # A street too short between its stop lines shows that both ends are one junction.
        short = [c for c, hidden in parts if c.length - sum(hidden) < roads.min_length and None not in groups.ends(c)]
        if not short:
            return chains, parts
        shortest = min(short, key=lambda c: c.length)
        groups.join(shortest.nodes[0], shortest.nodes[-1])


def _inside(chains: list[_Chain], groups: _Groups) -> dict[int, set[int]]:
    """Segments inside the junctions, to know which exits an approach can reach."""
    inner: dict[int, set[int]] = defaultdict(set)
    for c in chains:
        start, stop = groups.ends(c)
        if start is not None and start == stop:
            for a, b in zip(c.nodes, c.nodes[1:], strict=False):
                inner[a].add(b)
    return inner


def _streets_between(
    parts: list[tuple[_Chain, tuple[float, float]]], groups: _Groups, roads: RoadConfig
) -> dict[str, _Street]:
    """Edges between junctions. A main road and its side roads between the same junctions are one street."""

    def rank(c: _Chain) -> int:
        return roads.kinds.index(c.main()[0].tags["highway"])

    between = defaultdict(list)
    for c, hidden in parts:
        if groups.ends(c) != (None, None):
            start, stop = (_name(groups.of(n) or n) for n in (c.nodes[0], c.nodes[-1]))
            between[start, stop].append((c, hidden))
    streets = {}
    for (start, stop), found in between.items():
        found.sort(key=lambda f: (rank(f[0]), -_lanes(f[0], roads), f[0].length))
        separate: list[list[tuple[_Chain, tuple[float, float]]]] = []
        for c, hidden in found:
            for street in separate:
                if c.length < roads.side_detour * street[0][0].length:
                    street.append((c, hidden))
                    break
            else:
                separate.append([(c, hidden)])
        for n, street in enumerate(separate):
            eid = f"{start}>{stop}" + (f"#{n + 1}" if n else "")
            chains = [c for c, _ in street]
            lanes = roads.edge_lanes.get(eid, sum(_lanes(c, roads) for c in chains))
            edge = _edge(eid, *street[0], lanes, roads)
            streets[eid] = _Street(edge, chains, *groups.ends(chains[0]), rank(chains[0]))
    return streets


def _drop_dead_ends(
    streets: dict[str, _Street], turns: list[tuple[str, str, float]]
) -> tuple[dict[str, _Street], list[tuple[str, str, float]]]:
    """Removes streets nobody can reach or leave, until none is left."""
    while True:
        left, reached = {a for a, _, _ in turns}, {b for _, b, _ in turns}
        kept = {
            eid: s
            for eid, s in streets.items()
            if (s.stop is None or eid in left) and (s.start is None or eid in reached)
        }
        if len(kept) == len(streets):
            return streets, turns
        streets, turns = kept, [t for t in turns if t[0] in kept and t[1] in kept]


def _join_passages(chains: list[_Chain], groups: _Groups) -> list[_Chain]:
    """Removes junctions with a single street in and a single street out: nobody has a choice there."""
    while True:
        arriving, leaving = defaultdict(list), defaultdict(list)
        for c in chains:
            start, stop = groups.ends(c)
            if start is None or start != stop:
                arriving[stop].append(c)
                leaving[start].append(c)
        for g in arriving.keys() & leaving.keys() - {None}:
            sources = {groups.of(c.nodes[0]) or c.nodes[0] for c in arriving[g]}
            targets = {groups.of(c.nodes[-1]) or c.nodes[-1] for c in leaving[g]}
            if len(sources) == len(targets) == 1 and sources != targets:
                before, after = arriving[g], leaving[g]
                gone = {id(c) for c in before + after}
                chains = [c for c in chains if id(c) not in gone]
                # Keep every branch, without inventing a second way in.
                pairs = zip(_pad(before, len(after)), _pad(after, len(before)), strict=True)
                chains += [a.then(b) for a, b in pairs]
                break
        else:
            return chains


def _pad(chains: list[_Chain], size: int) -> list[_Chain]:
    return chains + chains[-1:] * (size - len(chains))


def _edge(eid: str, c: _Chain, hidden: tuple[float, float], lanes: int, roads: RoadConfig) -> Edge:
    """A street, from its first stop line to the last one."""
    way, _ = c.main()
    room = c.length - sum(hidden)
    shape = cut(c.points, *hidden) if room > 1.0 else c.points
    if all(way.directions):
        shape = shift(shape, LANE_WIDTH * lanes / 2)  # one half of a two-way street
    if 0.0 in hidden:  # at the border
        room = max(room, roads.entry_length)
    return Edge(
        eid, lanes, room, way.speed(roads.speed), tuple(map(tuple, shape.round(2).tolist())),
        way.tags.get("name", ""), way.tags["highway"],
    )  # fmt: skip


def _turns(
    streets: dict[str, _Street], restrictions: list[dict], inner: dict[int, set[int]]
) -> Iterator[tuple[str, str, float]]:
    """Allowed (from, to, angle) turns."""
    leaving = defaultdict(list)
    for eid, s in streets.items():
        leaving[s.start].append(eid)
    for a, before in streets.items():
        if before.stop is None:
            continue
        reached = [(c, _reach(c.nodes[-1], inner)) for c in before.chains]
        for b in leaving[before.stop]:
            after = streets[b]
            angle = turn_angle(heading(before.edge.shape, end=True), heading(after.edge.shape, end=False))
            allowed = any(
                d.nodes[0] in seen and not _forbidden(restrictions, c, d) for c, seen in reached for d in after.chains
            )
            if allowed and abs(angle) < 150:  # no U-turn
                yield a, b, angle


def _reach(node: int, inner: dict[int, set[int]]) -> set[int]:
    """Crossings of the junction that can be reached from one of them."""
    seen, todo = {node}, [node]
    while todo:
        fresh = inner[todo.pop()] - seen
        seen |= fresh
        todo += fresh
    return seen


def _forbidden(restrictions: list[dict], a: _Chain, b: _Chain) -> bool:
    for r in restrictions:
        kind = r["tags"].get("restriction", "")
        refs = {m["role"]: m["ref"] for m in r["members"]}
        if a.ways[-1][0].id != refs.get("from") or a.nodes[-1] != refs.get("via"):
            continue
        if kind.startswith("only_") != (b.ways[0][0].id == refs.get("to")):
            return True
    return False


def _movements(junction: str, turns, edges: dict[str, Edge], roads: RoadConfig) -> Iterator[Movement]:
    """Shares the lanes of every approach between its exits."""
    by_source = defaultdict(list)
    for a, b, angle in turns:
        by_source[a].append((angle, b))
    for a, options in by_source.items():
        options.sort()  # from the rightmost exit to the leftmost one
        source = edges[a]
        kinds = [_kind(angle, roads.straight_angle) for angle, _ in options]
        straight = "through" in kinds
        left_lane = straight and kinds[-1] == "left" and source.lanes >= roads.left_lane
        weights = [
            edges[b].lanes if kind == "through" or not straight else 1
            for kind, (_, b) in zip(kinds, options, strict=True)
        ]
        for (_, b), kind, lanes in zip(options, kinds, _share(source.lanes, weights, left_lane), strict=True):
            target = edges[b]
            speed = min(source.speed, target.speed)
            if kind != "through":
                speed = min(speed, roads.turn_speed / 3.6)
            for lane in lanes:
                # Left turns keep to the left of the exit, others to its right.
                to = target.lanes - lanes.stop + lane if kind == "left" else lane - lanes.start
                to = min(max(to, 0), target.lanes - 1)
                length = math.dist(lane_end(source, lane, end=True), lane_end(target, to, end=False))
                length = max(8.0, length * (1.0 if kind == "through" else 1.1))
                yield Movement(f"{a}|{b}|{lane}", junction, a, lane, b, to, kind, round(length, 1), speed)


def _kind(angle: float, straight: float) -> str:
    return "through" if abs(angle) <= straight else "left" if angle > 0 else "right"


def _share(lanes: int, weights: list[int], left_lane: bool) -> list[range]:
    """Lanes offered to each exit, exits being sorted from right to left.

    Exits take a part of the street proportional to their weight, in order, so paths never cross.
    A lane between two parts serves both exits. ``left_lane`` keeps the last lane for the last exit.
    """
    if left_lane:
        return [*_share(lanes - 1, weights[:-1], False), range(lanes - 1, lanes)]
    ends = [Fraction(lanes * sum(weights[:k]), sum(weights)) for k in range(len(weights) + 1)]
    return [range(math.floor(a), math.ceil(b)) for a, b in zip(ends, ends[1:], strict=False)]


def _cross(p: np.ndarray, q: np.ndarray, width: float = 2.0) -> bool:
    """Two curves come closer than the width of a car."""
    return float(np.linalg.norm(p[:, None] - q[None], axis=2).min()) < width


def _conflicts(movements: list[Movement], edges: dict[str, Edge], rank: dict[str, int]) -> Iterator[Conflict]:
    """Main street first, then through, right and left. One strict order, so nobody waits in a circle."""
    turn = {"through": 0, "right": 1, "left": 2}
    paths = {m.id: path(m, edges) for m in movements}
    for a, b in combinations(movements, 2):
        merge = (a.to_edge, a.to_lane) == (b.to_edge, b.to_lane)
        if merge or (a.from_edge != b.from_edge and not _face(a, b, edges) and _cross(paths[a.id], paths[b.id])):
            first, second = sorted((a, b), key=lambda m: (turn[m.turn], rank[m.from_edge], m.id))
            yield Conflict(yields=second.id, over=first.id)


def _face(a: Movement, b: Movement, edges: dict[str, Edge]) -> bool:
    """Opposite traffic going straight passes side by side, even where the map draws both too close."""
    ha, hb = (heading(edges[m.from_edge].shape, end=True) for m in (a, b))
    return a.turn == b.turn == "through" and abs(turn_angle(ha, hb)) > 150

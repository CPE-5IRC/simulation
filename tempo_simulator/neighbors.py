"""One-hop exchange. Inputs are static junctions and local observations only."""

import logging
from collections import defaultdict, deque
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from uuid import uuid4

MODES = ("local", "upstream", "downstream", "both")
FIELDS = {
    "release": ("dedicated_exits_10s", "shared_exits_10s"),
    "downstream": ("departures_10s", "presence_10s", "queue_fraction"),
}
HEADER = {"episode_id", "edge_id", "measured_s", "movement", "kind"}
WINDOW = 10
TTL = 2
logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Received:
    edge_id: str
    kind: str
    age_s: int | None
    message: Mapping | None

    @property
    def present(self):
        return self.message is not None

    @property
    def mask(self):
        return {
            k: self.present and self.message[k] is not None for k in FIELDS[self.kind]
        }


@dataclass(frozen=True)
class Channel:
    source: str
    target: str
    edge: str
    kind: str
    indices: tuple[int, ...]
    lanes: tuple[str, ...]
    shared: tuple[str, ...] = ()


def channels(topology, mode):
    destinations = defaultdict(set)
    incomplete = set()
    for key, junction in topology.items():
        expected = {
            i
            for s in junction.services
            if s.lanes
            for i, color in enumerate(s.state)
            if color in "Gg"
        }
        lanes = {lane for s in junction.services for lane in s.lanes}
        if (
            expected != {m.index for m in junction.movements}
            or lanes != {m.lane for m in junction.movements}
            or len(expected) != len(junction.movements)
        ):
            logger.error("Incomplete movement mapping at %s", key)
            incomplete.add(key)
        for m in junction.movements:
            destinations[m.lane].add(m.outgoing)
    for b, junction in sorted(topology.items()):
        for road in sorted(junction.approaches, key=lambda x: x.edge):
            a, edge = road.upstream, road.edge
            if a not in topology or a == b:
                continue
            if mode in ("upstream", "both") and a not in incomplete:
                feed = [m for m in topology[a].movements if m.outgoing == edge]
                lanes = sorted({m.lane for m in feed})
                if not feed:
                    logger.error("Missing movements into %s", edge)
                else:
                    yield Channel(
                        a,
                        b,
                        edge,
                        "release",
                        tuple(m.index for m in feed),
                        tuple(l for l in lanes if len(destinations[l]) == 1),
                        tuple(l for l in lanes if len(destinations[l]) > 1),
                    )
            if mode in ("downstream", "both") and b not in incomplete:
                drain = [m for m in junction.movements if m.lane in road.lanes]
                if not road.lanes or {m.lane for m in drain} != set(road.lanes):
                    logger.error("Missing movements out of %s", edge)
                else:
                    yield Channel(
                        b,
                        a,
                        edge,
                        "downstream",
                        tuple(m.index for m in drain),
                        tuple(sorted(set(road.lanes))),
                    )


def movement(obs, indices):
    if obs.mode in ("green", "yellow"):
        state = obs.services[obs.service].state
        if any(state[i] in "Gg" for i in indices):
            return obs.mode
    return "red"


def exits(history, lanes):
    if len(history) < 2:
        return None
    total = 0
    for lane in lanes:
        start = history[0].get(lane)
        end = history[-1].get(lane)
        if (
            start is None
            or end is None
            or end.exits is None
            or start.exits is None
            or end.exits < start.exits
        ):
            return None
        total += end.exits - start.exits
    return total


def presence(history, lanes):
    if len(history) < 2:
        return None
    active = 0
    for row in list(history)[1:]:
        if any(l not in row or row[l].upstream_present is None for l in lanes):
            return None
        active += any(row[l].upstream_present for l in lanes)
    return active / (len(history) - 1)


def valid_values(msg, kind):
    if set(msg) != HEADER.union(FIELDS[kind]) or msg["movement"] not in (
        "green",
        "yellow",
        "red",
    ):
        return False
    for field in FIELDS[kind]:
        value = msg[field]
        if value is None:
            continue
        if field in ("queue_fraction", "presence_10s"):
            if type(value) not in (int, float) or not 0 <= value <= 1:
                return False
        elif type(value) is not int or value < 0:
            return False
    return True


class Exchange:
    """One per episode. produce/receive/inboxes can also be used to simulate loss."""

    def __init__(self, topology, mode="both"):
        if mode not in MODES:
            raise ValueError("Invalid communication mode")
        self.episode_id = uuid4().hex
        self.routes = {(c.edge, c.kind): c for c in channels(topology, mode)}
        self.history = {k: deque(maxlen=WINDOW + 1) for k in topology}
        self.latest = {}
        self.time = -1

    def produce(self, t, signals):
        if t != self.time + 1:
            raise ValueError("Expected consecutive observations starting at zero")
        if any(signals[k].time_s != t for k in self.history):
            raise ValueError("Mismatched local observation times")
        self.time = t
        for key, history in self.history.items():
            obs = signals[key]
            history.append(
                {
                    lane: r
                    for s, row in zip(obs.services, obs.readings)
                    for lane, r in zip(s.lanes, row)
                }
            )
        packets = []
        for c in self.routes.values():
            obs = signals[c.source]
            history = self.history[c.source]
            msg = {
                "episode_id": self.episode_id,
                "edge_id": c.edge,
                "kind": c.kind,
                "measured_s": t,
                "movement": movement(obs, c.indices),
            }
            if c.kind == "release":
                msg.update(
                    dedicated_exits_10s=exits(history, c.lanes),
                    shared_exits_10s=exits(history, c.shared),
                )
            else:
                msg.update(
                    departures_10s=exits(history, c.lanes),
                    presence_10s=presence(history, c.lanes),
                    queue_fraction=next(
                        (f.queue_fraction for f in obs.forecasts if f.edge == c.edge),
                        None,
                    ),
                )
            packets.append((c.source, msg))
        return packets

    def receive(self, source, msg):
        if not isinstance(msg, Mapping) or msg.get("episode_id") != self.episode_id:
            return False
        key = msg.get("edge_id"), msg.get("kind")
        if not all(isinstance(x, str) for x in key):
            return False
        route = self.routes.get(key)
        t = msg.get("measured_s")
        if (
            not route
            or route.source != source
            or type(t) is not int
            or t < 0
            or not 0 <= self.time - t <= TTL
            or not valid_values(msg, route.kind)
        ):
            return False
        last, previous = self.latest.get(key, (-1, None))
        if t <= last:
            if t == last and previous is not None and previous != msg:
                logger.error("Conflicting neighbor packets for %s at %s", key, t)
                self.latest[key] = (t, None)
            return False
        self.latest[key] = (t, MappingProxyType(dict(msg)))
        return True

    def inboxes(self):
        boxes = {k: [] for k in self.history}
        for key, c in self.routes.items():
            t, msg = self.latest.get(key, (-1, None))
            age = self.time - t
            if age > TTL or msg is None:
                age = msg = None
            boxes[c.target].append(Received(*key, age, msg))
        return MappingProxyType({k: tuple(v) for k, v in boxes.items()})

    def tick(self, t, signals):
        for source, msg in self.produce(t, signals):
            self.receive(source, msg)
        return self.inboxes()

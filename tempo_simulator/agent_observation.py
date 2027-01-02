"""Reference local observation adapter. No simulator queries or global frame."""

from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .neighbors import Received
from .signals import KEEP, REST, Observation

if TYPE_CHECKING:
    from .simulator import Junction


@dataclass(frozen=True, slots=True)
class Lane:
    service: int
    incoming: int
    outgoing: tuple[int, ...]
    upstream_present: bool
    stop_present: bool
    estimated_vehicles: int
    entries_10s: int | None
    exits_10s: int | None
    presence_10s: float | None


@dataclass(frozen=True, slots=True)
class ServiceState:
    pending: bool
    waiting_s: int
    red_remaining_s: int
    since_green_s: int | None
    crossings: tuple[bool, ...]


@dataclass(frozen=True, slots=True)
class Neighbor:
    kind: str
    road: int
    age_s: int | None
    movement: str | None
    dedicated_exits_10s: int | None = None
    shared_exits_10s: int | None = None
    departures_10s: int | None = None
    presence_10s: float | None = None
    queue_fraction: float | None = None


@dataclass(frozen=True, slots=True)
class AgentObservation:
    mode: str
    service: int | None
    elapsed_s: int
    window_s: int
    services: tuple[ServiceState, ...]
    lanes: tuple[Lane, ...]
    lengths_m: tuple[float, ...]
    outgoing_count: int
    action_mask: tuple[bool, ...]
    neighbors: tuple[Neighbor, ...]
    arrivals: tuple[float | None, ...]
    queues: tuple[float | None, ...]


class LocalView:
    """One instance per junction per episode. Consume every nonterminal tick."""

    def __init__(
        self,
        junction: "Junction",
        *,
        upstream=False,
        downstream=False,
        arrivals=False,
        queues=False,
    ):
        self.junction = junction
        self.actions = (KEEP, REST, *range(len(junction.services)))
        self.upstream = upstream
        self.downstream = downstream
        self.arrivals = arrivals
        self.queues = queues
        self.incoming = {a.edge: i for i, a in enumerate(junction.approaches)}
        self.outgoing = {
            edge: i
            for i, edge in enumerate(sorted({m.outgoing for m in junction.movements}))
        }
        self.lengths = tuple(a.length_m for a in junction.approaches)
        self.lanes = {}
        for i, a in enumerate(junction.approaches):
            for lane in a.lanes:
                exits = tuple(
                    sorted(
                        {
                            self.outgoing[m.outgoing]
                            for m in junction.movements
                            if m.lane == lane
                        }
                    )
                )
                if not exits:
                    raise ValueError("Missing legal exits")
                self.lanes[lane] = (i, exits)
        self.history = deque(maxlen=11)
        self.last_green = [None] * len(junction.services)
        self.next_s = 0

    def _neighbor(self, slot):
        if slot.kind == "release":
            if not self.upstream:
                return None
            road = self.incoming[slot.edge_id]
        elif slot.kind == "downstream":
            if not self.downstream:
                return None
            road = self.outgoing[slot.edge_id]
        else:
            raise ValueError("Unknown neighbor message")
        m = slot.message or {}
        return Neighbor(
            slot.kind,
            road,
            slot.age_s,
            m.get("movement"),
            m.get("dedicated_exits_10s"),
            m.get("shared_exits_10s"),
            m.get("departures_10s"),
            m.get("presence_10s"),
            m.get("queue_fraction") if self.queues else None,
        )

    def update(
        self, obs: Observation, slots: tuple[Received, ...] = ()
    ) -> AgentObservation:
        if obs.time_s != self.next_s or obs.services != self.junction.services:
            raise ValueError("Expected this junction's next second, starting at reset")
        neighbors = tuple(
            n for slot in slots if (n := self._neighbor(slot)) is not None
        )
        samples = {}
        for i, (service, row) in enumerate(
            zip(obs.services, obs.readings, strict=True)
        ):
            for name, r in zip(service.lanes, row, strict=True):
                samples[name] = (i, r)
        if samples.keys() != self.lanes.keys():
            raise ValueError("Incomplete lane readings")
        w = min(10, obs.time_s)
        self.history.append(samples)
        recent = list(self.history)[1:]
        lanes = []
        for name, (i, r) in samples.items():
            first = self.history[0][name][1]
            lanes.append(
                Lane(
                    i,
                    *self.lanes[name],
                    r.upstream_present,
                    r.stop_present,
                    r.estimated_vehicles,
                    r.entries - first.entries if w else None,
                    r.exits - first.exits if w else None,
                    sum(s[name][1].upstream_present for s in recent) / w if w else None,
                )
            )
        if obs.mode == "green":
            self.last_green[obs.service] = obs.time_s
        services = tuple(
            ServiceState(
                obs.pending[i],
                obs.waiting[i],
                obs.red_remaining[i],
                None if t is None else obs.time_s - t,
                tuple(map(bool, obs.counts[i])) if obs.services[i].crossings else (),
            )
            for i, t in enumerate(self.last_green)
        )
        self.next_s += 1
        arrivals = (
            {f.edge: f.arrival_10s for f in obs.forecasts} if self.arrivals else {}
        )
        queues = (
            {f.edge: f.queue_fraction for f in obs.forecasts} if self.queues else {}
        )
        return AgentObservation(
            obs.mode,
            obs.service,
            obs.elapsed,
            w,
            services,
            tuple(lanes),
            self.lengths,
            len(self.outgoing),
            tuple(a in obs.legal for a in self.actions),
            neighbors,
            tuple(arrivals.get(e) for e in self.incoming) if self.arrivals else (),
            tuple(queues.get(e) for e in self.incoming) if self.queues else (),
        )

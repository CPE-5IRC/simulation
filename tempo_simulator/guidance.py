"""Departure-only navigation. Live costs use public signals and E1 readings only."""

import itertools
from dataclasses import dataclass
from heapq import heappop, heappush
from math import isfinite
from zlib import crc32

import sumolib


@dataclass(frozen=True)
class Guidance:
    percent: int = 50
    margin_s: float = 15
    seed: int = 0

    def __post_init__(self):
        if (
            type(self.percent) is not int
            or not 0 <= self.percent <= 100
            or not isfinite(self.margin_s)
            or self.margin_s < 0
            or type(self.seed) is not int
        ):
            raise ValueError("Invalid guidance configuration")

    def enabled(self, vehicle):
        return crc32(f"{self.seed}:{vehicle}".encode()) % 100 < self.percent


@dataclass
class Delay:
    previous_exits: int = 0
    blocked_s: int = 0
    estimate: float = 0

    def update(self, readings, green):
        # Estimate per approach, aggregating lanes to cancel lane changes.
        n = len(readings)
        exits = sum(r.exits for r in readings)
        present = sum(r.stop_present for r in readings) / n
        upstream = sum(r.upstream_present for r in readings) / n
        stock = max(0, sum(r.entries for r in readings) - exits) / n
        if present and exits == self.previous_exits:
            self.blocked_s += 1
        else:
            self.blocked_s = 0
        self.previous_exits = exits
        # Seconds, provisional coefficients. Short reds and moving platoons
        # should weigh less than persistent occupation of both detectors.
        target = (
            (0 if green else 6)
            + 2 * min(stock, 4) * present
            + min(self.blocked_s, 60) * present
        )
        target += 30 * min(upstream, present)
        self.estimate += (target - self.estimate) / 20


def recommend(graph, delays, route, margin):
    """Graph costs include traversal of the source and its outgoing connector."""
    start, end = route[0], route[-1]
    if len(route) < 3 or start == end:
        return None
    original = sum(graph[a][b] + delays.get(a, 0) for a, b in itertools.pairwise(route))
    best = {start: 0}
    prev = {}
    queue = [(0, start)]
    while queue:
        cost, a = heappop(queue)
        if cost >= original - margin:
            break
        if best[a] != cost:
            continue
        if a == end:
            path = [end]
            while path[-1] != start:
                path.append(prev[path[-1]])
            return path[::-1], original - cost
        for b, seconds in graph[a].items():
            candidate = cost + seconds + delays.get(a, 0)
            if candidate < best.get(b, float("inf")):
                best[b] = candidate
                prev[b] = a
                heappush(queue, (candidate, b))
    return None


class Navigator:
    def __init__(self, network, config):
        self.config = config
        net = sumolib.net.readNet(str(network), withInternal=True)
        self.graph = {}
        for edge in net.getEdges():
            if edge.isSpecial() or not edge.allows("passenger"):
                continue
            successors = {}
            for dest, conns in edge.getAllowedOutgoing("passenger").items():
                if dest.isSpecial() or not dest.allows("passenger"):
                    continue
                via, seconds = net.getInternalPath(conns, fastest=True)
                successors[dest.getID()] = edge.getLength() / edge.getSpeed() + (
                    seconds if via else 0
                )
            self.graph[edge.getID()] = successors
        self.samples = {}
        self.delays = {}
        self.guided = 0
        self.rerouted = 0
        self.predicted_s = 0.0

    def observe(self, junction, readings, obs):
        for approach in junction.approaches:
            edge = approach.edge
            if edge not in self.samples:
                self.samples[edge] = Delay()
            green = (
                obs.mode == "green"
                and approach.lanes[0] in obs.services[obs.service].lanes
            )
            self.samples[edge].update([readings[l] for l in approach.lanes], green)
            self.delays[edge] = self.samples[edge].estimate

    def depart(self, sim, t):
        # No global vehicle scan. Read only the driver's own original route
        # and insertion lane, the latter solely to verify exported replays.
        for v in sim.simulation.getDepartedIDList():
            if not self.config.enabled(v):
                continue
            self.guided += 1
            route = sim.vehicle.getRoute(v)
            if sim.vehicle.getRouteIndex(v) != 0:
                continue
            # Keep the first turn selected at insertion. A phone cannot identify
            # the exact lane, nor can a driver always change it in time.
            change = recommend(self.graph, self.delays, route[1:], self.config.margin_s)
            if not change:
                continue
            path, gain = change
            if route[0] in path:
                continue
            path.insert(0, route[0])
            lane = sim.vehicle.getLaneID(v)
            sim.vehicle.setRoute(v, path)
            self.rerouted += 1
            self.predicted_s += gain
            yield {
                "time": t,
                "vehicle": v,
                "route": list(route),
                "lane": lane,
                "replacement": path,
                "reason": "guidance",
                "predicted_gain_s": gain,
            }

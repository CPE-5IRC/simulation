"""Single-point matching against directed road centrelines, with abstention."""

from collections import defaultdict
from dataclasses import dataclass
from math import atan2, degrees, floor, hypot, isfinite
from typing import TYPE_CHECKING

import sumolib

if TYPE_CHECKING:
    from .mobile import Position

CELL_M = 40
MAX_ACCURACY_M = 15


@dataclass(frozen=True, slots=True)
class Road:
    edge: str
    downstream: str
    signal: bool
    shape: tuple[tuple[float, float], ...]
    width: float
    length: float


@dataclass(frozen=True, slots=True)
class Match:
    edge: str
    downstream: str
    signal: bool
    remaining_m: float
    confidence: str


@dataclass(frozen=True, slots=True)
class Segment:
    road: Road
    x: float
    y: float
    ux: float
    uy: float
    length: float
    bearing: float
    start: float
    total: float


def roads(network):
    net = sumolib.net.readNet(str(network))
    for edge in net.getEdges():
        lanes = [l for l in edge.getLanes() if l.allows("passenger")]
        if not lanes:
            continue
        # The generated networks have parallel lane shapes. Exclude sidewalks.
        a, b = lanes[0].getShape(), lanes[-1].getShape()
        shape = tuple(
            ((x + u) / 2, (y + v) / 2) for (x, y), (u, v) in zip(a, b, strict=True)
        )
        node = edge.getToNode()
        yield Road(
            edge.getID(),
            node.getID(),
            node.getType().startswith("traffic_light"),
            shape,
            sum(l.getWidth() for l in lanes),
            edge.getLength(),
        )


class Matcher:
    def __init__(self, network_roads):
        self.grid = defaultdict(list)
        for road in network_roads:
            parts = [
                (x, y, u - x, v - y, hypot(u - x, v - y))
                for (x, y), (u, v) in zip(road.shape, road.shape[1:], strict=False)
            ]
            total = sum(p[4] for p in parts)
            start = 0.0
            pad = road.width / 2 + MAX_ACCURACY_M + 1
            for x, y, dx, dy, length in parts:
                if not length:
                    continue
                segment = Segment(
                    road,
                    x,
                    y,
                    dx / length,
                    dy / length,
                    length,
                    degrees(atan2(dx, dy)),
                    start,
                    total,
                )
                start += length
                for i in range(
                    floor((min(x, x + dx) - pad) / CELL_M),
                    floor((max(x, x + dx) + pad) / CELL_M) + 1,
                ):
                    for j in range(
                        floor((min(y, y + dy) - pad) / CELL_M),
                        floor((max(y, y + dy) + pad) / CELL_M) + 1,
                    ):
                        self.grid[i, j].append(segment)

    def match(self, p: "Position", now: int) -> Match | None:
        if not (p.measured_s <= p.received_s <= now <= p.measured_s + 10):
            return None
        if not 0 <= p.accuracy_m <= MAX_ACCURACY_M or not all(
            isfinite(x) for x in (p.x_m, p.y_m, p.speed_mps)
        ):
            return None
        heading = p.bearing_deg if p.speed_mps >= 1.5 else None
        if heading is not None and not isfinite(heading):
            return None
        best = {}
        for s in self.grid.get((floor(p.x_m / CELL_M), floor(p.y_m / CELL_M)), ()):
            dx, dy = p.x_m - s.x, p.y_m - s.y
            along = dx * s.ux + dy * s.uy
            # Do not extend an approach across its downstream intersection.
            if not 0 <= along <= s.length:
                continue
            lateral = abs(dx * s.uy - dy * s.ux)
            if lateral > s.road.width / 2 + p.accuracy_m + 0.5:
                continue
            angle = (
                0 if heading is None else abs((heading - s.bearing + 180) % 360 - 180)
            )
            if angle > 60:
                continue
            cost = lateral + angle / 10
            if s.road.edge not in best or cost < best[s.road.edge][0]:
                distance = s.road.length * (1 - (s.start + along) / s.total)
                best[s.road.edge] = (cost, s.road, max(0, distance))
        if not best:
            return None
        choices = sorted(best.values(), key=lambda c: c[0])
        cost, road, remaining = choices[0]
        margin = choices[1][0] - cost if len(choices) > 1 else float("inf")
        if margin <= max(1, p.accuracy_m):
            return None
        strong = (
            heading is not None
            and cost <= road.width / 2
            and margin > 2 * p.accuracy_m
            and p.accuracy_m <= 5
        )
        return Match(
            road.edge,
            road.downstream,
            road.signal,
            remaining,
            "high" if strong else "medium",
        )

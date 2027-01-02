"""Spatially coherent synthetic zones and directed routes between physical streets."""

import math
import random
from collections import defaultdict

ZONES = ("housing", "shops", "offices")
# Relative OD volumes. Rows are origins, columns destinations.
MORNING = ((0, 12, 58), (4, 0, 10), (10, 6, 0))
MIXED = ((0, 20, 20), (20, 0, 10), (20, 10, 0))


def weights(matrix):
    if (
        not isinstance(matrix, (list, tuple))
        or len(matrix) != 3
        or any(not isinstance(row, (list, tuple)) or len(row) != 3 for row in matrix)
    ):
        raise ValueError("od must be a 3 by 3 matrix")
    values = [x for row in matrix for x in row]
    if (
        any(
            type(x) not in (int, float) or not math.isfinite(x) or x < 0 for x in values
        )
        or not 0 < sum(values) < math.inf
    ):
        raise ValueError("Invalid OD weights")
    return values


class District:
    def __init__(self, net, gates, land_seed):
        self.net = net
        self.entries = {a for a, _ in gates}
        self.exits = {b for _, b in gates}
        # Pair the two orientations before zoning or sampling a street.
        streets = defaultdict(list)
        position = {}
        angle = random.Random(f"zones:{land_seed}").uniform(0, math.tau)
        for e in sorted(net.getEdges(), key=lambda e: e.getID()):
            a, b = e.getFromNode(), e.getToNode()
            key = tuple(sorted((a.getID(), b.getID())))
            streets[key].append(e)
            position[key] = sum(
                x * math.cos(angle) + y * math.sin(angle)
                for x, y in (a.getCoord(), b.getCoord())
            )
        self.groups = [[] for _ in ZONES]
        self.labels = {}
        for i, k in enumerate(sorted(streets, key=position.get)):
            z = 3 * i // len(streets)
            self.groups[z].append(streets[k])
            for edge in streets[k]:
                self.labels[edge.getID()] = ZONES[z]
        self.cache = {}

    def validate(self, od):
        for i, group in enumerate(self.groups):
            if od[4 * i] and len(group) < 2:
                raise ValueError(f"{ZONES[i]} needs two streets for within-zone trips")

    def sample(self, rng, i, j, reverse=False):
        origin = rng.choice(self.groups[i])
        destinations = self.groups[j]
        if i == j:
            destinations = [d for d in destinations if d is not origin]
        dest = rng.choice(destinations)
        if reverse:
            origin, dest = dest, origin
        key = origin[0].getID(), dest[0].getID()
        if key not in self.cache:
            best = math.inf
            selected = None
            for src in origin:
                if src.getID() in self.exits:
                    continue
                for end in dest:
                    if end.getID() in self.entries:
                        continue
                    path, cost = self.net.getFastestPath(src, end, vClass="passenger")
                    if path and cost < best:
                        selected = tuple(e.getID() for e in path)
                        best = cost
            if selected is None:
                raise ValueError(f"Unreachable street pair {key}")
            self.cache[key] = selected
        return self.cache[key]

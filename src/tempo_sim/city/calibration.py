"""Finds trips that reproduce the counts.

The unknown is the number of trips between every entry and every exit. It starts from a rough guess
(wide streets attract more traffic) and is corrected until the flows match the counts, which keeps
it as close as possible to the guess (Van Zuylen and Willumsen, 1980). Vehicles take the fastest
path, as in the simulation.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from ..config import SimConfig
from ..demand import Demand
from ..network.compiled import compile_network, next_hops
from ..network.model import Edge, Network
from .counts import Count


@dataclass(frozen=True)
class CalibrationConfig:
    guess: float = 300.0  # vehicles per hour and per lane of a main street, before correction
    weights: dict[str, float] = field(  # traffic of a lane, relative to a main street. Assumption
        default_factory=lambda: {
            "primary": 1.0, "secondary": 1.0, "tertiary": 0.6,
            "unclassified": 0.3, "residential": 0.3, "living_street": 0.1,
        }
    )  # fmt: skip
    max_detour: float = 1.6  # trips much longer than a straight line are left out
    iterations: int = 300
    max_correction: float = 5.0  # a trip never moves further from the guess than this factor
    max_lane_flow: float = 700.0  # what a lane can carry through a light, vehicles per hour
    pedestrians: float = 100.0  # per crosswalk and per hour. Assumption


def geh(model, count) -> np.ndarray:
    """Usual gap between two hourly flows. Below 5 is considered a good match."""
    model, count = np.asarray(model, float), np.asarray(count, float)
    return np.sqrt(2 * (model - count) ** 2 / np.maximum(model + count, 1e-9))


class Trips:
    """Trips between entries and exits, and the streets they use."""

    def __init__(self, net: Network, sim: SimConfig, cfg: CalibrationConfig) -> None:
        self.net, self.cfg = net, cfg
        compiled = compile_network(net, sim)
        hops, index = next_hops(compiled), {e: i for i, e in enumerate(compiled.edge_ids)}
        edges = {e.id: e for e in net.edges}
        self.pairs: list[tuple[str, str]] = []
        used, guess = [], []
        for a in net.entries:
            for d, b in enumerate(net.exits):
                path = [index[a]]
                while hops[d, path[-1]] >= 0:
                    path.append(int(hops[d, path[-1]]))
                if path[-1] != index[b] or not self._direct([net.edges[i] for i in path]):
                    continue
                self.pairs.append((a, b))
                row = np.zeros(len(index))
                row[path] = 1.0
                used.append(row)
                guess.append(self._size(edges[b]))
        self.index, self.used, guess = index, np.array(used), np.array(guess)
        for a in net.entries:
            mine = [k for k, (x, _) in enumerate(self.pairs) if x == a]
            guess[mine] *= cfg.guess * self._size(edges[a]) / max(guess[mine].sum(), 1e-9)
        self.guess = guess

    def _size(self, edge: Edge) -> float:
        return edge.lanes * self.cfg.weights.get(edge.kind, 1.0)

    def _direct(self, path) -> bool:
        length = sum(e.length for e in path)
        return length <= self.cfg.max_detour * math.dist(path[0].shape[0], path[-1].shape[-1]) + 100.0

    def fit(self, counts: list[Count], hour: int) -> np.ndarray:
        """Trips per hour for each pair."""
        trips = self.guess.copy()
        rows = [(self.used[:, self.index[c.edge]], c.flows[hour]) for c in counts]
        rows = [(use, flow) for use, flow in rows if use.any()]
        # Nothing is known where no counter is, so the guess first takes the general level.
        trips *= sum(flow for _, flow in rows) / max(sum(use @ trips for use, _ in rows), 1e-9)
        base, limit = trips.copy(), self.cfg.max_correction
        known = {self.index[c.edge] for c in counts}
        room = np.array(
            [np.inf if i in known else self.cfg.max_lane_flow * e.lanes for i, e in enumerate(self.net.edges)]
        )
        for _ in range(self.cfg.iterations):
            ratio = np.minimum(1.0, room / np.maximum(self.flows(trips), 1e-9))
            trips *= np.where(self.used > 0, ratio, 1.0).min(1)
            for use, flow in rows:
                trips *= np.where(use > 0, (flow / max(use @ trips, 1e-9)) ** 0.5, 1.0)
            trips = np.clip(trips, base / limit, base * limit)
        return trips

    def flows(self, trips: np.ndarray) -> np.ndarray:
        """Vehicles per hour on every edge."""
        return trips @ self.used

    def turns(self, trips: np.ndarray) -> dict[tuple[str, str], float]:
        """Vehicles per hour from street to street."""
        pairs = sorted({(m.from_edge, m.to_edge) for m in self.net.movements})
        return {(a, b): float(trips @ (self.used[:, self.index[a]] * self.used[:, self.index[b]])) for a, b in pairs}

    def cross_validate(self, counts: list[Count], hour: int) -> np.ndarray:
        """Flow predicted at each counter by a calibration that ignores it."""
        return np.array([
            self.flows(self.fit(counts[:k] + counts[k + 1 :], hour))[self.index[c.edge]] for k, c in enumerate(counts)
        ])  # fmt: skip

    def demand(self, per_hour: list[np.ndarray]) -> Demand:
        """Demand of the simulation, one time bin per hour."""
        entries, od = {}, {}
        for a in self.net.entries:
            mine = [k for k, (x, _) in enumerate(self.pairs) if x == a]
            if mine:
                entries[a] = tuple(round(float(t[mine].sum()), 1) for t in per_hour)
                od[a] = {self.pairs[k][1]: tuple(round(float(t[k]), 3) for t in per_hour) for k in mine}
        walks = dict.fromkeys([c.id for c in self.net.crosswalks], (self.cfg.pedestrians,))
        return Demand(entries, walks, od=od, bin_seconds=3600.0)

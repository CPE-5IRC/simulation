"""Traffic demand: how many vehicles and pedestrians, where from, where to."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from .network.compiled import CompiledNetwork


@dataclass(frozen=True)
class Demand:
    """Flows per time bin. Beyond the last bin, the last value holds.

    Destinations come either from ``turns`` (share of each following edge, per edge) or from ``od``
    (share of each exit, per entry). With ``od``, vehicles take the shortest open path.
    The share of an exit is one number, or one per bin when trips change during the day.
    Edges without a declared share use the default split between turns.
    """

    entries: dict[str, tuple[float, ...]]  # entry edge -> vehicles per hour, per bin
    pedestrians: dict[str, tuple[float, ...]] = field(default_factory=dict)  # crosswalk -> per hour
    turns: dict[str, dict[str, float]] = field(default_factory=dict)
    od: dict[str, dict[str, float | tuple[float, ...]]] = field(default_factory=dict)
    bin_seconds: float = 900.0
    variation: float = 0.0  # how much each entry differs from one day to the next, coefficient of variation
    default_split: dict[str, float] = field(default_factory=lambda: {"through": 0.7, "right": 0.15, "left": 0.15})

    def __post_init__(self) -> None:
        for flows in (self.entries, self.pedestrians):
            for key, values in flows.items():
                if not values or min(values) < 0:
                    raise ValueError(f"demand of {key}: needs at least one bin, never negative")
        if not 0 <= self.variation < 0.5:
            raise ValueError("variation must be between 0 and 0.5")
        if self.bin_seconds <= 0:
            raise ValueError("bin_seconds must be positive")
        missing = set(self.od) and set(self.entries) - set(self.od)
        if missing:
            raise ValueError(f"od is used but missing for {sorted(missing)}")

    @staticmethod
    def uniform(
        network, vehicles: float | tuple[float, ...], pedestrians: float | tuple[float, ...] = 0.0, **kwargs
    ) -> Demand:
        """Same flows on every entry and on every crosswalk."""
        vehicles, pedestrians = (x if isinstance(x, tuple) else (x,) for x in (vehicles, pedestrians))
        return Demand(
            dict.fromkeys(network.entries, vehicles),
            dict.fromkeys([c.id for c in network.crosswalks], pedestrians),
            **kwargs,
        )

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(asdict(self), indent=1))

    @staticmethod
    def load(path: str | Path) -> Demand:
        raw = json.loads(Path(path).read_text())
        for key in ("entries", "pedestrians"):
            raw[key] = {k: tuple(v) for k, v in raw[key].items()}
        raw["od"] = {
            a: {b: tuple(v) if isinstance(v, list) else v for b, v in to.items()} for a, to in raw["od"].items()
        }
        return Demand(**raw)


def compile_demand(demand: Demand, compiled: CompiledNetwork) -> dict[str, np.ndarray]:
    """Tables of flows per second, turning shares and cumulated destinations."""
    net = compiled.network
    entries, walks = sorted(demand.entries), [c.id for c in net.crosswalks]
    for what, given, known in (("edge", entries, compiled.edge_ids), ("crosswalk", demand.pedestrians, walks)):
        if set(given) - set(known):
            raise ValueError(f"demand on unknown {what}: {sorted(set(given) - set(known))}")
    rate = _flows(demand.entries, entries)
    tables = {
        "edge": np.array([compiled.edge_ids.index(e) for e in entries], np.int32),
        "rate": rate,
        "peak": rate.max(1),
        "walk_rate": _flows(demand.pedestrians, walks),
        "share": _turning_shares(demand, compiled),
        "od": np.zeros((1, 1, 1), np.float32),
    }
    if demand.od:
        shares = {(e, x): v if isinstance(v, tuple) else (v,) for e in entries for x, v in demand.od[e].items()}
        od = np.zeros((max(map(len, shares.values())), len(entries), len(net.exits)), np.float32)
        for (e, x), v in shares.items():
            od[:, entries.index(e), net.exits.index(x)] = [v[min(b, len(v) - 1)] for b in range(len(od))]
        if (od.sum(2) <= 0).any():
            raise ValueError("every entry needs at least one destination")
        tables["od"] = np.cumsum(od / od.sum(2, keepdims=True), 2)
    return tables


def _flows(flows: dict[str, tuple[float, ...]], order: list[str]) -> np.ndarray:
    """``[key, bin]`` users per second. Short series keep their last value."""
    bins = max([1, *map(len, flows.values())])
    out = np.zeros((max(1, len(order)), bins), np.float32)
    for i, key in enumerate(order):
        values = flows.get(key, (0.0,))
        out[i] = [values[min(b, len(values) - 1)] / 3600 for b in range(bins)]
    return out


def _turning_shares(demand: Demand, compiled: CompiledNetwork) -> np.ndarray:
    """Share of each following edge, aligned with ``next_edge``."""
    net, t = compiled.network, compiled.tables
    kind = {(m.from_edge, m.to_edge): m.turn for m in net.movements}
    out = np.zeros(len(t["next_edge"]), np.float32)
    for i, eid in enumerate(compiled.edge_ids):
        a, b = t["edge_n0"][i], t["edge_n0"][i + 1]
        targets = [compiled.edge_ids[t["next_edge"][k]] for k in range(a, b)]
        given = demand.turns.get(eid)
        if given is not None and set(given) - set(targets):
            raise ValueError(f"turns of {eid}: unreachable {sorted(set(given) - set(targets))}")
        for k, target in zip(range(a, b), targets, strict=True):
            share = given.get(target, 0.0) if given is not None else demand.default_split[kind[eid, target]]
            out[k] = share
        if b > a and out[a:b].sum() <= 0:
            raise ValueError(f"turns of {eid}: shares sum to zero")
        if b > a:
            out[a:b] /= out[a:b].sum()
    return out

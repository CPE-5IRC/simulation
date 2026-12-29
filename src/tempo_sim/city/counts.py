"""Traffic counts of the Lyon metropolis (Criter), attached to the streets of a network.

Criter publishes, for each counter, the mean flow of a working day, the busiest hour and its flow,
measured during a reference week. Other hours are estimated from the daily flow.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass

import numpy as np

from ..geometry import Projection, project
from ..network.model import Edge, Network


@dataclass(frozen=True)
class CountConfig:
    max_distance: float = 20.0  # from a counter to its street, m
    max_offset: float = 45.0  # between the published and the measured distance to the stop line, m
    hour_share: float = 0.07  # part of the daily flow in a busy hour that is not the peak. Assumption
    first_year: int = 2019  # older reference weeks are ignored


@dataclass(frozen=True)
class Count:
    name: str
    edge: str
    flows: tuple[float, ...]  # vehicles per hour, for each requested hour


def match_counts(
    features: list[dict], net: Network, projection: Projection, hours: tuple[int, ...], cfg: CountConfig
) -> list[Count]:
    """One count per counted street. Counters that fit no street, or two opposite ones, are left out."""
    counters = defaultdict(list)
    for f in features:
        p = f["properties"]
        usable = (p["typepostemesure"] or "").endswith("véhicules") and p["moyennejoursouvrable"]
        if usable and f["geometry"] and (p["anneereference"] or 0) >= cfg.first_year:
            lon, lat = f["geometry"]["coordinates"][:2]
            if projection.contains(lon, lat):
                counters[p["nom"]].append((*projection(lon, lat), p))
    by_edge: dict[str, list[Count]] = defaultdict(list)
    for name, points in sorted(counters.items()):  # one point per lane, all with the flow of the street
        x, y = np.mean([q[:2] for q in points], 0)
        p = points[0][2]
        edge = _street(net, name, x, y, p["distancelignearret"] or 0, cfg)
        if edge is not None:
            by_edge[edge].append(Count(name, edge, tuple(_flow(p, h, cfg) for h in hours)))
    return [
        max(same, key=lambda c: sum(c.flows))  # the smaller ones only count a turn or a side lane
        for _, same in sorted(by_edge.items())
    ]


def _flow(p: dict, hour: int, cfg: CountConfig) -> float:
    peak, day = float(p["debithorairemax"]), float(p["moyennejoursouvrable"])
    at = int(p["horairedebitmax"][:2])
    return peak if at == hour else min(peak, cfg.hour_share * day)


def _street(net: Network, name: str, x: float, y: float, to_line: float, cfg: CountConfig) -> str | None:
    """Edge that carries a counter: near it, with the right name and at the right distance of its end."""
    found = []
    for e in net.edges:
        gap, left = project(np.array(e.shape), x, y)
        offset = abs(left - to_line) if to_line > 0 else 0.0
        if gap <= cfg.max_distance and offset <= cfg.max_offset and _same_name(name, e):
            found.append((offset + gap, e.id))
    found.sort()
    if not found or (len(found) > 1 and to_line == 0):
        return None  # without the distance to the stop line, nothing tells the direction
    return found[0][1]


def _same_name(counter: str, edge: Edge) -> bool:
    """Counters are called ``number_street_from_to``."""
    parts = counter.split("_")
    street = parts[1] if len(parts) > 1 else counter
    return bool(_words(street) & _words(edge.name))


def _words(text: str) -> set[str]:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return {w for w in re.findall(r"[a-z]{4,}", plain)}

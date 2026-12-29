"""Command line: builds a district from its TOML description, then checks it against the counts."""

from __future__ import annotations

import argparse
import json
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ..config import SimConfig, load_config
from ..demand import Demand
from ..geometry import Projection
from ..network.model import Network
from ..simulation import Simulation
from .calibration import CalibrationConfig, Trips, geh
from .counts import Count, CountConfig, match_counts
from .osm import RoadConfig, build
from .plans import PlanConfig, fit_plans


@dataclass(frozen=True)
class CheckConfig:
    """Simulation used to compare the traffic with the counts."""

    cities: int = 8
    warm_up: float = 900.0  # s


@dataclass(frozen=True)
class SourceConfig:
    streets: str = "https://overpass-api.de/api/interpreter"
    counts: str = (
        "https://data.grandlyon.com/geoserver/metropole-de-lyon/ows?SERVICE=WFS&VERSION=2.0.0&request=GetFeature"
        "&typename=metropole-de-lyon:pvo_patrimoine_voirie.pvocomptagecriter&outputFormat=application/json"
        "&SRSNAME=EPSG:4326"
    )


@dataclass(frozen=True)
class DistrictConfig:
    name: str
    bbox: tuple[float, float, float, float]  # south, west, north, east
    hours: tuple[int, ...] = (8,)  # hours of a working day to reproduce
    plan_hours: tuple[int, ...] = ()  # hours the reference plan is made for, all by default
    sources: SourceConfig = field(default_factory=SourceConfig)
    roads: RoadConfig = field(default_factory=RoadConfig)
    counts: CountConfig = field(default_factory=CountConfig)
    calibration: CalibrationConfig = field(default_factory=CalibrationConfig)
    plans: PlanConfig = field(default_factory=PlanConfig)
    simulation: SimConfig = field(default_factory=SimConfig)
    check: CheckConfig = field(default_factory=CheckConfig)


def fetch(url: str, path: Path, query: str | None = None) -> dict:
    """Downloads a JSON document once, then reads the local copy."""
    if not path.exists():
        body = urllib.parse.urlencode({"data": query}).encode() if query else None
        request = urllib.request.Request(url, body, {"User-Agent": "tempo-sim"})
        with urllib.request.urlopen(request, timeout=120) as answer:
            raw = answer.read()
        json.loads(raw)  # never keep an error page
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    return json.loads(path.read_bytes())


def streets_query(cfg: DistrictConfig) -> str:
    box = ",".join(map(str, cfg.bbox))
    kinds = "|".join(cfg.roads.kinds)
    return (
        f'[out:json][timeout:90];way["highway"~"^({kinds})$"]({box});out body;>;out body;'
        f'relation["type"="restriction"]({box});out body;'
    )


def make(cfg: DistrictConfig, cache: Path) -> tuple[Network, Demand, list[Count], dict]:
    """Network, calibrated demand, counts used and quality of the calibration."""
    streets = fetch(cfg.sources.streets, cache / f"{cfg.name}-streets.json", streets_query(cfg))
    features = fetch(cfg.sources.counts, cache / "counts.json")["features"]
    net = build(streets["elements"], cfg.bbox, cfg.roads, cfg.name, cfg.plans.cycle)
    counts = match_counts(features, net, Projection(cfg.bbox), cfg.hours, cfg.counts)
    if not counts:
        raise ValueError("no counter fits a street of this district")
    trips = Trips(net, cfg.simulation, cfg.calibration)
    per_hour = [trips.fit(counts, h) for h in range(len(cfg.hours))]
    planned = [found for h, found in zip(cfg.hours, per_hour, strict=True) if h in (cfg.plan_hours or cfg.hours)]
    net = fit_plans(net, trips.turns(np.max(planned, 0)), cfg.simulation, cfg.plans)
    quality = {
        "fitted": [[trips.flows(t)[trips.index[c.edge]] for c in counts] for t in per_hour],
        "unseen": [trips.cross_validate(counts, h).tolist() for h in range(len(cfg.hours))],
    }
    return net, trips.demand(per_hour), counts, quality


def simulate(net: Network, demand: Demand, counts: list[Count], cfg: DistrictConfig, device: str | None) -> dict:
    """Flow of each counted street in the simulation, for each hour."""
    edges = [e.id for e in net.edges]
    rows = [edges.index(c.edge) for c in counts]
    sim = Simulation(net, demand, cfg.simulation, cities=cfg.check.cities, device=device)
    sim.advance(None, cfg.check.warm_up)
    flows, before = [], sim.departures()
    for _ in cfg.hours:
        sim.advance(None, 3600.0)
        now = sim.departures()
        flows.append((now - before).mean(0)[rows].tolist())
        before = now
    m = sim.metrics()
    asked = m["entered"] + m["outside"]
    return {
        "simulated": flows,
        "trips": float(asked.mean()),
        "unfinished": float((m["inside"] + m["outside"]).mean()),
        "delay": float(((m["delay"] + m["outside_time"]) / asked).mean()),
        "dropped": float((m["dropped"] + m["full"]).sum()),
    }


def summary(counts: list[Count], quality: dict, hours: tuple[int, ...]) -> str:
    lines = [f"{len(counts)} counted streets"]
    for h, hour in enumerate(hours):
        target = [c.flows[h] for c in counts]
        for kind in ("fitted", "unseen", "simulated"):
            gap = geh(quality[kind][h], target)
            lines.append(f"{hour:02d}h {kind:<10} GEH < 5: {np.mean(gap < 5):4.0%}   median GEH {np.median(gap):.1f}")
    lines.append(
        "simulated city: {trips:.0f} trips, {unfinished:.0f} unfinished, mean delay {delay:.0f} s".format(**quality)
    )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("output", type=Path, help="folder for network.json, demand.json and report.json")
    parser.add_argument("--cache", type=Path, default=Path("data"), help="downloaded files, delete them to refresh")
    parser.add_argument("--device")
    args = parser.parse_args()
    cfg = load_config(args.config, DistrictConfig)
    net, demand, counts, quality = make(cfg, args.cache)
    quality |= simulate(net, demand, counts, cfg, args.device)
    args.output.mkdir(parents=True, exist_ok=True)
    net.save(args.output / "network.json")
    demand.save(args.output / "demand.json")
    report = {"counts": [{"name": c.name, "edge": c.edge, "flows": c.flows} for c in counts], **quality}
    (args.output / "report.json").write_text(json.dumps(report, indent=1))
    lights = sum(bool(j.phases) for j in net.junctions)
    print(f"{cfg.name}: {len(net.edges)} streets, {len(net.junctions)} junctions, {lights} with lights")
    print(summary(counts, quality, cfg.hours))


if __name__ == "__main__":
    main()

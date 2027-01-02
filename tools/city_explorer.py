"""Generate an offline gallery or a standalone SUMO city."""

import argparse
import json
import random
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

from tempo_simulator import generate
from tempo_simulator.catalog import FAMILIES, scenario
from tools.build_atlas import geometry, points

ROOT = Path(__file__).resolve().parents[1]
TYPES = ["metropolis", "districts", "grid", "irregular", "river", "downtown"]
NAMES = {k: v[0] for k, v in FAMILIES.items()} | {
    "districts": "Quartiers mixtes",
    "metropolis": "Agglomération",
}


def custom(kind, seed, cols, rows, signals, interchanges=None, river=False):
    cfg = scenario("grid", "regular", seed)
    cfg["city"].update(
        topology=kind,
        cols=cols,
        rows=rows,
        main_roads=min(4, max(2, (cols + rows) // 5)),
        signalized_ratio=signals,
        one_way_ratio={"districts": 0.20, "downtown": 0.4}.get(kind, 0),
        min_road_length=90,
        max_road_length=190,
    )
    cfg["traffic"].update(
        vehicles_per_hour=240 * (cols + rows), pedestrians_per_hour=20 * cols * rows
    )
    if interchanges is not None:
        cfg["city"]["interchanges"] = interchanges
    if river:
        cfg["city"]["river"] = True
    if kind == "metropolis":
        cfg["traffic"].update(duration_s=600, profile="morning", zone_seed=seed)
        if interchanges:
            cfg["traffic"].update(profile="steady", axis_share=0.25)
    return cfg


def export(cfg, folder):
    summary = generate(cfg, folder)
    net = ET.parse(folder / "city.net.xml")
    traffic = ET.parse(folder / "traffic.rou.xml")
    paths = {r.get("id"): r.get("edges").split() for r in traffic.findall("route")}
    flow = Counter(e for v in traffic.findall("vehicle") for e in paths[v.get("route")])
    data = geometry(folder)
    if cfg["city"]["topology"] == "metropolis":
        data["gates"] = [
            [float(j.get("x")), float(j.get("y"))]
            for j in net.findall("junction")
            if j.get("id").startswith("g")
        ]
        routes = summary.get("interchange_paths", [])
        edges = {
            e.get("id"): e for e in net.findall("edge") if e.get("function") is None
        }
        data["access"] = {}
        for route in routes:
            ids = route["edges"]
            trace = []
            for eid in ids:
                lane = next(
                    l
                    for l in edges[eid].findall("lane")
                    if l.get("allow") != "pedestrian"
                )
                trace.extend(points(lane))
            entry = data["access"].setdefault(route["exit"], {"count": flow[ids[0]]})
            entry[route["destination"]] = trace
    data["roads"] = [
        [points(l), float(l.get("speed")), flow[e.get("id")]]
        for e in net.findall("edge")
        if e.get("function") is None
        for l in e.findall("lane")
        if l.get("allow") != "pedestrian"
    ]
    data["signals"] = [
        [float(j.get("x")), float(j.get("y")), j.get("id")]
        for j in net.findall("junction")
        if j.get("type", "").startswith("traffic_light")
    ]
    assert len(data["signals"]) == summary["signals"]
    name = NAMES[cfg["city"]["topology"]]
    if cfg["city"]["topology"] == "metropolis":
        name = (
            "Deux ponts"
            if summary["bridge"]
            else "Périphérique"
            if summary["axis_gates"]
            else "Centre et faubourgs"
        )
    return {
        "cfg": cfg,
        "name": name,
        "map": data,
        "stats": summary,
    }


def write(maps, path):
    path.parent.mkdir(exist_ok=True, parents=True)
    data = json.dumps(
        maps, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).replace("<", "\\u003c")
    html = (ROOT / "tools/city_explorer.html").read_text(encoding="utf-8")
    path.write_text(html.replace("/*DATA*/[]", data), encoding="utf-8")
    print(path.resolve())


def sample_cities(seed, count):
    """Stratify the sample by topology. Each city is reproducible from its JSON."""
    if count < 1:
        raise ValueError("Choose at least one city")
    rng = random.Random(seed)
    for i, city_seed in enumerate(rng.sample(range(1, 1_000_000_000), count)):
        motorway = i % 3 == 0
        cols = rng.randint(5 if motorway else 3, 9)
        rows = rng.randint(3, 8)
        exits = rng.randint(2, (cols + 1) // 2) if motorway else None
        yield custom(
            "metropolis",
            city_seed,
            cols,
            rows,
            round(rng.uniform(0.42, 0.82), 2),
            exits,
            i % 3 == 1,
        )


def gallery(root, seed=42, count=9):
    maps = []
    for cfg in sample_cities(seed, count):
        maps.append(export(cfg, root / str(cfg["city"]["seed"])))
    write(maps, root / "index.html")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--gallery", action="store_true")
    p.add_argument("--count", type=int, default=9)
    p.add_argument("--river", action="store_true")
    p.add_argument("--interchanges", type=int)
    p.add_argument("--type", choices=TYPES, default="districts")
    p.add_argument("--cols", type=int, default=8)
    p.add_argument("--rows", type=int, default=6)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--signals", type=float, default=0.75)
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    if args.gallery:
        gallery(
            args.output or ROOT / "scenarios" / f"metropolis-{args.seed}-{args.count}",
            args.seed,
            args.count,
        )
    else:
        folder = (
            args.output
            or ROOT / "scenarios" / f"{args.type}-{args.cols}x{args.rows}-{args.seed}"
        )
        write(
            [
                export(
                    custom(
                        args.type,
                        args.seed,
                        args.cols,
                        args.rows,
                        args.signals,
                        args.interchanges,
                        args.river,
                    ),
                    folder,
                )
            ],
            folder / "index.html",
        )

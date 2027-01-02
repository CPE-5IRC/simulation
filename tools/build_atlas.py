"""Export an offline, read-only view of simulated road and pedestrian traffic."""

import argparse
import json
import xml.etree.ElementTree as ET
from pathlib import Path

from tempo_simulator.catalog import FAMILIES, LEVELS


def points(obj):
    return [
        [round(float(v), 1) for v in point.split(",")[:2]]
        for point in obj.get("shape", "").split()
    ]


def geometry(folder):
    net = ET.parse(folder / "city.net.xml")
    roads = []
    crossings = []
    ends = {}
    for edge in net.findall("edge"):
        for lane in edge.findall("lane"):
            path = points(lane)
            if edge.get("function") == "crossing":
                crossings.append(path)
            elif edge.get("function") is None and lane.get("allow") != "pedestrian":
                roads.append([path, float(lane.get("speed"))])
                ends[edge.get("id"), lane.get("index")] = path[-1]
    lamps = {}
    for conn in net.findall("connection[@tl]"):
        key = conn.get("from"), conn.get("fromLane")
        if key in ends:
            lamps.setdefault(key, [ends[key], conn.get("tl"), []])[2].append(
                int(conn.get("linkIndex"))
            )
    nodes = [
        points(j)
        for j in net.findall("junction")
        if not j.get("id").startswith(":") and j.get("type") != "dead_end"
    ]
    bridge = json.loads((folder / "summary.json").read_text())["bridge"]
    river = None
    if bridge:
        river = (
            sum(float(net.find(f"junction[@id='{k}']").get("x")) for k in bridge) / 2
        )
    return {
        "roads": roads,
        "crossings": crossings,
        "lamps": list(lamps.values()),
        "nodes": nodes,
        "river": river,
    }


def build(folder):
    data = {}
    for kind, (name, _, _) in FAMILIES.items():
        base = folder / kind / "regular"
        data[kind] = {
            "title": name,
            **geometry(base),
            "frames": [
                json.loads((folder / kind / level / "frames.json").read_text())
                for level in LEVELS
            ],
            "checks": [
                json.loads((folder / kind / level / "check.json").read_text())
                for level in LEVELS
            ],
        }
    encoded = json.dumps(
        data, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).replace("<", "\\u003c")
    template = Path(__file__).with_name("atlas.html").read_text(encoding="utf-8")
    (folder / "index.html").write_text(
        template.replace("/*DATA*/{}", encoded), encoding="utf-8"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    build(parser.parse_args().folder)

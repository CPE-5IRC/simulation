"""Compile generated roads and verify actual SUMO movements."""

import math
import random
import subprocess
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

import sumo
import sumolib

from .layout import draw, orient


def compile_net(folder, pedestrian):
    tool = Path(sumo.SUMO_HOME) / "bin" / "netconvert"
    cmd = [
        str(tool),
        "-n",
        "city.nod.xml",
        "-e",
        "city.edg.xml",
        "-o",
        "city.net.xml",
        "--no-turnarounds",
        "--tls.layout",
        "incoming",
        "--tls.yellow.time",
        "3",
        "--tls.allred.time",
        "2",
        "--tls.green.time",
        "15",
    ]
    if pedestrian:
        cmd.extend(
            [
                "--sidewalks.guess",
                "--sidewalks.guess.max-speed",
                "16",
                "--crossings.guess",
            ]
        )
    run = subprocess.run(cmd, cwd=folder, check=False, timeout=60, capture_output=True)
    if run.returncode:
        raise ValueError(run.stderr.decode(errors="replace")[-1200:])
    (folder / "conversion.log").write_bytes(run.stderr)
    return sumolib.net.readNet(str(folder / "city.net.xml"))


def verify_access(net, gates):
    """Every car edge must be reachable from an entrance and lead to an exit."""
    roads = {edge for edge in net.getEdges() if edge.allows("passenger")}
    for direction, adjacent in ((0, "getOutgoing"), (1, "getIncoming")):
        pending = [net.getEdge(pair[direction]) for pair in gates]
        seen = set(pending)
        while pending:
            edge = pending.pop()
            for other in getattr(edge, adjacent)():
                if other in roads and other not in seen:
                    pending.append(other)
                    seen.add(other)
        if roads - seen:
            raise ValueError(
                f"Unreachable road: {min(e.getID() for e in roads - seen)}"
            )


def generate(
    folder: Path,
    *,
    seed: int,
    signalized_ratio=1.0,
    one_way_ratio=None,
    max_lanes=2,
    turning_lanes=False,
    pedestrian_crossings=False,
    **options,
):
    kind, layout = draw(seed=seed, **options)
    if kind == "crossing" and (not pedestrian_crossings or signalized_ratio != 1):
        raise ValueError("A mid-block crossing requires pedestrians and a signal")
    if one_way_ratio is None:
        one_way_ratio = 0.45 if kind == "downtown" else 0
    if not all(
        type(v) in (float, int) and 0 <= v <= 1
        for v in (one_way_ratio, signalized_ratio)
    ):
        raise ValueError("Ratios must be between zero and one")
    if type(max_lanes) is not int or not 1 <= max_lanes <= 3:
        raise ValueError("Expected 1 to 3 lanes")
    if type(turning_lanes) is not bool or type(pedestrian_crossings) is not bool:
        raise ValueError("Expected booleans")
    if max_lanes == 1 and turning_lanes:
        raise ValueError("Dedicated lanes require max_lanes >= 2")
    if layout.directed and one_way_ratio:
        raise ValueError("Fixed directions on the bypass and roundabout")
    if (
        kind in ("boulevard", "bypass") or (kind == "metropolis" and layout.axis)
    ) and max_lanes < 2:
        raise ValueError("This arterial requires at least two lanes")
    if layout.directed:
        removed = {(v, u) for u, v in layout.directed}
        target = len(removed)
    else:
        removed, target = orient(layout, seed, one_way_ratio)
    degree = Counter(k for pair in layout.streets for k in pair)
    weight = Counter(k for pair, main in layout.streets.items() if main for k in pair)
    order = [k for k in layout.junctions if k not in layout.uncontrolled]
    random.Random(f"signals:{seed}").shuffle(order)
    order.sort(key=lambda k: (degree[k], weight[k]), reverse=True)
    if kind == "metropolis":
        ramps = {
            k for pair, role in layout.directed.items() if role == "ramp" for k in pair
        }
        order.sort(key=lambda k: k in ramps, reverse=True)
    signals = set(order[: round(len(order) * signalized_ratio)])
    nodes = ET.Element("nodes")
    edges = ET.Element("edges")
    for k, (x, y) in layout.points.items():
        ET.SubElement(
            nodes,
            "node",
            id=k,
            x=f"{x:.5f}",
            y=f"{y:.5f}",
            type="traffic_light" if k in signals else "priority",
        )
    for (a, b), main in layout.streets.items():
        for u, v in ((a, b), (b, a)):
            if (u, v) in removed:
                continue
            lanes = min(max_lanes, 2) if main else 1
            # At an isolated junction a second approach lane can feed a turn
            # instead of continuing onto a second through lane beyond the light.
            if turning_lanes and len(order) == 1 and v.startswith("g"):
                lanes = 1
            if turning_lanes and degree[v] >= 3:
                lanes = min(max_lanes, lanes + 1)
            role = layout.directed.get((u, v))
            speed = "13.89" if main else "8.33"
            priority = "3" if main else "1"
            if role == "express":
                speed, priority, lanes = "22.22", "5", max_lanes
            elif role == "ramp":
                speed, priority, lanes = "13.89", "2", 1
            elif role == "circle":
                lanes, priority = 1, "3"
            elif main and kind == "boulevard":
                lanes = max_lanes
            edge = ET.SubElement(
                edges,
                "edge",
                {
                    "id": f"{u}_{v}",
                    "from": u,
                    "to": v,
                    "speed": speed,
                    "priority": priority,
                    "numLanes": str(lanes),
                },
            )
            if role == "circle":
                radius = math.hypot(*layout.points[u])
                start = math.atan2(layout.points[u][1], layout.points[u][0])
                angles = [start + math.tau * i / (8 * len(order)) for i in range(9)]
                edge.set(
                    "shape",
                    " ".join(
                        f"{radius * math.cos(a):.5f},{radius * math.sin(a):.5f}"
                        for a in angles
                    ),
                )
    for tree, ext in ((nodes, "nod"), (edges, "edg")):
        ET.indent(tree)
        ET.ElementTree(tree).write(folder / f"city.{ext}.xml")
    net = compile_net(folder, pedestrian_crossings)
    verify_access(net, layout.gates)
    if {tl.getID() for tl in net.getTrafficLights()} != signals:
        raise ValueError("Changed traffic light coverage")
    xml = ET.parse(folder / "city.net.xml")
    directions = defaultdict(set)
    for m in xml.findall("connection"):
        if not m.get("from").startswith(":"):
            directions[m.get("from"), m.get("fromLane")].add(m.get("dir").lower())
    dedicated = sum(m in ({"l"}, {"r"}) for m in directions.values())
    crossings = len(xml.findall("edge[@function='crossing']"))
    stats = {
        "topology": kind,
        "intersections": len(order),
        "signals": len(signals),
        "tees": sum(degree[k] == 3 for k in order),
        "five_way": sum(degree[k] == 5 for k in order),
        "six_way": sum(degree[k] == 6 for k in order),
        "one_way_requested": target,
        "one_way": len(removed),
        "roads": len(layout.streets) - len(layout.gates),
        "bridge": layout.bridge,
        "turn_only_lanes": dedicated,
        "crossings": crossings,
        "axis_gates": layout.axis,
        "directed_roles": {
            f"{a}_{b}": role for (a, b), role in layout.directed.items()
        },
    }
    if kind == "metropolis" and layout.axis:
        from .metropolis import verify_interchanges

        stats["interchange_paths"] = verify_interchanges(net, layout)
    return net, layout.gates, stats

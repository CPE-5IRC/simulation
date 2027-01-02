"""Temporary disruptions on named SUMO passenger lanes."""

import math
import xml.etree.ElementTree as ET


def write(folder, net, incidents, duration):
    if not isinstance(incidents, list):
        raise TypeError("incidents must be a list")
    lanes = {
        l.getID(): l
        for e in net.getEdges()
        for l in e.getLanes()
        if l.allows("passenger")
    }
    root = ET.Element("additional")
    used = set()
    closed = {}
    connections = (
        ET.parse(folder / "city.net.xml").findall("connection") if incidents else []
    )
    for i, event in enumerate(incidents):
        if not isinstance(event, dict):
            raise TypeError("Invalid incident")
        kind = event.get("type")
        expected = {"lane", "type", "begin_s", "end_s"}
        if kind == "slowdown":
            expected.add("speed_kmh")
        if kind not in ("closure", "slowdown") or set(event) != expected:
            raise ValueError("Expected closure or slowdown")
        begin, end = event["begin_s"], event["end_s"]
        if (
            type(begin) is not int
            or type(end) is not int
            or not 0 <= begin < end
            or begin >= duration
        ):
            raise ValueError(
                "Incident must begin during the scenario and have a positive duration"
            )
        key = event["lane"]
        if not isinstance(key, str) or key not in lanes or key in used:
            raise ValueError("Select a distinct passenger lane for each incident")
        used.add(key)
        lane = lanes[key]
        if kind == "slowdown":
            speed = event["speed_kmh"]
            if (
                type(speed) not in (int, float)
                or not math.isfinite(speed)
                or not 0 < speed < lane.getSpeed() * 3.6
            ):
                raise ValueError("Expected speed_kmh below nominal limit")
            sign = ET.SubElement(root, "variableSpeedSign", id=f"limit{i}", lanes=key)
            ET.SubElement(sign, "step", time=str(begin), speed=str(speed / 3.6))
            ET.SubElement(sign, "step", time=str(end), speed=str(lane.getSpeed()))
        else:
            edge = lane.getEdge()
            closed[key] = (begin, end)
            affected = [l.getID() for l in edge.getLanes() if l.allows("passenger")]
            if all(k in closed for k in affected) and max(
                closed[k][0] for k in affected
            ) < min(closed[k][1] for k in affected):
                raise ValueError("Leave a passenger lane open on the affected road")
            rerouter = ET.SubElement(
                root, "rerouter", id=f"block{i}", edges=edge.getID()
            )
            window = ET.SubElement(rerouter, "interval", begin=str(begin), end=str(end))
            ET.SubElement(window, "closingLaneReroute", id=key, disallow="all")
            # SUMO can change lanes inside the junction, including onto a
            # connector whose only destination is the blocked lane.
            feeders = {
                c.get("via")
                for c in connections
                if c.get("via")
                and c.get("to") == edge.getID()
                and c.get("toLane") == str(lane.getIndex())
            }
            for feeder in sorted(feeders):
                ET.SubElement(window, "closingLaneReroute", id=feeder, disallow="all")
    ET.indent(root)
    ET.ElementTree(root).write(folder / "incidents.add.xml")

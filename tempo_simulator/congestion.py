"""Optional training diagnostics. No changes to actions, observations or team cost."""

from math import floor
from xml.etree import ElementTree as ET

SPACE = 6.0  # generated vehicles: 4.3 m plus 1.7 m minimum gap


def saturation(stopped, length):
    capacity = max(1, floor(length / SPACE))
    return min(1.0, max(0.0, (stopped / capacity - 0.75) / 0.25))


class Congestion:
    def __init__(self, topology, folder):
        self.lanes = {
            lane: (key, a.length_m)
            for key, j in topology.items()
            for a in j.approaches
            for lane in a.lanes
        }
        self.links = {}
        for c in ET.parse(folder / "city.net.xml").findall("connection[@tl]"):
            lane = c.get("from") + "_" + c.get("fromLane")
            if lane in self.lanes:
                self.links.setdefault((lane, c.get("to")), []).append(
                    (int(c.get("linkIndex")), c.get("to") + "_" + c.get("toLane"))
                )

    def sample(self, sim, moving):
        """One unit per blocked lane-second. Check the actual leader's next road."""
        scores = {}
        states = {}
        tails = {}

        def closed(lane):
            if lane not in tails:
                tails[lane] = any(
                    v not in moving
                    and sim.vehicle.getLanePosition(v) - sim.vehicle.getLength(v)
                    < SPACE
                    for v in sim.lane.getLastStepVehicleIDs(lane)
                )
            return tails[lane]

        for lane, (node, length) in self.lanes.items():
            ids = sim.lane.getLastStepVehicleIDs(lane)
            if not ids:
                continue
            slow = [v for v in ids if v not in moving]
            if not slow:
                continue
            sat = saturation(len(slow), length)
            if sat:
                scores.setdefault(node, [0.0, 0])[0] += sat
            # SUMO orders lane vehicles from upstream to downstream.
            lead = ids[-1]
            if lead in moving or length - sim.vehicle.getLanePosition(lead) > SPACE:
                continue
            route = sim.vehicle.getRoute(lead)
            index = sim.vehicle.getRouteIndex(lead) + 1
            if not 0 < index < len(route):
                continue
            if node not in states:
                states[node] = sim.trafficlight.getRedYellowGreenState(node)
            exits = [
                target
                for link, target in self.links.get((lane, route[index]), ())
                if states[node][link] in "gG"
            ]
            if exits and all(closed(target) for target in exits):
                scores.setdefault(node, [0.0, 0])[1] += 1
        return scores

"""Two ideal SUMO E1 detectors per incoming signal lane."""

import xml.etree.ElementTree as ET
from dataclasses import dataclass

import libsumo as sim

UPSTREAM_M = 20
STOP_ZONE_M = 2


def write_loops(network, plans, path):
    lengths = {
        l.get("id"): float(l.get("length"))
        for l in ET.parse(network).findall("edge/lane")
    }
    root = ET.Element("additional")
    short = {}
    lanes = sorted(
        {lane for p in plans.values() for s in p.services for lane in s.lanes}
    )
    for lane in lanes:
        length = lengths[lane]
        if length < UPSTREAM_M:
            short[lane] = length
        ET.SubElement(
            root,
            "inductionLoop",
            id="up_" + lane,
            lane=lane,
            pos=str(max(0, length - UPSTREAM_M)),
            file="NUL",
        )
        size = min(length, STOP_ZONE_M)
        ET.SubElement(
            root,
            "inductionLoop",
            id="stop_" + lane,
            lane=lane,
            pos=str(-size),
            length=str(size),
            file="NUL",
        )
    ET.ElementTree(root).write(path)
    return {
        "type": "E1",
        "lanes": len(lanes),
        "upstream_m": UPSTREAM_M,
        "stop_zone_m": STOP_ZONE_M,
        "short_lanes_m": short,
    }


@dataclass(frozen=True, slots=True)
class LaneReading:
    upstream_present: bool
    stop_present: bool
    entries: int
    exits: int
    only_exit: str | None

    @property
    def estimated_vehicles(self) -> int:
        """Vehicles between loops, moving or stopped. Lane changes can bias this."""
        return max(0, self.entries - self.exits)


class Detector:
    """Cumulative counts survive phase changes and skipped policy decisions."""

    def __init__(self, plan):
        self.destinations = {}
        self.totals = {}
        for service in plan.services:
            for lane in service.lanes:
                exits = {
                    sim.lane.getEdgeID(link[0]) for link in sim.lane.getLinks(lane)
                }
                self.destinations[lane] = next(iter(exits)) if len(exits) == 1 else None
                self.totals[lane] = (0, 0)

    def sample(self, t):
        readings = {}
        for lane, destination in self.destinations.items():
            up = sim.inductionloop.getVehicleData("up_" + lane)
            stop = sim.inductionloop.getVehicleData("stop_" + lane)
            entries, exits = self.totals[lane]
            # E1 reports a vehicle each step it overlaps the loop. Count only
            # the front entering upstream and the rear leaving the stop zone.
            entries += sum(t - 1 < event[2] <= t for event in up)
            exits += sum(t - 1 < event[3] <= t for event in stop)
            self.totals[lane] = entries, exits
            readings[lane] = LaneReading(
                bool(up), bool(stop), entries, exits, destination
            )
        return readings

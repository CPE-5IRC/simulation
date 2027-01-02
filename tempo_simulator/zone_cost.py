"""Direct approaches, junction interiors, boundary exits and an unassigned ledger."""

from math import isclose
from xml.etree import ElementTree as ET


def pedestrian_rate(t, limits, *, base=0, cap=None):
    start, high, critical = limits
    if not 0 <= start < high < critical or base < 0 or (cap is not None and cap < 8):
        raise ValueError("Invalid pedestrian thresholds")
    if t <= 0:
        return 0
    if t <= high:
        return base + max(0, t - start) / (high - start)
    rate = 1 + 7 * ((t - high) / (critical - high)) ** 2
    return base + (rate if cap is None else min(rate, cap))


class Zones:
    def __init__(self, topology, folder, routes):
        self.keys = tuple(topology)
        self.incoming = {a.edge: k for k, j in topology.items() for a in j.approaches}
        paths = {
            r.get("id"): r.get("edges").split()[0] for r in routes.findall("route")
        }
        self.walk = {}
        roads = {
            e.get("id"): e
            for e in ET.parse(folder / "city.net.xml").findall("edge")
            if e.get("from")
        }
        # Clear ownership on uncontrolled links. Keep the upstream junction
        # only for terminal boundary edges, as in the original local reward.
        for key, edge in roads.items():
            source = edge.get("from")
            terminal = edge.get("to").startswith("g")
            self.incoming.setdefault(
                key, source if terminal and source in topology else None
            )
        self.car = {
            v.get("id"): self.incoming[paths[v.get("route")]]
            for v in routes.findall("vehicle")
        }
        for person in routes.findall("person"):
            walk = person.find("walk")
            edge = roads[walk.get("from")]
            # walks.py starts within 8 m of the crossing, in either direction.
            length = float(edge.find("lane").get("length"))
            side = "from" if float(person.get("departPos")) < length / 2 else "to"
            node = edge.get(side)
            dest = roads[walk.get("to")]
            if node not in (dest.get("from"), dest.get("to")):
                raise ValueError("Zone training requires local pedestrian trips")
            self.walk[person.get("id")] = node if node in topology else None

    def walk_adjustment(self, limits):
        delta = self.walk_cost.copy()
        options = limits if isinstance(limits, dict) else {"limits": limits}
        for owner, t in self.stopped_walks:
            delta[owner] -= (
                options["base"]
                if options.get("base_only")
                else pedestrian_rate(t, **options)
            )
        return delta

    def split(self, sim, reward, moving, walking):
        self.stopped_walks = []
        costs = dict.fromkeys((*self.keys, None), 0.0)
        self.waiting_walkers = dict.fromkeys(self.keys, 0)
        for key in sim.vehicle.getIDList():
            edge = sim.vehicle.getRoadID(key)
            if edge in self.incoming:
                self.car[key] = self.incoming[edge]
        # Queued insertions use the first approach. Internal and exit edges
        # retain their last owner. Each trip is charged exactly once per second.
        for group, owners, active in (
            (reward.cars, self.car, moving),
            (reward.walkers, self.walk, walking),
        ):
            if group is reward.walkers:
                before_walk = costs.copy()
            for key in group.open:
                costs[owners[key]] -= 1
                if key not in active:
                    if group is reward.walkers and owners[key] is not None:
                        self.waiting_walkers[owners[key]] += 1
                        self.stopped_walks.append((owners[key], group.wait[key]))
                    costs[owners[key]] -= group.extra(
                        min(group.wait[key], reward.config.cap_s)
                    )
        if not isclose(sum(costs.values()), reward.last.value, abs_tol=1e-7):
            raise ValueError("Zone costs do not sum to team reward")
        self.walk_cost = {k: before_walk[k] - costs[k] for k in self.keys}
        self.outside_walk_cost = before_walk[None] - costs[None]
        self.outside = costs.pop(None)
        return costs

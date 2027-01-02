"""Training-only penalties computed before committing a decision."""

from collections import Counter

import libsumo as sim

from .congestion import SPACE
from .signals import KEEP
from .zone_cost import pedestrian_rate


class Prevention:
    def __init__(self, settings, seconds, config):
        self.settings = settings
        self.seconds = seconds
        self.moving = config.vehicle_moving
        self.links = {}
        self.stats = Counter()

    def blocked(self, node, service):
        if node not in self.links:
            links = {}
            for i, group in enumerate(sim.trafficlight.getControlledLinks(node)):
                for lane, target, _via in group:
                    links.setdefault((lane, target.rsplit("_", 1)[0]), []).append(
                        (i, target)
                    )
            self.links[node] = links

        def closed(lane):
            return any(
                sim.vehicle.getLanePosition(v) - sim.vehicle.getLength(v) < SPACE
                and not self.moving(sim.vehicle.getSpeed(v))
                for v in sim.lane.getLastStepVehicleIDs(lane)
            )

        count = 0
        for lane in set(service.lanes):
            ids = sim.lane.getLastStepVehicleIDs(lane)
            if not ids:
                continue
            lead = ids[-1]
            if sim.lane.getLength(lane) - sim.vehicle.getLanePosition(lead) > SPACE:
                continue
            route = sim.vehicle.getRoute(lead)
            index = sim.vehicle.getRouteIndex(lead) + 1
            if not 0 < index < len(route):
                continue
            exits = [
                target
                for i, target in self.links[node].get((lane, route[index]), ())
                if service.state[i] in "Gg"
            ]
            count += int(bool(exits) and all(closed(x) for x in exits))
        return count

    def before(self, frame, actions, walkers):
        settings = self.settings
        costs = Counter()
        if settings["opportunity"]:
            missed = {}
            for k in frame.required:
                obs = frame.signals[k]
                for i in obs.legal:
                    if i >= 0 and i != actions[k] and obs.pending[i]:
                        for edge in obs.services[i].crossings:
                            missed[edge] = k
            if missed:
                for p in sim.person.getIDList():
                    k = missed.get(sim.person.getNextEdge(p))
                    if k is None or sim.person.getSpeed(p) >= 0.1:
                        continue
                    wait = walkers.wait.get(p, 0)
                    self.stats["missed60"] += int(wait >= 60)
                    rate = (
                        pedestrian_rate(wait, settings["limits"])
                        if "limits" in settings
                        else 0
                    )
                    costs[k] += self.seconds * rate
                    self.stats["missed"] += 1
                    self.stats["progressive"] += self.seconds * rate
        if settings["downstream"]:
            for k in frame.required:
                obs = frame.signals[k]
                a = actions[k]
                if a == KEEP and obs.mode == "green":
                    a = obs.service
                if a >= 0 and obs.services[a].lanes:
                    n = self.blocked(k, obs.services[a])
                    costs[k] += self.seconds * settings["downstream"] * n
                    self.stats["blocked"] += n
        return costs

"""Diagnostic only. Never expose SUMO person counts to the policy."""

from collections import Counter

import libsumo as sim

from tempo_simulator.signals import KEEP


class PedestrianTrace:
    def __init__(self):
        self.open = {}
        self.calls = []
        self.greens = []
        self.decisions = []

    def observe(self, frame, batch):
        t = frame.time_s
        persons = Counter(sim.person.getNextEdge(p) for p in sim.person.getIDList())
        for key, o in frame.signals.items():
            action = batch.get(key, o.legal[0])
            vehicle_green = o.mode == "green" and not o.services[o.service].crossings
            if vehicle_green and action != KEEP:
                self.greens.append(o.elapsed)
            for i, s in enumerate(o.services):
                if not s.crossings:
                    continue
                tag = key, i
                if o.mode == "green" and o.service == i and tag in self.open:
                    row = self.open.pop(tag)
                    row["green"] = t - 1
                    self.calls.append(row)
                if not o.pending[i]:
                    continue
                row = self.open.setdefault(tag, {"key": key, "service": i, "start": t})
                if i not in o.legal:
                    continue
                row.setdefault("legal", t)
                if action == i:
                    row["selected"] = t
                if key not in batch or not any(o.counts[i]):
                    continue
                cars = (
                    sum(x.estimated_vehicles for x in o.readings[o.service])
                    if vehicle_green
                    else None
                )
                self.decisions.append(
                    {
                        "t": t,
                        "key": key,
                        "service": i,
                        "age": o.waiting[i],
                        "persons": sum(persons[c] for c in s.crossings),
                        "cars": cars,
                        "elapsed": o.elapsed,
                        "chosen": action == i,
                        "held": vehicle_green and action == KEEP,
                        "switched_car": action >= 0
                        and not o.services[action].crossings,
                    }
                )

    def result(self):
        return {
            "calls": self.calls,
            "greens": self.greens,
            "decisions": self.decisions,
            "unfinished": len(self.open),
        }

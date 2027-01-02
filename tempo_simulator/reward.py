"""Training-only, network-wide costs. Never passed to local policies."""

from collections import defaultdict
from dataclasses import asdict, dataclass
from math import ceil, isfinite


@dataclass(frozen=True, slots=True)
class RewardConfig:
    wait_weight: float = 1.0
    ramp_s: int = 60
    cap_s: int = 120
    vehicle_wait_kmh: float = 5.0

    def __post_init__(self):
        if (
            type(self.wait_weight) not in (int, float)
            or not isfinite(self.wait_weight)
            or self.wait_weight < 0
            or type(self.vehicle_wait_kmh) not in (int, float)
            or not isfinite(self.vehicle_wait_kmh)
            or self.vehicle_wait_kmh < 0
            or any(type(s) is not int or s < 1 for s in (self.ramp_s, self.cap_s))
        ):
            raise ValueError("Invalid waiting cost")

    def vehicle_moving(self, speed_mps: float) -> bool:
        return speed_mps > self.vehicle_wait_kmh / 3.6


@dataclass(frozen=True, slots=True)
class Reward:
    time_s: int
    vehicles: int
    pedestrians: int
    vehicle_extra: float
    pedestrian_extra: float

    @property
    def value(self):
        return -(
            self.vehicles
            + self.pedestrians
            + self.vehicle_extra
            + self.pedestrian_extra
        )


class Cohort:
    def __init__(self, departures, config):
        self.schedule = defaultdict(list)
        for t, key in departures:
            self.schedule[t].append(key)
        self.config = config
        self.open = set()
        self.wait = {}
        self.seconds = 0
        self.units = 0

    def advance(self, t, arrivals, moving):
        for key in self.schedule.pop(t, ()):
            self.open.add(key)
            self.wait[key] = 0
        self.open.difference_update(arrivals)
        # Includes queued insertions. Moving does not erase accumulated waiting.
        units = 0
        for key in self.open.difference(moving):
            self.wait[key] += 1
            units += min(self.wait[key], self.config.cap_s)
        self.seconds += len(self.open)
        self.units += units
        return len(self.open), self.extra(units)

    def extra(self, units):
        return self.config.wait_weight * units / self.config.ramp_s

    def report(self):
        waits = sorted(self.wait.values())
        n = len(waits)
        return {
            "requested": n,
            "unfinished": len(self.open),
            "system_s": self.seconds,
            "wait_s": sum(waits),
            "mean_wait_s": sum(waits) / n if n else None,
            "p95_wait_s": waits[ceil(0.95 * n) - 1] if n else None,
            "max_wait_s": waits[-1] if n else None,
            "extra_cost": self.extra(self.units),
        }


class TeamReward:
    def __init__(self, config):
        self.config = config
        self.last = None
        self.time_s = 0

    def start(self, routes):
        def cohort(tag):
            return Cohort(
                (
                    (int(row.get("depart")), row.get("id"))
                    for row in routes.findall(tag)
                ),
                self.config,
            )

        self.cars = cohort("vehicle")
        self.walkers = cohort("person")

    def advance(self, t, arrived_cars, moving_cars, arrived_walkers, moving_walkers):
        if t != self.time_s:
            raise ValueError("Expected one reward per simulated second")
        cars, a = self.cars.advance(t, arrived_cars, moving_cars)
        walkers, b = self.walkers.advance(t, arrived_walkers, moving_walkers)
        self.time_s += 1
        self.last = Reward(self.time_s, cars, walkers, a, b)
        return self.last

    def report(self):
        cars = self.cars.report()
        walkers = self.walkers.report()
        return {
            "config": asdict(self.config),
            "vehicles": cars,
            "pedestrians": walkers,
            "truncated": bool(cars["unfinished"] or walkers["unfinished"]),
            "return": -sum(c["system_s"] + c["extra_cost"] for c in (cars, walkers)),
        }

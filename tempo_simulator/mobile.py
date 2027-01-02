"""Synthetic phones. No route, lane, signal or controller data in a message."""

from dataclasses import asdict, dataclass, replace
from math import isfinite
from random import Random

import libsumo as sim


@dataclass(frozen=True, slots=True)
class MobileConfig:
    percent: float
    period_s: int = 5
    seed: int = 0
    sigma_m: float = 0

    def __post_init__(self):
        if type(self.percent) not in (int, float) or not 0 <= self.percent <= 100:
            raise ValueError("Participation must be between 0 and 100 percent")
        if type(self.period_s) is not int or self.period_s not in (5, 10):
            raise ValueError("Expected 5 or 10 seconds")
        if (
            type(self.sigma_m) not in (int, float)
            or not isfinite(self.sigma_m)
            or self.sigma_m < 0
        ):
            raise ValueError("Invalid position noise")
        if type(self.seed) is not int:
            raise ValueError("Expected integer mobile seed")


@dataclass(frozen=True, slots=True)
class Position:
    trip_id: str
    sequence: int
    measured_s: int
    received_s: int
    x_m: float
    y_m: float
    accuracy_m: float
    speed_mps: float
    bearing_deg: float | None


@dataclass(frozen=True, slots=True)
class Phone:
    trip_id: str
    rank: float
    offset_s: int


def phone(seed, vehicle):
    # Independent from SUMO's random stream and the order of vehicle insertions.
    rng = Random(f"tempo-mobile:{seed}:{vehicle}")
    return Phone(f"{rng.getrandbits(96):024x}", rng.random() * 100, rng.randrange(10))


def noisy_position(p: Position, sigma_m: float):
    if not sigma_m:
        return p
    rng = Random(f"{p.trip_id}:{p.measured_s}")
    return replace(
        p,
        x_m=p.x_m + rng.gauss(0, sigma_m),
        y_m=p.y_m + rng.gauss(0, sigma_m),
        accuracy_m=1.51 * sigma_m,
    )


class Transmitter:
    """One optional phone per trip. Tick once per simulated second, before decisions."""

    def __init__(self, config):
        self.config = config
        self.active = {}
        self.participants = 0
        self.messages = 0
        self.senders = 0

    def tick(self, t):
        cfg = self.config
        if not cfg.percent:
            return ()
        for v in sim.simulation.getDepartedIDList():
            device = phone(cfg.seed, v)
            if device.rank < cfg.percent:
                self.active[v] = (device, 0)
                self.participants += 1
        for v in sim.simulation.getArrivedIDList():
            self.active.pop(v, None)
        batch = []
        for v, (device, seq) in self.active.items():
            if (t - device.offset_s) % cfg.period_s:
                continue
            x, y = sim.vehicle.getPosition(v)
            speed = sim.vehicle.getSpeed(v)
            bearing = sim.vehicle.getAngle(v) % 360 if speed >= 0.1 else None
            batch.append(
                noisy_position(
                    Position(device.trip_id, seq + 1, t, t, x, y, 0.0, speed, bearing),
                    cfg.sigma_m,
                )
            )
            self.active[v] = (device, seq + 1)
            self.senders += seq == 0
        self.messages += len(batch)
        return tuple(batch)

    def report(self):
        return {
            **asdict(self.config),
            "participants": self.participants,
            "senders": self.senders,
            "messages": self.messages,
        }

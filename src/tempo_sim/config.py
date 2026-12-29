"""Configuration of the simulation. Every number a scenario may want to change lives here."""

from __future__ import annotations

import dataclasses
import math
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import get_type_hints


@dataclass(frozen=True)
class DriverConfig:
    """Distribution of driver behaviour. ``*_cv`` are coefficients of variation between drivers."""

    accel: float = 2.5  # m/s2, with headway: set to match the Cerema saturation flows
    accel_cv: float = 0.15
    decel: float = 2.0  # comfortable braking, m/s2
    headway: float = 1.75  # desired time headway, s
    headway_cv: float = 0.2
    min_gap: float = 2.0  # m
    exit_margin: float = 2.5  # a rear this close to the exit is clear of crossing traffic, m
    # Mean free speed relative to the limit, for each limit in km/h. ONISR 2024 at 50, in city streets at night.
    # At 30 it is an assumption: British sites at 20 mph give 1.2, on roads known to be faster than most.
    free_speed: tuple[tuple[float, float], ...] = ((30.0, 1.1), (50.0, 0.96))
    speed_factor_cv: float = 0.155
    rush_share: float = 0.3  # drivers who speed up to catch a green light. Assumption, no measurement found
    rush_gain: float = 0.15  # how much faster they want to go
    light_sight: float = 100.0  # distance from which a light is seen, m
    reaction: float = 0.4  # delay of an attentive first driver when the light turns green, s
    reaction_cv: float = 0.35
    yellow_decel: float = 3.0  # a driver goes at yellow if stopping needs more than this, m/s2
    yellow_decel_cv: float = 0.2
    critical_gap: float = 3.0  # time left before the rival arrives, once the way is clear, s. Set on HCM capacities
    critical_gap_cv: float = 0.2
    distraction_share: float = 0.15  # stops during which the driver looks away (roadside surveys: 15 %)
    distraction_delay: float = 2.0  # mean delay to start again after looking away, s (Florida DOT: up to 2 s)
    late_clearing: float = 2.0  # a vehicle waiting for a gap may still leave this long after red, s
    noise: float = 0.2  # intensity Q of the acceleration noise, m2/s3 (Treiber and Kesting 2017)
    block_junction_prob: float = 0.0  # chance to enter a junction without room to leave it
    courtesy_wait: float = 8.0  # after this wait, stopped traffic lets yielding vehicles in, s
    hard_braking: float = 6.0  # a driver who would need more to stop goes on, m/s2
    max_braking: float = 8.0  # m/s2


@dataclass(frozen=True)
class LaneChangeConfig:
    cooldown: float = 5.0  # time between two optional changes, s
    min_gain: float = 10.0  # extra free road that makes a change worthwhile, m
    crowded_gap: float = 40.0  # no optional change with more free road than this, m
    margin: float = 1.0  # smallest gap accepted at both ends, m
    front_headway: float = 0.5  # added for each m/s of approach to the vehicle ahead, s
    rear_headway: float = 1.0  # left to the vehicle behind, s
    urgent_distance: float = 60.0  # closer to the junction, a needed change takes half that headway, m
    give_up_wait: float = 2.0  # stuck this long in a wrong lane, a driver takes its turn, s


@dataclass(frozen=True)
class VehicleConfig:
    length: float = 4.6
    length_std: float = 0.3


@dataclass(frozen=True)
class EnergyConfig:
    """Energy of an average car, from the forces on it. Orders of magnitude, to compare controllers."""

    mass: float = 1400.0  # kg, with its passengers
    inertia: float = 1.05  # rotating parts
    rolling: float = 0.010
    drag_area: float = 0.65  # m2
    engine: float = 0.34  # mechanical energy at the wheels for one unit of petrol, beyond idling
    idling: float = 6300.0  # W of petrol, 0.7 L/h
    motor: float = 0.85  # battery to wheels
    regeneration: float = 0.6  # wheels to battery when braking
    auxiliary: float = 500.0  # W, electric car


@dataclass(frozen=True)
class PedestrianConfig:
    speed: float = 1.25  # m/s, never below the 1 m/s used to compute clearance times
    speed_std: float = 0.15


@dataclass(frozen=True)
class SignalConfig:
    """Safety rules of the local controller. Values from the IISR (part 6) and the Lyon guide."""

    min_green: float = 6.0
    yellow: float = 3.0
    clearance_speed: float = 10.0  # vehicles, m/s
    pedestrian_speed: float = 1.0  # m/s
    pedestrian_margin: float = 1.0  # s
    max_wait: float = 120.0
    max_wait_pedestrian: float = 90.0
    watchdog: float = 5.0  # no order for this long: fixed plan
    recovery: float = 30.0  # regular orders for this long: back to remote control
    call_distance: float = 20.0  # a vehicle stopped this close to the line asks for its light, m
    rest_anticipation: float = 2.0  # at rest in red, green comes this long before a vehicle at the limit, s (Cerema)


@dataclass(frozen=True)
class SensorConfig:
    """Camera zone and loops at each stop line. Error rates are assumptions to calibrate."""

    camera_range: float = 75.0
    miss_near: float = 0.05
    miss_far: float = 0.15
    far_from: float = 50.0
    stopped_speed: float = 1.4  # m/s
    hidden_time: float = 3.0  # a missed vehicle stays missed this long, s
    loops: tuple[float, ...] = (0.0, 20.0, 100.0)  # distance to the stop line, m
    period: float = 1.0
    latency: float = 1.0
    failure_rate: float = 0.0  # failures per approach lane and per hour
    repair_time: float = 300.0  # mean, s


@dataclass(frozen=True)
class SimConfig:
    dt: float = 0.5
    max_vehicles: int | None = None  # per city, enough to fill every lane by default
    max_pedestrians: int = 24  # per crosswalk
    driver: DriverConfig = field(default_factory=DriverConfig)
    lane_change: LaneChangeConfig = field(default_factory=LaneChangeConfig)
    vehicle: VehicleConfig = field(default_factory=VehicleConfig)
    energy: EnergyConfig = field(default_factory=EnergyConfig)
    pedestrian: PedestrianConfig = field(default_factory=PedestrianConfig)
    signal: SignalConfig = field(default_factory=SignalConfig)
    sensor: SensorConfig = field(default_factory=SensorConfig)

    def __post_init__(self) -> None:
        if not 0.05 <= self.dt <= 1.0:
            raise ValueError("dt must be between 0.05 and 1 s")
        if self.max_vehicles is not None and self.max_vehicles < 1 or self.max_pedestrians < 1:
            raise ValueError("capacities must be positive")
        for name in ("period", "latency"):
            steps = getattr(self.sensor, name) / self.dt
            if abs(steps - round(steps)) > 1e-6:
                raise ValueError(f"sensor.{name} must be a multiple of dt")
        delay = self.sensor.latency / self.sensor.period
        if abs(delay - round(delay)) > 1e-6:
            raise ValueError("sensor.latency must be a multiple of sensor.period")

    def steps(self, seconds: float) -> int:
        """Number of steps covering at least ``seconds``."""
        return math.ceil(round(seconds / self.dt, 6))


def from_dict[T](cls: type[T], values: dict) -> T:
    """Builds nested settings from a parsed TOML table. Missing keys keep their default, unknown keys are an error."""
    hints = get_type_hints(cls)
    if unknown := set(values) - {f.name for f in dataclasses.fields(cls)}:
        raise ValueError(f"unknown keys in {cls.__name__}: {sorted(unknown)}")
    out = {}
    for key, value in values.items():
        if dataclasses.is_dataclass(hints[key]):
            value = from_dict(hints[key], value)
        elif isinstance(value, list):
            value = tuple(value)
        out[key] = value
    return cls(**out)


def load_config[T](path: str | Path, cls: type[T] = SimConfig) -> T:
    """Reads settings from a TOML file."""
    with open(path, "rb") as f:
        return from_dict(cls, tomllib.load(f))

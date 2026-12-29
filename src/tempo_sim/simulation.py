"""Public interface of the simulation. Nothing else is needed to run, train on or display a city."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import numpy as np
import warp as wp

from .config import SimConfig
from .core import load, pedestrians, sensors, signals, traffic
from .core.types import (
    FAR,
    MAX_OUTSIDE,
    METRICS,
    NOBODY,
    PACK,
    WAIT_BIN,
    WAIT_BINS,
    City,
    Net,
    Params,
    Reading,
    Scratch,
    Signals,
    Source,
    Vehicles,
    Walkers,
)
from .demand import Demand, compile_demand
from .network.compiled import CompiledNetwork, compile_network, next_hops
from .network.model import Network

NO_ORDER = signals.NO_ORDER


@dataclass(frozen=True)
class Observation:
    """What a controller may use. Warp arrays overwritten by the next step, first axis is the city.

    Lanes, crosswalks, junctions and phases follow the order of the network: ``network.lanes``,
    ``network.crosswalks``, ``network.junctions`` and ``junction.phases``.
    """

    stopped: wp.array  # [city, lane] vehicles in the camera zone
    moving: wp.array
    next_arrival: wp.array  # s, very large when nobody comes
    fastest: wp.array  # highest speed in the camera zone, m/s
    passages: wp.array  # [city, lane, loop] counted since the last reset
    occupied: wp.array  # 1 if a vehicle stood on the loop
    walkers: wp.array  # [city, crosswalk] pedestrians waiting
    walkers_wait: wp.array  # longest wait, s
    age: wp.array  # [city, lane] seconds since a failed sensor last answered
    phase: wp.array  # [city, junction]
    phase_time: wp.array  # seconds of green
    changing: wp.array  # steps left before the next phase, 0 during a green
    allowed: wp.array  # [city, junction, phase] orders accepted now
    fallback: wp.array  # [city, junction] 1 when the local plan is in charge

    def numpy(self) -> dict[str, np.ndarray]:
        """Copies, safe to keep."""
        return {name: getattr(self, name).numpy().copy() for name in self.__dataclass_fields__}


@dataclass(frozen=True)
class Load:
    """True cost of the traffic per junction, for rewards and evaluation only. Never show it to a controller."""

    lost: wp.array  # seconds lost each second by vehicles
    outside: wp.array
    walkers: wp.array


@wp.kernel
def _fill(data: wp.array2d(dtype=Any), mask: wp.array(dtype=wp.int32), value: float):
    e, i = wp.tid()
    if mask[e] == 1:
        data[e, i] = data.dtype(value)


@wp.kernel
def _tick(city: City):
    e = wp.tid()
    city.step[e] = city.step[e] + 1


class Simulation:
    """``cities`` independent copies of one network, advanced together.

    The same seed always gives the same demand and drivers, whatever orders are sent.
    """

    def __init__(
        self,
        network: Network,
        demand: Demand,
        config: SimConfig | None = None,
        *,
        cities: int = 1,
        device: str | None = None,
    ) -> None:
        self.config = config or SimConfig()
        self.network, self.demand, self.cities = network, demand, cities
        self.compiled: CompiledNetwork = compile_network(network, self.config)
        self.entries = sorted(demand.entries)
        self.device = wp.get_device(device)
        self._initial: list[tuple[wp.array, float]] = []
        with wp.ScopedDevice(self.device):
            self._allocate()
        self.reset()

    # -- Life cycle ---------------------------------------------------------------------------

    def reset(
        self,
        seeds: int | Iterable[int] = 0,
        *,
        cities: Iterable[int] | None = None,
        scale: float | Iterable[float] | np.ndarray = 1.0,
        start: float | Iterable[float] = 0.0,
    ) -> Observation:
        """Restarts the given cities (all by default) empty, with new seeds.

        ``scale`` multiplies the demand, with one value, one per city, or one per city and entry (in the
        order of ``entries``). ``start`` is the time of the demand at which each city begins, in seconds.
        """
        chosen = self._chosen(cities)
        seeds = np.arange(len(chosen)) + seeds if isinstance(seeds, int | np.integer) else np.asarray(list(seeds))
        self._write(self._city.seed, chosen, seeds)
        scale = np.asarray(scale, np.float32)
        scale = np.broadcast_to(scale[:, None] if scale.ndim == 1 else scale, (len(chosen), len(self.entries)))
        self._write(self._source.scale, chosen, scale)
        self._write(self._source.walk_scale, chosen, scale.mean(1))
        self._write(self._city.start, chosen, start)
        mask = np.zeros(self.cities, np.int32)
        mask[chosen] = 1
        mask = wp.array(mask, dtype=wp.int32, device=self.device)
        for array, value in self._initial:
            self._launch(_fill, array.shape, [array, mask, float(value)])
        if self._rerouted:
            self._write(self._source.hop, chosen, self._open_hops)
        self._launch(signals.start, self._shape_j, [self._net, self._params, self._signals, mask])
        return self.observe()

    def step(self, orders: wp.array | np.ndarray | None = None) -> None:
        """Advances every city by ``config.dt``.

        ``orders[city, junction]`` is the wanted phase. ``None`` or ``NO_ORDER`` means silence: after
        the watchdog delay, the local controller runs its fixed plan.
        """
        self._advance(self._orders(orders), 1)

    def advance(self, orders: wp.array | np.ndarray | None, seconds: float) -> Observation:
        """Repeats the same orders for ``seconds``, then returns what the sensors deliver."""
        self._advance(self._orders(orders), self.config.steps(seconds))
        return self.observe()

    # -- Reading ------------------------------------------------------------------------------

    def observe(self) -> Observation:
        sig = self._signals
        return Observation(
            **{name: getattr(self._view, name) for name in Reading.vars}, age=self._age,
            phase=sig.phase, phase_time=sig.phase_time, changing=sig.change, allowed=sig.allowed, fallback=sig.fallback,
        )  # fmt: skip

    def load(self) -> Load:
        self._lost.zero_()
        self._launch(load.count_lost, self._slots, [self._net, self._vehicles, self._lost])
        self._launch(
            load.count_waiting, self.cities,
            [self._net, self._source, self._walkers, self._outside, self._waiting],
        )  # fmt: skip
        return Load(self._lost, self._outside, self._waiting)

    def metrics(self) -> dict[str, np.ndarray]:
        """Totals since the last reset, one value per city. Unfinished trips are reported too."""
        out = dict(zip(METRICS, self._total.numpy().T.copy(), strict=True))
        out["inside"] = (self._vehicles.el.numpy() >= 0).sum(1)
        out["outside"] = (self._source.arrivals.numpy() - self._source.inserted.numpy()).sum(1)
        out["petrol"] += out["outside_time"] * self.config.energy.idling * 1e-6
        out["electricity"] += out["outside_time"] * self.config.energy.auxiliary * 1e-6
        waits = self._waits.numpy()
        rank = np.ceil(0.95 * waits.sum(1, keepdims=True)).clip(1)
        out["wait_p95"] = (np.argmax(waits.cumsum(1) >= rank, 1) + 1) * WAIT_BIN * (waits.sum(1) > 0)
        return out

    def departures(self) -> np.ndarray:
        """True number of vehicles that left each edge since the last reset, ``[city, edge]``."""
        return np.add.reduceat(self._left.numpy(), self.compiled.tables["edge_lane0"], axis=1)

    def snapshot(self, city: int = 0) -> dict[str, np.ndarray]:
        """Exact state of one city, for viewers and tests."""
        v = self._vehicles
        el = v.el.numpy()[city]
        here = el >= 0
        out = {
            name: getattr(v, name).numpy()[city][here] for name in ("uid", "pos", "speed", "moved", "length", "plan")
        }
        lights = {name: getattr(self._signals, name).numpy()[city].copy() for name in ("light", "wait")}
        walk, slot = np.nonzero(self._walkers.x.numpy()[city] > -1.5)
        walkers = {"crosswalk": walk, "walked": self._walkers.x.numpy()[city][walk, slot]}  # m, -1 when waiting
        return out | lights | walkers | {"element": el[here]}

    @property
    def time(self) -> np.ndarray:
        return self._city.step.numpy() * self.config.dt

    # -- Events -------------------------------------------------------------------------------

    def set_closed(self, edge: str, closed: bool = True, *, cities: Iterable[int] | None = None) -> None:
        """Closes or reopens a street direction. Vehicles already on it leave normally."""
        chosen = self._chosen(cities)
        state = self._city.closed.numpy()
        state[chosen, self.compiled.edge_ids.index(edge)] = int(closed)
        self._city.closed.assign(state)
        if self._source.use_od:
            self._rerouted = True
            hop, known = self._source.hop.numpy(), self._detours
            for e in chosen:
                key = frozenset(np.flatnonzero(state[e]).tolist())
                if key not in known:
                    known[key] = next_hops(self.compiled, key)
                hop[e] = known[key]
            self._source.hop.assign(hop)

    # -- Internals ----------------------------------------------------------------------------

    def _advance(self, orders: wp.array, steps: int) -> None:
        net, prm, src, city = self._net, self._params, self._source, self._city
        v, s, sig, w = self._vehicles, self._scratch, self._signals, self._walkers
        total, launch = self._total, self._launch
        self._slots = slots = self._used_slots(steps)
        walks = (self.cities, net.n_walks)
        for _ in range(steps):
            sig.call.zero_()
            sig.near.zero_()
            launch(signals.call_vehicles, slots, [net, prm, v, sig])
            if net.n_walks:
                launch(pedestrians.walk, walks, [net, prm, src, city, sig, w, s, total])
            launch(signals.run_signals, self._shape_j, [net, prm, sig, orders, total])

            launch(traffic.clear_elements, s.occupied.shape, [s])
            self._locate()
            launch(traffic.perceive, slots, [net, sig, prm, v, s])
            launch(traffic.drive, slots, [net, prm, city, sig, s, v, *self._next])
            launch(traffic.settle, slots, [net, prm, src, city, v, *self._next, total, self._waits, self._left])
            self._locate()
            s.claim.fill_(NOBODY)
            launch(traffic.ask_lane, slots, [net, prm, src, city, v, s])
            launch(traffic.change_lane, slots, [net, prm, v, s])
            launch(traffic.insert, self.cities, [net, prm, src, city, v, s, total])
            launch(_tick, self.cities, [city])
            self._sense()

    def _used_slots(self, steps: int) -> tuple[int, int]:
        """Vehicle slots worth visiting during ``steps``.

        A new vehicle takes the first free slot, and at most one enters per entry and per step.
        """
        self._highest.zero_()
        self._launch(traffic.highest_slot, self._shape_v, [self._vehicles, self._highest])
        cities, capacity = self._shape_v
        return cities, min(capacity, int(self._highest.numpy()[0]) + steps * self._source.edge.shape[0])

    def _locate(self) -> None:
        self._scratch.cell.fill_(-1)
        self._launch(traffic.locate, self._slots, [self._net, self._vehicles, self._scratch])

    def _sense(self) -> None:
        """The last reading of the ring is being measured, the first one is next to be delivered."""
        cfg, net, ring = self.config.sensor, self._net, self._ring
        lanes = (self.cities, net.n_lanes)
        self._launch(sensors.count_loops, self._slots, [net, self._vehicles, self._loops, ring[-1]])
        self._clock += 1
        if self._clock % self.config.steps(cfg.period):
            return
        self._launch(sensors.watch_lanes, self._slots, [net, self._params, self._city, self._vehicles, ring[-1]])
        if net.n_walks:
            self._launch(sensors.watch_walkers, (self.cities, net.n_walks), [self._walkers, ring[-1]])
        if cfg.failure_rate > 0:
            chances = cfg.failure_rate * cfg.period / 3600, cfg.period / cfg.repair_time
            self._launch(sensors.fail_and_repair, lanes, [self._city, *chances, self._down])
        self._launch(sensors.deliver, lanes, [ring[0], self._down, cfg.period, self._view, self._age])
        wp.copy(self._view.walkers, ring[0].walkers)
        wp.copy(self._view.walkers_wait, ring[0].walkers_wait)
        ring.append(ring.pop(0))
        self._launch(sensors.clear_lanes, lanes, [ring[-1]])

    def _launch(self, kernel, dim, inputs) -> None:
        wp.launch(kernel, dim, inputs, device=self.device)

    def _orders(self, orders) -> wp.array:
        if orders is None:
            return self._silence
        if isinstance(orders, wp.array):
            return orders.to(self.device)  # a GPU reading the memory of the CPU corrupts every later launch
        orders = np.broadcast_to(np.asarray(orders, np.int32), self._shape_j)
        return wp.array(orders, dtype=wp.int32, device=self.device)

    def _chosen(self, cities: Iterable[int] | None) -> np.ndarray:
        return np.arange(self.cities) if cities is None else np.asarray(list(cities), int)

    @staticmethod
    def _write(array: wp.array, rows: np.ndarray, values) -> None:
        data = array.numpy()
        data[rows] = values
        array.assign(data)

    def _state(self, shape: tuple[int, ...], dtype=wp.float32, value: float = 0) -> wp.array:
        """Allocates an array that ``reset`` brings back to ``value``."""
        array = wp.full((self.cities, *shape), value, dtype=dtype)
        self._initial.append((array.reshape((self.cities, -1)), value))
        return array

    def _allocate(self) -> None:
        cfg, c, t, n = self.config, self.compiled, self.compiled.tables, self.cities
        i32, f32 = wp.int32, wp.float32
        lanes, walks, loops = c.n_lanes, len(self.network.crosswalks), len(cfg.sensor.loops)
        nj, phases, groups = t["phase_green"].shape
        nv, nw = self._capacity(), max(1, walks)

        self._net = net = Net()
        net.n_lanes, net.n_junctions, net.n_walks = lanes, nj, walks
        for name, table in t.items():
            setattr(net, name, wp.array(table, dtype=f32 if table.dtype == np.float32 else i32))
        self._params = self._make_params()
        self._shape_v, self._shape_j = (n, nv), (n, nj)
        self._slots = self._shape_v
        self._highest = wp.zeros(1, dtype=i32)

        self._vehicles = v = Vehicles()
        for name, var in Vehicles.vars.items():
            is_int = var.type.dtype == i32
            setattr(v, name, self._state((nv,), i32 if is_int else f32, -1 if is_int else 0))
        self._next = [wp.zeros((n, nv), dtype=dtype) for dtype in (f32, f32, i32)]

        self._signals = sig = Signals()
        for name, var in Signals.vars.items():
            shape = (nj,) if var.type.ndim == 2 else (nj, phases if name == "allowed" else groups)
            setattr(sig, name, self._state(shape, var.type.dtype))

        self._scratch = s = Scratch()
        cells = int(t["el_cell0"][-1])
        s.cell, s.claim = wp.zeros((n, cells), dtype=i32), wp.zeros((n, cells), dtype=i32)
        for name in ("occupied", "tail", "overhang", "inbound", "courteous"):
            setattr(s, name, wp.zeros((n, c.n_elements), dtype=i32))
        s.arrival = wp.zeros((n, c.n_elements), dtype=f32)
        s.walking = self._state((nw,), i32)
        s.want = wp.zeros((n, nv), dtype=i32)

        self._walkers = w = Walkers()
        w.x = self._state((nw, cfg.max_pedestrians), value=-2)
        w.wait, w.speed = self._state((nw, cfg.max_pedestrians)), self._state((nw, cfg.max_pedestrians))
        w.count = self._state((nw,), i32)

        self._city = city = City()
        city.seed, city.start, city.step = wp.zeros(n, dtype=i32), wp.zeros(n, dtype=f32), self._state((), i32)
        city.closed = self._state((len(c.edge_ids),), i32)
        self._source = self._make_source()

        self._total, self._waits = self._state((len(METRICS),)), self._state((WAIT_BINS,), i32)
        self._left = self._state((lanes,), i32)
        self._lost, self._outside, self._waiting = (wp.zeros((n, nj), dtype=f32) for _ in range(3))
        self._silence = wp.full((n, nj), NO_ORDER, dtype=i32)

        def reading() -> Reading:
            r = Reading()
            for name, var in Reading.vars.items():
                shape = (nw,) if name.startswith("walkers") else (lanes, loops)[: var.type.ndim - 1]
                setattr(r, name, self._state(shape, value=FAR if name == "next_arrival" else 0))
            return r

        self._loops = wp.array(cfg.sensor.loops, dtype=f32)
        self._clock = 0
        self._view = reading()
        self._ring = [reading() for _ in range(round(cfg.sensor.latency / cfg.sensor.period) + 1)]
        self._age, self._down = self._state((lanes,)), self._state((lanes,), i32)

    def _capacity(self) -> int:
        """Vehicles per city: the requested number, or enough to fill every lane."""
        cfg = self.config
        if cfg.max_vehicles is not None:
            if cfg.max_vehicles > PACK:
                raise ValueError(f"max_vehicles cannot exceed {PACK}")
            return cfg.max_vehicles
        room = sum(e.lanes * e.length for e in self.network.edges)
        return min(PACK, int(room / (cfg.vehicle.length + cfg.driver.min_gap)) + 1)

    def _make_params(self) -> Params:
        cfg, p = self.config, Params()
        for part in (cfg.driver, cfg.lane_change, cfg.vehicle, cfg.energy, cfg.signal, cfg.sensor):
            for name in part.__dataclass_fields__.keys() & Params.vars.keys():
                setattr(p, name, getattr(part, name))
        p.dt, p.bin_seconds = cfg.dt, self.demand.bin_seconds
        p.walk_speed, p.walk_speed_std = cfg.pedestrian.speed, cfg.pedestrian.speed_std
        for name, seconds in (
            ("yellow_steps", cfg.signal.yellow), ("max_wait_steps", cfg.signal.max_wait),
            ("max_wait_ped_steps", cfg.signal.max_wait_pedestrian),
            ("watchdog_steps", cfg.signal.watchdog), ("recovery_steps", cfg.signal.recovery),
        ):  # fmt: skip
            setattr(p, name, cfg.steps(seconds))
        return p

    def _make_source(self) -> Source:
        i32, f32 = wp.int32, wp.float32
        src = Source()
        for name, table in compile_demand(self.demand, self.compiled).items():
            setattr(src, name, wp.array(table, dtype=f32 if table.dtype == np.float32 else i32))
        src.scale = wp.ones((self.cities, len(self.entries)), dtype=f32)
        src.walk_scale = wp.ones(self.cities, dtype=f32)
        src.variation = self.demand.variation
        src.use_od, self._rerouted = int(bool(self.demand.od)), False
        self._detours: dict[frozenset[int], np.ndarray] = {}  # best paths for each set of closed streets
        if src.use_od:
            self._open_hops = next_hops(self.compiled)
            src.hop = wp.array(np.repeat(self._open_hops[None], self.cities, 0), dtype=i32)
        else:
            src.hop = wp.zeros((1, 1, 1), dtype=i32)
        entries = (src.edge.shape[0],)
        src.next_time = self._state(entries)
        src.draws, src.arrivals, src.inserted = (self._state(entries, i32) for _ in range(3))
        src.due = self._state((*entries, MAX_OUTSIDE))
        return src

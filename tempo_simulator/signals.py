"""Compile service groups and enforce timing independently of any policy."""

import math
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from functools import partial
from itertools import combinations
from pathlib import Path

import sumo

from .forecasts import Forecast
from .sensors import LaneReading

KEEP = -1
REST = -2


@dataclass(frozen=True)
class Rules:
    green: int = 6
    yellow: int = 3
    min_red: int = 0
    min_clearance: int = 2
    max_wait: int = 120
    car_mps: float = 7.0
    walk_mps: float = 1.0
    walk_priority_s: int | None = None
    shared_walks: bool = True

    def __post_init__(self):
        if (
            any(
                type(n) is not int or n < 1
                for n in (
                    self.green,
                    self.yellow,
                    self.min_clearance,
                    self.max_wait,
                )
            )
            or self.green < 6
            or self.yellow not in (3, 5)
            or type(self.min_red) is not int
            or self.min_red < 0
            or self.max_wait > 120
            or type(self.shared_walks) is not bool
            or (
                self.walk_priority_s is not None
                and (
                    type(self.walk_priority_s) is not int
                    or not 1 <= self.walk_priority_s <= self.max_wait
                )
            )
            or not all(
                math.isfinite(x) and x > 0 for x in (self.car_mps, self.walk_mps)
            )
        ):
            raise ValueError("Invalid signal timing")


@dataclass(frozen=True)
class Service:
    state: str
    lanes: tuple[str, ...]
    crossings: tuple[str, ...]
    minimum: int
    clearance: int


@dataclass(frozen=True)
class Movement:
    lane: str
    outgoing: str
    index: int


@dataclass(frozen=True)
class Crossing:
    edge: str
    index: int
    green: int
    clearance: int
    compatible: tuple[int, ...]


@dataclass(frozen=True)
class Plan:
    services: tuple[Service, ...]
    interior: tuple[str, ...]
    rules: Rules
    movements: tuple[Movement, ...] = ()
    crossings: tuple[Crossing, ...] = ()


DEFAULT_RULES = Rules()


def prepare(network, output):
    """Rebuild the junction priorities as well as the opposite green programs."""
    subprocess.run(
        [
            str(Path(sumo.SUMO_HOME) / "bin" / "netconvert"),
            "-s",
            str(network),
            "--tls.rebuild",
            "--tls.layout",
            "opposites",
            "-o",
            str(output),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )

    def signature(tree):
        return sorted(
            tuple(
                c.get(k, "")
                for k in ("tl", "linkIndex", "from", "to", "fromLane", "toLane")
            )
            for c in tree.findall("connection[@tl]")
        )

    if signature(ET.parse(output)) != signature(ET.parse(network)):
        raise ValueError("Rebuilt network changed signal mapping")


def _state(indices, connections, ped, foes, patterns):
    # In SUMO the rightmost bit is movement zero. Never promote g to G.
    size = len(foes)
    colors = ["r"] * size
    for i in indices:
        colors[i] = "G"
    if len({connections[i].get("from") for i in indices if i not in ped}) > 1:
        for pattern in patterns:
            if len(pattern) == size and all(pattern[i] in "Gg" for i in indices):
                for i in indices:
                    colors[i] = pattern[i]
                break
        else:
            return None
    for a, b in combinations(indices, 2):
        if not (foes[a] >> b & 1 or foes[b] >> a & 1):
            continue
        if colors[a] == colors[b] == "G":
            return None
    return "".join(colors)


def _opposed_turn_conflict(first, second, connections, foes):
    """Two competing left turns with no through movement on at least one side."""

    def direction(i):
        return connections[i].get("dir")

    if all(any(direction(i) == "s" for i in side) for side in (first, second)):
        return False
    return any(
        direction(i) in ("l", "L")
        and direction(j) in ("l", "L")
        and (foes[i] >> j & 1 or foes[j] >> i & 1)
        for i in first
        for j in second
    )


def _can_share(service, p, connections, foes, responses, patterns):
    """Require a native simultaneous phase and an explicit yielding relationship."""
    cars = [i for i, color in enumerate(service.state) if color in "Gg"]
    if not any(
        len(s) == len(service.state)
        and s[p] == "G"
        and all(s[i] == service.state[i] for i in cars)
        for s in patterns
    ):
        return False
    for i in cars:
        if not (foes[i] >> p & 1 or foes[p] >> i & 1):
            continue
        if (
            service.state[i] != "g"
            or connections[i].get("dir") not in ("l", "r", "L", "R")
            or not (responses[i] >> p & 1)
            or responses[p] >> i & 1
        ):
            return False
    return True


def compile_plans(
    network, rules=DEFAULT_RULES, pair_opposites=True, *, split_turns=False
):
    """Candidates must come from the network that SUMO will actually load."""
    xml = ET.parse(network)
    candidates = {
        p.get("id"): [s.get("state") for s in p.findall("phase")]
        for p in xml.findall("tlLogic")
    }
    edges = {e.get("id"): e for e in xml.findall("edge")}
    lengths = {l.get("id"): float(l.get("length")) for l in xml.findall("edge/lane")}
    links = {}
    continuation = {}
    for c in xml.findall("connection"):
        if c.get("tl"):
            row = links.setdefault(c.get("tl"), {})
            index = int(c.get("linkIndex"))
            if index in row:
                raise ValueError("Shared signal indices are unsupported")
            row[index] = c
        if c.get("from").startswith(":") and c.get("via"):
            continuation[c.get("from") + "_" + c.get("fromLane")] = c.get("via")
    plans = {}
    for key, connections in links.items():
        node = xml.find(f"junction[@id='{key}']")
        lanes = node.get("intLanes").split()
        requests = node.findall("request")
        size = len(lanes)
        if set(connections) != set(range(size)) or len(requests) != size:
            raise ValueError(f"{key}: incomplete movement mapping")
        foes = [int(r.get("foes"), 2) for r in requests]
        groups = {}
        ped = []
        paths = {}
        interior = set()
        for i in range(size):
            c = connections[i]
            crossing = edges[c.get("to")].get("function") == "crossing"
            if crossing:
                ped.append(i)
            else:
                groups.setdefault(c.get("from"), []).append(i)
            lane = c.get("via") or c.get("to") + "_" + c.get("toLane")
            path = []
            while True:
                if lane in path or lane not in lengths:
                    raise ValueError(f"{key}: invalid internal path")
                path.append(lane)
                if lane == lanes[i]:
                    break
                lane = continuation.get(lane)
            if int(requests[i].get("index")) != i:
                raise ValueError("Unexpected SUMO request order")
            if not crossing:
                interior.update(path)
            paths[i] = sum(lengths[v] for v in path)

        state = partial(
            _state,
            connections=connections,
            ped=ped,
            foes=foes,
            patterns=candidates.get(key, []),
        )

        def bearing(edge):
            pts = edges[edge].findall("lane")[-1].get("shape").split()
            (x, y), (u, v) = [map(float, p.split(",")) for p in pts[-2:]]
            return math.atan2(v - y, u - x)

        services = []
        remaining = list(groups)
        while remaining:
            a = remaining.pop(0)
            ids = groups[a]
            if pair_opposites:
                for b in remaining:
                    if split_turns and _opposed_turn_conflict(
                        ids, groups[b], connections, foes
                    ):
                        continue
                    if math.cos(bearing(a) - bearing(b)) < -0.86 and state(
                        ids + groups[b]
                    ):
                        ids = ids + groups[b]
                        remaining.remove(b)
                        break
            green = state(ids)
            if not green:
                raise ValueError(f"{key}: conflicting approach {a}")
            detectors = tuple(
                sorted(
                    {
                        connections[i].get("from")
                        + "_"
                        + connections[i].get("fromLane")
                        for i in ids
                    }
                )
            )
            clearance = max(
                rules.min_clearance,
                math.ceil(max(paths[i] for i in ids) / rules.car_mps),
            )
            services.append(Service(green, detectors, (), rules.green, clearance))
        crossings = ()
        if ped and rules.shared_walks:
            responses = [int(r.get("response"), 2) for r in requests]
            crossings = tuple(
                Crossing(
                    connections[p].get("to"),
                    p,
                    max(rules.green, math.ceil(paths[p] / rules.walk_mps)),
                    max(rules.min_clearance, math.ceil(paths[p] / rules.walk_mps) + 1),
                    tuple(
                        j
                        for j, s in enumerate(services)
                        if _can_share(
                            s, p, connections, foes, responses, candidates.get(key, ())
                        )
                    ),
                )
                for p in ped
            )
        if ped:
            walk = state(ped)
            if not walk:
                raise ValueError(f"{key}: incompatible crossings")
            duration = math.ceil(max(paths[i] for i in ped) / rules.walk_mps)
            services.append(
                Service(
                    walk,
                    (),
                    tuple(connections[i].get("to") for i in ped),
                    max(duration, rules.green),
                    max(duration + int(rules.shared_walks), rules.min_clearance),
                )
            )
        movements = tuple(
            Movement(c.get("from") + "_" + c.get("fromLane"), c.get("to"), i)
            for i, c in sorted(connections.items())
            if i not in ped
        )
        plans[key] = Plan(
            tuple(services), tuple(sorted(interior)), rules, movements, crossings
        )
    return plans


@dataclass(frozen=True)
class Observation:
    mode: str
    service: int | None
    elapsed: int
    counts: tuple[tuple[int, ...], ...]
    waiting: tuple[int, ...]
    pending: tuple[bool, ...]
    red_remaining: tuple[int, ...]
    legal: tuple[int, ...]
    empty_s: int
    services: tuple[Service, ...]
    readings: tuple[tuple[LaneReading, ...], ...]
    time_s: int = 0
    forecasts: tuple[Forecast, ...] = ()

    @property
    def estimated_by_approach(self) -> dict[str, int]:
        """Sum signed balances before clipping so lane changes cancel out."""
        balances = {}
        if self.readings:
            for service, row in zip(self.services, self.readings, strict=True):
                for lane, reading in zip(service.lanes, row, strict=True):
                    # SUMO lane IDs end in _<lane index>. Opposite approaches
                    # may share a green but must retain separate balances.
                    approach = lane.rsplit("_", 1)[0]
                    balances[approach] = (
                        balances.get(approach, 0) + reading.entries - reading.exits
                    )
        return {key: max(0, value) for key, value in balances.items()}


class Controller:
    """One tick per second. A selected target is locked until clearance ends."""

    def __init__(self, plan):
        self.plan = plan
        self.mode = "rest"
        self.current = self.target = None
        self.elapsed = 0
        self.ready = [0] * len(plan.services)
        self.calls = {}
        self.t = 0
        self.max_wait = 0
        self.switches = 0
        self.forced_walks = 0
        self.walk_since = {}
        self.active_walks = ()
        self.walk_end = 0
        self.walk_clear = 0
        self.walk_ready = {}
        self.shared_openings = 0
        self.exclusive_openings = 0
        self.empty = 0

    @property
    def clearance(self):
        service = self.plan.services[self.current]
        if self.active_walks and service.crossings:
            return max(x.clearance for x in self.active_walks)
        return service.clearance

    def _requested(self, index, at=None):
        at = self.t if at is None else at
        return tuple(
            x
            for x in self.plan.crossings
            if x.edge in self.walk_since
            and (self.plan.services[index].crossings or index in x.compatible)
            and self.ready[-1] <= at
            and self.walk_ready.get(x.edge, 0) <= at
        )

    def _exit_time(self, i):
        s = self.plan.services[i]
        return s.clearance + (0 if s.crossings else self.plan.rules.yellow)

    def _allows_wait(self, action):
        """Check feasibility only. The hypothetical order is never executed."""
        if not self.calls:
            return True
        start = self.t + int(action == KEEP)
        if self.mode == "green":
            start += (
                self.clearance
                if self.plan.services[self.current].crossings
                else self._exit_time(self.current)
            )
        start = max(start, self.walk_clear) + int(action == REST)
        if action >= 0:
            start = max(start, self.ready[action])

        def duration(i):
            return self.plan.services[i].minimum + self._exit_time(i)

        # A latest start becomes a completion deadline by adding service length.
        deadlines = self.calls.copy()
        if action >= 0 and self.walk_since:
            # A concurrent walk is served at the start of the selected phase.
            # Its clearance overlaps the car yellow and clearance.
            served = self._requested(action, start)
            if served:
                calls = self.walk_since.copy()
                for crossing in served:
                    if start - calls.pop(crossing.edge) > self.plan.rules.max_wait:
                        return False
                if (
                    action in deadlines
                    and start - deadlines[action] > self.plan.rules.max_wait
                ):
                    return False
                deadlines.pop(action, None)
                walk = len(self.plan.services) - 1
                deadlines.pop(walk, None)
                if calls:
                    deadlines[walk] = min(calls.values())
                minimum = max(x.green for x in served)
                gap = max(x.clearance for x in served)
                if action != walk:
                    minimum = max(minimum, self.plan.services[action].minimum)
                    gap = max(gap, self._exit_time(action))
                start += minimum + gap
                action = None
        order = sorted(deadlines, key=lambda i: deadlines[i] + duration(i))
        if action is not None and action >= 0:
            order = [action] + [i for i in order if i != action]
        for i in order:
            start = max(start, self.ready[i])
            if i in deadlines and start - deadlines[i] > self.plan.rules.max_wait:
                return False
            start += duration(i)
        return True

    def observe(self, counts, readings=(), forecasts=()):
        if len(counts) != len(self.ready):
            raise ValueError("Bad detector shape")
        for i, row in enumerate(counts):
            if self.plan.crossings and self.plan.services[i].crossings:
                # The agent still sees one pedestrian service. Its timer follows
                # the oldest unserved crossing, even if another just opened.
                for crossing, present in zip(self.plan.crossings, row, strict=True):
                    if not present or (
                        crossing in self.active_walks and self.t < self.walk_end
                    ):
                        self.walk_since.pop(crossing.edge, None)
                    else:
                        self.walk_since.setdefault(crossing.edge, self.t)
                if self.walk_since:
                    self.calls[i] = min(self.walk_since.values())
                else:
                    self.calls.pop(i, None)
                continue
            if self.mode == "green" and self.current == i:
                self.calls.pop(i, None)
            elif any(row):
                self.calls.setdefault(i, self.t)
        wait = tuple(self.t - self.calls.get(i, self.t) for i in range(len(counts)))
        self.max_wait = max(self.max_wait, *wait)
        remaining = tuple(max(0, t - self.t) for t in self.ready)
        legal = (KEEP,)
        if self.mode == "rest":
            legal = (KEEP, *(i for i, delay in enumerate(remaining) if not delay))
        elif (
            self.mode == "green"
            and (
                self.elapsed >= self.plan.services[self.current].minimum
                or (self.active_walks and self.plan.services[self.current].crossings)
            )
            and self.t >= self.walk_end
        ):
            legal = (KEEP, REST, *(i for i in range(len(counts)) if i != self.current))
        if self.plan.rules.shared_walks:
            legal = tuple(
                i
                for i in legal
                if i < 0
                or not self.plan.services[i].crossings
                or (i in self.calls and (not self.plan.crossings or self._requested(i)))
            )
            if (
                self.active_walks
                and self.mode == "green"
                and self.plan.services[self.current].crossings
                and self.t >= self.walk_end
            ):
                legal = tuple(i for i in legal if i != KEEP)
        if self.calls and len(legal) > 1:
            possible = tuple(a for a in legal if self._allows_wait(a))
            # An occupied junction can make a deadline impossible. Never skip
            # clearance, even then. Recover with the oldest admissible call.
            due = [i for i in self.calls if i in legal]
            legal = possible or (
                (min(due, key=self.calls.get),)
                if due
                else (KEEP if KEEP in legal else REST,)
            )
        # Restrict only choices that survive the existing safety and deadline checks.
        threshold = self.plan.rules.walk_priority_s
        if threshold is not None and len(legal) > 1:
            walks = [
                i
                for i in legal
                if i >= 0 and wait[i] >= threshold and self.plan.services[i].crossings
            ]
            if walks:
                # Serve the same requests alongside an already requested car phase.
                joint = [
                    i
                    for i in legal
                    if i >= 0
                    and not self.plan.services[i].crossings
                    and i in self.calls
                    and self.walk_since
                    and len(self._requested(i)) == len(self.walk_since)
                ]
                legal = (max(joint or walks, key=wait.__getitem__),)
                self.forced_walks += 1
        self.observation = Observation(
            self.mode,
            self.current,
            self.elapsed,
            counts,
            wait,
            tuple(i in self.calls for i in range(len(counts))),
            remaining,
            legal,
            self.empty,
            self.plan.services,
            readings,
            self.t,
            forecasts,
        )
        return self.observation

    def advance(self, obs, action, occupied=False):
        if (
            obs is not getattr(self, "observation", None)
            or type(action) is not int
            or action not in obs.legal
        ):
            raise ValueError("Forbidden action")
        self.observation = None
        r = self.plan.rules

        def enter(mode):
            self.mode = mode
            self.elapsed = 0

        def open_service(index):
            service = self.plan.services[index]
            self.active_walks = ()
            if self.plan.crossings:
                self.active_walks = self._requested(index)
                if service.crossings and not self.active_walks:
                    # The request disappeared while the previous phase cleared.
                    self.target = self.current = None
                    enter("rest")
                    return
                if self.active_walks:
                    self.walk_end = self.t + max(x.green for x in self.active_walks)
                    self.walk_clear = self.walk_end + max(
                        x.clearance for x in self.active_walks
                    )
                    if service.crossings:
                        self.exclusive_openings += 1
                    else:
                        self.shared_openings += 1
                    for x in self.active_walks:
                        self.walk_since.pop(x.edge, None)
                        self.walk_ready[x.edge] = self.walk_end + r.min_red
            self.current = index
            self.target = None
            self.calls.pop(index, None)
            self.empty = 0
            enter("green")
            self.switches += 1

        if self.mode == "rest" and action >= 0:
            open_service(action)
        elif self.mode == "green" and action != KEEP:
            self.target = action if action >= 0 else None
            enter(
                "clearance" if self.plan.services[self.current].crossings else "yellow"
            )
            if self.mode == "clearance":
                self.ready[self.current] = self.t + r.min_red
        if self.mode == "yellow" and self.elapsed >= r.yellow:
            enter("clearance")
            self.ready[self.current] = self.t + r.min_red
        if (
            self.mode == "clearance"
            and self.elapsed >= self.clearance
            and self.t >= self.walk_clear
            and not occupied
        ):
            if self.target is None:
                self.current = None
                enter("rest")
            elif self.ready[self.target] <= self.t:
                open_service(self.target)
        state = "r" * len(self.plan.services[0].state)
        if self.mode == "green":
            state = self.plan.services[self.current].state
            if self.plan.crossings:
                if self.plan.services[self.current].crossings:
                    state = "r" * len(state)
                if self.t < self.walk_end:
                    colors = list(state)
                    for x in self.active_walks:
                        colors[x.index] = "G"
                    state = "".join(colors)
            self.empty = 0 if any(obs.counts[self.current]) else self.empty + 1
        elif self.mode == "yellow":
            state = self.plan.services[self.current].state.translate(
                str.maketrans("Gg", "yy")
            )
        self.t += 1
        self.elapsed += 1
        return state

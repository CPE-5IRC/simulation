"""Advance a city one second at a time with an atomic batch of local actions."""

import json
import shutil
import time
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Mapping
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType

import libsumo as sim

from .congestion import Congestion
from .forecasts import Approach, Forecasts, Predictor
from .guidance import Guidance, Navigator
from .matching import Matcher, roads
from .mobile import MobileConfig, Transmitter
from .neighbors import MODES, Exchange, Received
from .recovery import missed_turns
from .reward import Reward, RewardConfig, TeamReward
from .sensors import STOP_ZONE_M, UPSTREAM_M, Detector, write_loops
from .signals import (
    DEFAULT_RULES,
    KEEP,
    Controller,
    Movement,
    Observation,
    Service,
    compile_plans,
    prepare,
)
from .zone_cost import Zones

CLEARANCE_ALERT_S = 60


def lock_internal_lanes(api):
    """Keep the chosen connector through each junction, leaving approaches free."""
    for lane in api.lane.getIDList():
        if lane.startswith(":") and "passenger" not in api.lane.getDisallowed(lane):
            for direction in (-1, 1):
                api.lane.setChangePermissions(lane, [], direction)


def clearance_alert(alerts, key, time_s, extra, lanes, crossings):
    """A single event per extended clearance, never a request to open a light."""
    if extra == CLEARANCE_ALERT_S:
        alerts.append(
            {
                "signal": key,
                "start_s": time_s + 1 - extra,
                "detected_s": time_s + 1,
                "lanes": sorted(lanes),
                "crossings": sorted(crossings),
            }
        )


@dataclass(frozen=True)
class Junction:
    approaches: tuple[Approach, ...]
    services: tuple[Service, ...]
    upstream_loop_m: int = UPSTREAM_M
    stop_zone_m: int = STOP_ZONE_M
    movements: tuple[Movement, ...] = ()


@dataclass(frozen=True)
class Frame:
    time_s: int
    signals: Mapping[str, Observation]
    required: tuple[str, ...]
    done: bool = False
    neighbors: Mapping[str, tuple[Received, ...]] = field(
        default_factory=lambda: MappingProxyType({})
    )

    def as_message(self):
        return {
            "time_s": self.time_s,
            "heartbeat": self.heartbeat,
            "done": self.done,
            "required": self.required,
            "signals": {
                k: {**asdict(v), "estimated_by_approach": v.estimated_by_approach}
                for k, v in self.signals.items()
            },
        }

    @property
    def heartbeat(self):
        return not self.done and self.time_s % 5 == 0


class Simulator:
    """Supply one batch of legal actions per second. Use as a context manager."""

    def __init__(
        self,
        folder,
        *,
        rules=DEFAULT_RULES,
        pair_opposites=True,
        split_turns=False,
        decision=2,
        drain=1800,
        save=False,
        recover=True,
        mobile: MobileConfig | None = None,
        forecasts: Forecasts | None = None,
        fixed=False,
        realtime=False,
        communication="local",
        reward: RewardConfig | None = None,
        zonal=False,
        congestion=False,
        emissions=False,
        guidance: Guidance | None = None,
    ):
        if reward is not None and not isinstance(reward, RewardConfig):
            raise TypeError("Expected a RewardConfig or None")
        self.reward_config = reward
        if guidance is not None and (fixed or not isinstance(guidance, Guidance)):
            raise ValueError(
                "Guidance requires a controlled network and a Guidance configuration"
            )
        self.zonal = zonal
        self.congestion = congestion
        if congestion and (not zonal or reward is None):
            raise ValueError("Congestion measurement requires zonal reward")
        self._reward = None
        if communication not in MODES or (fixed and communication != "local"):
            raise ValueError("Invalid communication mode for this controller")
        if fixed and forecasts:
            raise ValueError("Native fixed control has no policy observations")
        self.folder = Path(folder)
        self.options = {
            "rules": rules,
            "pair_opposites": pair_opposites,
            "split_turns": split_turns,
            "decision": decision,
            "drain": drain,
            "save": save,
            "recover": recover,
            "mobile": mobile,
            "forecasts": forecasts,
            "controlled": not fixed,
            "emissions": emissions,
            "guidance": guidance,
        }
        self.realtime = realtime
        self.communication = communication
        self._session = None
        self._frame = None
        self._exchange = None
        self._metrics = None
        self.topology = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        self._reward = None
        self._exchange = None
        if self._session is not None:
            self._session.close()
            self._session = None
        self._frame = None

    def reset(self, seed=None):
        if seed is not None and (type(seed) is not int or not 0 <= seed < 2**31):
            raise ValueError("Invalid SUMO seed")
        self.close()
        self.topology = None
        self._metrics = None
        if sim.isLoaded():
            raise RuntimeError("Only one active libsumo session per process")
        if self.reward_config is not None:
            self._reward = TeamReward(self.reward_config)
        self._session = _episode(
            self.folder, seed=seed, reward=self._reward, **self.options
        )
        try:
            self.topology = next(self._session)
            if self.zonal:
                self._reward.zones = Zones(
                    self.topology,
                    self.folder,
                    ET.parse(self.folder / "traffic.rou.xml"),
                )
                if self.congestion:
                    self._reward.congestion = Congestion(self.topology, self.folder)
            if self.communication != "local":
                self._exchange = Exchange(self.topology, self.communication)
            self._frame = self._deliver(next(self._session))
            self._start = time.monotonic()
            return self._frame
        except BaseException:
            self.close()
            raise

    def _deliver(self, frame):
        if self._exchange is None:
            return frame
        return replace(
            frame, neighbors=self._exchange.tick(frame.time_s, frame.signals)
        )

    def topology_message(self):
        if self.topology is None:
            raise RuntimeError("Call reset first")
        return {
            "decision_s": self.options["decision"],
            "rules": asdict(self.options["rules"]),
            "junctions": {k: asdict(j) for k, j in self.topology.items()},
        }

    def observe(self):
        if self._frame is None:
            raise RuntimeError("Call reset first")
        return self._frame

    def step(self, frame, actions):
        if frame is not self.observe() or frame.done:
            raise ValueError("Stale or terminal frame")
        batch = dict(actions)
        if set(batch) != set(frame.required):
            raise ValueError("Expected exactly the requested intersection IDs")
        for key, action in batch.items():
            if type(action) is not int or action not in frame.signals[key].legal:
                raise ValueError(f"Forbidden action for {key}")
        if self.realtime:
            time.sleep(max(0, self._start + frame.time_s + 1 - time.monotonic()))
        try:
            self._frame = self._deliver(self._session.send(batch))
        except StopIteration as result:
            self._session = None
            self._metrics = result.value
            self._frame = Frame(frame.time_s + 1, MappingProxyType({}), (), True)
        except BaseException:
            self.close()
            raise
        return self._frame

    @property
    def last_reward(self) -> Reward | None:
        """Reward of the last successful step, including the terminal step."""
        return self._reward.last if self._reward is not None else None

    @property
    def zone_rewards(self):
        return self._reward.local

    @property
    def zone_walk_cost(self):
        return self._reward.zones.walk_cost

    def walk_adjustment(self, limits):
        return self._reward.zones.walk_adjustment(limits)

    @property
    def unassigned_walk_cost(self):
        return self._reward.zones.outside_walk_cost

    @property
    def unassigned_reward(self):
        return self._reward.zones.outside

    @property
    def congestion_scores(self):
        return self._reward.scores

    @property
    def zone_waiting_walkers(self):
        """Training accounting only, never included in the observations."""
        return self._reward.zones.waiting_walkers

    def metrics(self):
        if self._metrics is None:
            raise RuntimeError("Episode not finished")
        return deepcopy(self._metrics)

    def audit_crossings(self):
        """Track overlap of stopped time with extended clearance, for local trips only."""
        if self._reward is None or self._frame is None or self._frame.time_s != 0:
            raise RuntimeError("Enable the audit immediately after reset")
        self._reward.walk_owner = Zones(
            self.topology, self.folder, ET.parse(self.folder / "traffic.rou.xml")
        ).walk
        self._reward.walk_locked = Counter()

    def pedestrian_waits(self):
        if self._metrics is None or self._reward is None:
            raise RuntimeError("Requires a completed episode with reward")
        return sorted(self._reward.walkers.wait.values())


def export(folder, path, history, network, end, loops, seed):
    root = ET.parse(loops).getroot() if loops else ET.Element("additional")
    for k, states in history.items():
        program = ET.SubElement(
            root, "tlLogic", id=k, type="static", programID="tempo", offset="0"
        )
        for state, duration in states:
            ET.SubElement(program, "phase", duration=str(duration), state=state)
    ET.indent(root)
    ET.ElementTree(root).write(path.with_suffix(".add.xml"))
    conf = ET.parse(folder / "city.sumocfg")
    if seed is not None:
        ET.SubElement(
            ET.SubElement(conf.getroot(), "random_number"), "seed", value=str(seed)
        )
    if network.parent != folder:
        shutil.copyfile(network, folder / "tempo.net.xml")
        conf.find("input/net-file").set("value", "tempo.net.xml")
    ET.SubElement(ET.SubElement(conf.getroot(), "time"), "end", value=str(end))
    files = conf.find("input/additional-files")
    if files is None:
        files = ET.SubElement(conf.find("input"), "additional-files", value="")
    files.set(
        "value",
        ",".join(filter(None, [files.get("value"), path.with_suffix(".add.xml").name])),
    )
    ET.indent(conf)
    conf.write(path.with_suffix(".sumocfg"))


def _episode(
    folder,
    controlled,
    seed,
    forecasts,
    *,
    reward=None,
    emissions=False,
    guidance=None,
    rules=DEFAULT_RULES,
    pair_opposites=True,
    split_turns=False,
    decision=2,
    drain=1800,
    save=False,
    recover=True,
    mobile: MobileConfig | None = None,
):
    """Policy receives immutable local observations only. One instance per process."""
    if type(decision) is not int or decision < 1 or type(drain) is not int or drain < 0:
        raise ValueError("Invalid clock")
    folder = Path(folder)
    with TemporaryDirectory() as tmp:
        network = folder / "city.net.xml"
        if pair_opposites and controlled:
            network = Path(tmp) / "paired.net.xml"
            prepare(folder / "city.net.xml", network)
        trace = Path(tmp) / "mobile.jsonl"
        matched = Path(tmp) / "matches.jsonl"
        with (
            (
                trace.open("w", encoding="utf-8") if save and mobile else nullcontext()
            ) as stream,
            (
                matched.open("w", encoding="utf-8")
                if save and mobile
                else nullcontext()
            ) as matches,
        ):
            result = yield from _run(
                folder,
                network,
                controlled,
                seed,
                forecasts,
                rules,
                pair_opposites,
                decision,
                drain,
                save,
                recover,
                Path(tmp) / "warnings.log",
                mobile,
                stream,
                matches,
                reward,
                split_turns,
                emissions,
                guidance,
            )
        if save and mobile:
            shutil.copyfile(trace, folder / "mobile.jsonl")
            shutil.copyfile(matched, folder / "matches.jsonl")
        return result


def emission_totals(path):
    trips = ET.parse(path).findall("tripinfo")
    grams = sum(float(t.find("emissions").attrib["CO2_abs"]) for t in trips) / 1000
    km = sum(float(t.attrib["routeLength"]) for t in trips) / 1000
    return {
        "co2_g": grams,
        "km": km,
        "vehicles": len(trips),
        "unfinished": sum(float(t.attrib["arrival"]) < 0 for t in trips),
        "g_per_vehicle": grams / len(trips) if trips else None,
        "g_per_km": grams / km if km else None,
    }


def _run(
    folder,
    network,
    controlled,
    seed,
    forecasts,
    rules,
    pair_opposites,
    decision,
    drain,
    save,
    recover,
    log,
    mobile,
    stream,
    matches,
    reward,
    split_turns=False,
    emissions=False,
    guidance=None,
):
    gps = Navigator(network, guidance) if guidance and guidance.percent else None
    options = {"split_turns": True} if split_turns else {}
    plans = (
        compile_plans(network, rules, pair_opposites, **options) if controlled else {}
    )
    controllers = {k: Controller(p) for k, p in plans.items()}
    history = {k: [] for k in plans}
    routes = ET.parse(folder / "traffic.rou.xml")
    if reward is not None:
        reward.start(routes)
    departures = Counter(int(v.get("depart")) for v in routes.findall("vehicle"))
    duration = json.loads((folder / "config.json").read_text())["traffic"]["duration_s"]
    counts = Counter()
    predictor = Predictor(forecasts, mobile) if forecasts else None
    transmitter = Transmitter(mobile) if mobile else None
    matcher = Matcher(roads(network)) if mobile and mobile.percent else None
    accepted = 0
    loops = None
    additional = []
    counts["sensors"] = None
    if plans:
        loops = log.parent / "loops.add.xml"
        counts["sensors"] = write_loops(network, plans, loops)
        files = ET.parse(folder / "city.sumocfg").find("input/additional-files")
        paths = (
            [folder / f for f in files.get("value").split(",") if f]
            if files is not None
            else []
        )
        additional = [
            "--additional-files",
            ",".join(str(p.resolve()) for p in [*paths, loops]),
        ]
    if emissions:
        trips = log.parent / "trips.xml"
        additional.extend(
            [
                "--tripinfo-output",
                str(trips),
                "--tripinfo-output.write-unfinished",
                "--device.emissions.probability",
                "1",
            ]
        )
    sim.start(
        [
            "sumo",
            "-c",
            str(folder / "city.sumocfg"),
            "-n",
            str(network.resolve()),
            *additional,
            *(["--seed", str(seed)] if seed is not None else []),
            "--no-step-log",
            "--error-log",
            str(log),
            "--collision.action",
            "warn",
        ]
    )
    try:
        lock_internal_lanes(sim)
        counts["internal_lanes_locked"] = True
        counts["clearance_alerts"] = []
        if controlled and set(plans) != set(sim.trafficlight.getIDList()):
            raise ValueError("Unexpected signal program")
        detectors = {k: Detector(p) for k, p in plans.items()}

        approaches = {
            lane: sim.lane.getLength(lane)
            for lane in sim.lane.getIDList()
            if not lane.startswith(":")
            and sim.lane.getLinkNumber(lane)
            and "passenger" not in sim.lane.getDisallowed(lane)
        }
        topology = {}
        for key, plan in plans.items():
            grouped = {}
            for service in plan.services:
                for lane in service.lanes:
                    grouped.setdefault(sim.lane.getEdgeID(lane), []).append(lane)
            incoming = tuple(
                Approach(
                    edge,
                    tuple(lanes),
                    approaches[lanes[0]],
                    sim.edge.getFromJunction(edge),
                )
                for edge, lanes in grouped.items()
            )
            topology[key] = Junction(incoming, plan.services, movements=plan.movements)
        yield MappingProxyType(topology)
        changed = set()
        detours = []
        blocked = Counter()
        longest = {}
        counts["longest_call"] = {}
        peak_wait = 0
        counts["unfinished_after_1800s"] = None
        counts["ped_stopped_seconds"] = 0
        ped_stops = Counter()
        counts["max_ped_stop_s"] = 0
        counts["recovery_enabled"] = recover
        for t in range(duration + drain):
            if transmitter is not None:
                packets = transmitter.tick(t)
                for packet in packets:
                    match = matcher.match(packet, t)
                    accepted += match is not None
                    if predictor:
                        predictor.phones.receive(packet, match, t)
                    if stream is not None:
                        record = {
                            "trip_id": packet.trip_id,
                            "sequence": packet.sequence,
                            "measured_s": packet.measured_s,
                            "match": asdict(match) if match else None,
                        }
                        matches.write(json.dumps(record) + "\n")
                        stream.write(json.dumps(asdict(packet)) + "\n")
            if recover and t >= 120 and t % 10 == 0:
                for event in missed_turns(approaches, changed, True):
                    if "replacement" in event:
                        detours.append(dict(time=t, **event))
            persons = sim.person.getIDList()
            for person in persons:
                if sim.person.getSpeed(person) < 0.1:
                    ped_stops[person] += 1
                    counts["ped_stopped_seconds"] += 1
                    counts["max_ped_stop_s"] = max(
                        counts["max_ped_stop_s"], ped_stops[person]
                    )
                else:
                    ped_stops.pop(person, None)
            observations = {}
            required = []
            defaults = {}
            if predictor:
                predictor.begin_tick(t)
            if controlled:
                walks = set()
                occupied = set()
                for person in persons:
                    walks.add(sim.person.getNextEdge(person))
                    occupied.add(sim.person.getRoadID(person))
                for k, c in controllers.items():
                    sample = detectors[k].sample(t)
                    readings = tuple(
                        tuple(sample[x] for x in s.lanes) for s in c.plan.services
                    )
                    rows = tuple(
                        tuple(int(x in walks) for x in s.crossings)
                        if s.crossings
                        else tuple(
                            int(r.upstream_present or r.stop_present)
                            for r in lane_readings
                        )
                        for s, lane_readings in zip(
                            c.plan.services, readings, strict=True
                        )
                    )
                    estimates = (
                        tuple(
                            predictor.update(a, sample, t)
                            for a in topology[k].approaches
                        )
                        if predictor
                        else ()
                    )
                    obs = c.observe(rows, readings, estimates)
                    if gps:
                        gps.observe(topology[k], sample, obs)
                    observations[k] = obs
                    if c.max_wait > peak_wait:
                        peak_wait = c.max_wait
                        counts["longest_call"] = {
                            "signal": k,
                            "service": obs.waiting.index(peak_wait),
                            "time": t,
                            "mode": c.mode,
                            "seconds": peak_wait,
                        }
                    if len(obs.legal) == 1:
                        defaults[k] = obs.legal[0]
                    elif (
                        t % decision == 0
                        or (obs.mode == "rest" and any(obs.pending))
                        or KEEP not in obs.legal
                    ):
                        required.append(k)
                    else:
                        defaults[k] = KEEP
                        observations[k] = replace(obs, legal=(KEEP,))
            if gps and t:
                detours.extend(gps.depart(sim, t))
            commands = yield Frame(t, MappingProxyType(observations), tuple(required))
            audit = hasattr(reward, "walk_owner")
            if audit:
                extended = set()
            if required:
                counts["decisions"] += len(required)
            for k, c in controllers.items():
                obs = c.observation
                action = commands[k] if k in commands else defaults[k]
                busy = False
                if c.mode == "clearance":
                    busy = (
                        any(
                            sim.lane.getLastStepVehicleNumber(l)
                            for l in c.plan.interior
                        )
                        or any(
                            x in occupied for x in c.plan.services[c.current].crossings
                        )
                        or any(x.edge in occupied for x in c.active_walks)
                    )
                if busy and c.elapsed >= c.clearance and t >= c.walk_clear:
                    blocked[k] += 1
                    if audit:
                        extended.add(k)
                    extra = min(c.elapsed - c.clearance, t - c.walk_clear) + 1
                    if extra == CLEARANCE_ALERT_S or extra > longest.get("seconds", 0):
                        detail = {
                            "seconds": extra,
                            "signal": k,
                            "end": t + 1,
                            "lanes": sorted(
                                l
                                for l in c.plan.interior
                                if sim.lane.getLastStepVehicleNumber(l)
                            ),
                            "crossings": sorted(
                                occupied.intersection(
                                    set(c.plan.services[c.current].crossings)
                                    | {x.edge for x in c.active_walks}
                                )
                            ),
                        }

                        clearance_alert(
                            counts["clearance_alerts"],
                            k,
                            t,
                            extra,
                            detail["lanes"],
                            detail["crossings"],
                        )
                        if extra > longest.get("seconds", 0):
                            longest = detail
                state = c.advance(obs, action, busy)
                states = history[k]
                if not states or states[-1][0] != state:
                    sim.trafficlight.setRedYellowGreenState(k, state)
                    states.append([state, 1])
                else:
                    states[-1][1] += 1
                counts[c.mode] += 1
            sim.simulationStep()
            if reward is not None:
                reward.advance(
                    t,
                    sim.simulation.getArrivedIDList(),
                    (
                        moving := {
                            v
                            for v in sim.vehicle.getIDList()
                            if reward.config.vehicle_moving(sim.vehicle.getSpeed(v))
                        }
                    ),
                    sim.simulation.getArrivedPersonIDList(),
                    (
                        walking := {
                            p
                            for p in sim.person.getIDList()
                            if sim.person.getSpeed(p) >= 0.1
                        }
                    ),
                )
                if audit:
                    for person in reward.walkers.open.difference(walking):
                        if reward.walk_owner[person] in extended:
                            reward.walk_locked[person] += 1
                if getattr(reward, "zones", None) is not None:
                    reward.local = reward.zones.split(sim, reward, moving, walking)
                    if hasattr(reward, "congestion"):
                        reward.scores = reward.congestion.sample(sim, moving)
            counts["requested"] += departures[t]
            counts["departed"] += sim.simulation.getDepartedNumber()
            counts["arrived"] += sim.simulation.getArrivedNumber()
            counts["pedestrians_arrived"] += sim.simulation.getArrivedPersonNumber()
            counts["collisions"] += sim.simulation.getCollidingVehiclesNumber()
            counts["teleports"] += sim.simulation.getStartingTeleportNumber()
            counts["vehicle_seconds"] += counts["requested"] - counts["arrived"]
            if t + 1 == duration:
                counts["unfinished_at_demand_end"] = (
                    counts["requested"] - counts["arrived"]
                )
            if t + 1 == duration + 1800:
                counts["unfinished_after_1800s"] = (
                    counts["requested"] - counts["arrived"]
                )
            if t + 1 >= duration and sim.simulation.getMinExpectedNumber() == 0:
                if t + 1 <= duration + 1800:
                    counts["unfinished_after_1800s"] = 0
                break
        # Include the last simulated second even when no further action is due.
        if controlled:
            counts["loop_totals"] = {
                lane: {"entries": reading.entries, "exits": reading.exits}
                for detector in detectors.values()
                for lane, reading in detector.sample(t + 1).items()
            }
        counts["longest_extension"] = longest
        counts["detours"] = detours
        if guidance is not None:
            counts["guidance"] = dict(
                **asdict(guidance),
                guided=gps.guided if gps else 0,
                rerouted=gps.rerouted if gps else 0,
                predicted_s=gps.predicted_s if gps else 0,
            )
        counts["missed_turns_at_end"] = list(missed_turns(approaches, changed, False))
        counts["clearance_extension_s"] = dict(blocked)
        if transmitter is not None:
            counts["mobile"] = {
                **transmitter.report(),
                "matched": accepted,
                "abstained": transmitter.messages - accepted,
            }
        if forecasts:
            counts["forecasts"] = {
                "arrivals": forecasts.arrivals,
                "queues": forecasts.queues,
                "gps": predictor.use_gps,
            }
        if seed is not None:
            counts["sumo_seed"] = seed
        counts["duration_s"] = t + 1
        counts["pedestrians"] = len(routes.findall("person"))
        counts["unfinished"] = counts["requested"] - counts["arrived"]
        counts["unfinished_walks"] = (
            counts["pedestrians"] - counts["pedestrians_arrived"]
        )
        counts["on_road_at_end"] = sim.vehicle.getIDCount()
        counts["uninserted_at_end"] = counts["requested"] - counts["departed"]
        if reward is not None:
            counts["reward"] = reward.report()
            if hasattr(reward, "walk_owner"):
                counts["walk_audit"] = {
                    p: [wait, reward.walk_locked[p], reward.walk_owner[p]]
                    for p, wait in reward.walkers.wait.items()
                }
        # Evaluation only. Never expose the vehicle routes or true queue to policy().
        stalled = Counter()
        for vehicle in sim.vehicle.getIDList():
            if sim.vehicle.getWaitingTime(vehicle) >= 120:
                stalled[sim.vehicle.getLaneID(vehicle)] += 1
        counts["stopped_120s_at_end"] = dict(stalled)
        if controlled:
            counts["max_call_s"] = max(
                (c.max_wait for c in controllers.values()), default=0
            )
            counts["openings"] = sum(c.switches for c in controllers.values())
            counts["shared_openings"] = sum(
                c.shared_openings for c in controllers.values()
            )
            counts["exclusive_openings"] = sum(
                c.exclusive_openings for c in controllers.values()
            )
            if rules.walk_priority_s is not None:
                counts["forced_walks"] = sum(
                    c.forced_walks for c in controllers.values()
                )
    finally:
        sim.close()
        counts["warnings"] = (
            log.read_text(errors="replace").splitlines() if log.exists() else []
        )
    if emissions:
        counts["emissions"] = emission_totals(trips)
    if save and controlled:
        export(folder, folder / "tempo", history, network, t + 1, loops, seed)
        (folder / "tempo.json").write_text(json.dumps(counts, indent=2))
    return dict(counts)

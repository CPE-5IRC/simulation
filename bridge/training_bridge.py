"""Local JSON-lines transport for the observation and reward contracts."""

import json
import sys
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from tempo_simulator import generate
from tempo_simulator.agent_observation import LocalView
from tempo_simulator.control import actuated
from tempo_simulator.guidance import Guidance
from tempo_simulator.reward import RewardConfig
from tempo_simulator.signals import KEEP, Rules
from tempo_simulator.simulator import Simulator


def send(data):
    print(json.dumps(data, allow_nan=False), flush=True)


def network_snapshot(observations):
    """Current detector and signal summaries, including locked intersections."""
    rows = []
    for obs in observations:
        lanes = obs.lanes
        n = max(1, len(lanes))
        rows.append(
            (
                sum(x.estimated_vehicles for x in lanes) / n / 4,
                sum(x.upstream_present for x in lanes) / n,
                sum(x.stop_present for x in lanes) / n,
                sum(x.entries_10s or 0 for x in lanes) / n / 5,
                sum(x.exits_10s or 0 for x in lanes) / n / 5,
                sum(s.pending for s in obs.services) / len(obs.services),
                max(s.waiting_s for s in obs.services) / 60,
                float(obs.mode == "green"),
            )
        )
    return [len(rows) / 6] + [
        v for col in zip(*rows, strict=True) for v in (sum(col) / len(rows), max(col))
    ]


def training_reward(r, objective):
    if objective == "pedestrian":
        return r.value - 2 * (r.pedestrians + r.pedestrian_extra)
    if objective == "long_wait":
        return r.value - 2 * (r.vehicle_extra + r.pedestrian_extra)
    if objective == "standard":
        return r.value
    raise ValueError("Unknown training objective")


def overdue_calls(obs, threshold):
    return sum(
        bool(s.crossings) and pending and age >= threshold
        for s, pending, age in zip(obs.services, obs.pending, obs.waiting, strict=True)
    )


def play(request, *, split_turns=False):
    demo = request.get("demo", False)
    if demo and request["reference"]:
        raise ValueError("Choose either demonstration or reference")
    with TemporaryDirectory() as tmp:
        folder = Path(tmp) / "scenario"
        generate(request["scenario"], folder)
        neighbors = request.get("neighbors", False)
        zonal = request.get("zonal", False)
        congestion = request.get("congestion", False)
        threshold = request.get("ped_threshold")
        measure = request.get("ped_wait", False)
        if measure and not zonal:
            raise ValueError("Pedestrian accounting requires zone rewards")
        if threshold is not None and (
            not zonal or type(threshold) is not int or threshold < 1
        ):
            raise ValueError("Invalid call threshold")
        if zonal and (
            request["reference"]
            or demo
            or request.get("objective", "standard") != "standard"
            or request["scenario"]["traffic"].get("district_walk_share", 0)
        ):
            raise ValueError("Unsupported zone reward request")
        with Simulator(
            folder,
            rules=Rules(
                walk_priority_s=request.get("walk_priority_s"),
                shared_walks=request.get("shared_walks", True),
            ),
            split_turns=split_turns or request.get("split_turns", False),
            reward=RewardConfig(),
            zonal=zonal,
            emissions=request.get("emissions", False),
            guidance=Guidance(**request["guidance"])
            if request.get("guidance")
            else None,
            congestion=congestion,
            drain=1800,
            communication="both" if neighbors else "local",
        ) as city:
            f = city.reset(seed=request["seed"])
            if request.get("audit_crossings"):
                city.audit_crossings()
            views = {
                k: LocalView(j, upstream=neighbors, downstream=neighbors)
                for k, j in city.topology.items()
            }
            adjacent = {k: set() for k in views}
            regional = request.get("regional", False)
            roads = {}
            if regional:
                owners = {
                    a.edge: k for k, j in city.topology.items() for a in j.approaches
                }
                for k, view in views.items():
                    roads[k] = {
                        "up": [a.upstream for a in city.topology[k].approaches],
                        "down": [owners.get(edge) for edge in view.outgoing],
                    }
            if zonal or regional:
                for k, junction in city.topology.items():
                    for a in junction.approaches:
                        if a.upstream in views and a.upstream != k:
                            adjacent[k].add(a.upstream)
                            adjacent[a.upstream].add(k)
            send(
                {
                    "agents": len(views),
                    "split_turns": city.options["split_turns"],
                    **(
                        {"adjacent": {k: sorted(v) for k, v in adjacent.items()}}
                        if zonal or regional
                        else {}
                    ),
                    **({"roads": roads} if regional else {}),
                    "reward": asdict(city.reward_config),
                    "decision_s": city.options["decision"],
                }
            )
            rewards = []
            local = []
            outside = []
            scores = []
            overdue = []
            waits = []
            walk_costs = []
            unassigned_walk_cost = 0.0
            weighted = request.get("walk_cost", False)
            limits = request.get("density_limits")
            prevention = None
            if isinstance(limits, dict) and "opportunity" in limits:
                from tempo_simulator.prevention import Prevention

                prevention = Prevention(
                    limits, city.options["decision"], city.reward_config
                )
                limits = {k: limits[k] for k in ("limits", "base", "cap")}
                if prevention.settings["opportunity"]:
                    limits["base_only"] = True
            elif request.get("audit_crossings"):
                from tempo_simulator.prevention import Prevention

                prevention = Prevention(
                    {"opportunity": True, "downstream": 2},
                    city.options["decision"],
                    city.reward_config,
                )
            if weighted and not zonal:
                raise ValueError("Pedestrian cost requires zone rewards")
            audit = request.get("audit_calls", False)
            trace = None
            if request.get("trace_pedestrians"):
                from bridge.pedestrian_trace import PedestrianTrace

                trace = PedestrianTrace()
            calls = {
                "opportunities": 0,
                "chosen": 0,
                "kept_green": 0,
                "over30": 0,
                "chosen_over30": 0,
            }
            while not f.done:
                if request["reference"]:
                    batch = {k: actuated(f.signals[k]) for k in f.required}
                else:
                    rows = {}
                    locked = {}
                    network = []
                    for k, view in views.items():
                        obs = view.update(f.signals[k], f.neighbors.get(k, ()))
                        if request.get("central") and f.required:
                            network.append(obs)
                        if k in f.required:
                            rows[k] = asdict(obs)
                        elif regional and f.required:
                            locked[k] = asdict(obs)
                    batch = {}
                    if rows:
                        packet = {"t": f.time_s, "rows": rows, "rewards": rewards}
                        if regional:
                            packet["locked"] = locked
                        if zonal:
                            packet["local"] = local
                            packet["outside"] = outside
                            outside = []
                            local = []
                            if weighted:
                                packet["walk_cost"] = walk_costs
                                walk_costs = []
                        if congestion:
                            packet["congestion"] = scores
                            scores = []
                        if threshold:
                            packet["overdue"] = overdue
                            overdue = []
                        if measure:
                            packet["ped_wait"] = waits
                            waits = []
                        if network:
                            packet["network"] = network_snapshot(network)
                        if demo:
                            choice = {
                                k: views[k].actions.index(actuated(f.signals[k]))
                                for k in rows
                            }
                            packet["teacher"] = choice
                        send(packet)
                        rewards = []
                        if not demo:
                            choice = json.loads(input())
                        if choice.keys() != rows.keys():
                            raise ValueError("Missing or unexpected agent")
                        for k, index in choice.items():
                            if type(index) is not int or not 0 <= index < len(
                                views[k].actions
                            ):
                                raise ValueError("Invalid action index")
                            batch[k] = views[k].actions[index]
                if audit:
                    for key, action in batch.items():
                        obs = f.signals[key]
                        walk = [
                            i
                            for i in obs.legal
                            if i >= 0
                            and obs.services[i].crossings
                            and obs.pending[i]
                            and any(obs.counts[i])
                        ]
                        if walk:
                            calls["opportunities"] += 1
                            calls["chosen"] += int(action in walk)
                            calls["kept_green"] += int(
                                action == KEEP and obs.mode == "green"
                            )
                            old = [i for i in walk if obs.waiting[i] >= 30]
                            calls["over30"] += int(bool(old))
                            calls["chosen_over30"] += int(action in old)
                if threshold:
                    overdue.append(
                        {
                            k: overdue_calls(obs, threshold)
                            for k, obs in f.signals.items()
                        }
                    )
                if trace is not None:
                    trace.observe(f, batch)
                if prevention:
                    charges = prevention.before(f, batch, city._reward.walkers)
                f = city.step(f, batch)
                if zonal:
                    local.append(city.zone_rewards)
                    if weighted:
                        walk_costs.append(
                            city.walk_adjustment(limits)
                            if limits
                            else city.zone_walk_cost
                        )
                        if prevention:
                            for node, charge in charges.items():
                                walk_costs[-1][node] -= charge
                        unassigned_walk_cost += city.unassigned_walk_cost
                    outside.append(city.unassigned_reward)
                if congestion:
                    scores.append(city.congestion_scores)
                if measure:
                    waits.append(city.zone_waiting_walkers)
                if not request["reference"]:
                    rewards.append(
                        training_reward(
                            city.last_reward, request.get("objective", "standard")
                        )
                    )
            stats = city.metrics()
            keys = (
                "reward",
                "collisions",
                "teleports",
                "arrived",
                "pedestrians_arrived",
                "unfinished_at_demand_end",
                "max_call_s",
                "duration_s",
                "openings",
            )
            metrics = {k: stats[k] for k in keys}
            metrics["clearance_alerts"] = stats["clearance_alerts"]
            metrics["longest_extension"] = stats["longest_extension"]
            metrics["internal_lanes_locked"] = stats["internal_lanes_locked"]
            if "guidance" in stats:
                metrics["guidance"] = stats["guidance"]
                metrics["route_changes"] = [
                    d for d in stats["detours"] if d.get("reason") == "guidance"
                ]
            metrics.update(
                shared_openings=stats["shared_openings"],
                exclusive_openings=stats["exclusive_openings"],
            )
            if "forced_walks" in stats:
                metrics.update(
                    forced_walks=stats["forced_walks"],
                    walk_priority_s=request["walk_priority_s"],
                )
            if prevention:
                metrics["prevention"] = dict(prevention.stats)
            if request.get("audit_crossings"):
                metrics["walk_audit"] = stats["walk_audit"]
                metrics["clearance_extension_s"] = sum(
                    stats["clearance_extension_s"].values()
                )
            if request.get("emissions", False):
                metrics["emissions"] = stats["emissions"]
                metrics["walk_waits"] = city.pedestrian_waits()
            if weighted:
                metrics["unassigned_walk_cost"] = unassigned_walk_cost
            send(
                {
                    "t": f.time_s,
                    "rewards": rewards,
                    **({"local": local, "outside": outside} if zonal else {}),
                    **({"congestion": scores} if congestion else {}),
                    **({"overdue": overdue} if threshold else {}),
                    **({"ped_wait": waits} if measure else {}),
                    **({"walk_cost": walk_costs} if weighted else {}),
                    **({"call_audit": calls} if audit else {}),
                    **(
                        {"pedestrian_trace": trace.result()}
                        if trace is not None
                        else {}
                    ),
                    "metrics": metrics,
                }
            )
            return stats


if __name__ == "__main__":
    for line in sys.stdin:
        play(json.loads(line))

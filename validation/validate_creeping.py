"""Audit low speeds on identical trajectories. No changes to the signal policy."""

import json
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import libsumo as sim

from tempo_simulator import generate
from tempo_simulator.control import actuated
from tempo_simulator.reward import RewardConfig
from tempo_simulator.simulator import Simulator
from validation.validate_cities import scenario
from validation.validate_reward import cycle, pedestrian_priority

THRESHOLDS = (1, 3, 5)


def measure(folder, seed, policy):
    extra = {k: Counter() for k in THRESHOLDS}
    with Simulator(folder, reward=RewardConfig(vehicle_wait_kmh=5), drain=3600) as city:
        f = city.reset(seed)
        prev = {}
        candidates = {}
        while not f.done:
            active = {
                lane
                for obs in f.signals.values()
                if obs.mode == "green"
                for lane in obs.services[obs.service].lanes
            }
            speeds = {v: sim.vehicle.getSpeed(v) for v in sim.vehicle.getIDList()}
            for v, s in speeds.items():
                if s < 0.1 or s > 5 / 3.6:
                    continue
                green = sim.vehicle.getLaneID(v) in active
                for k in THRESHOLDS:
                    if s <= k / 3.6:
                        extra[k]["added"] += 1
                        if green:
                            extra[k]["green"] += 1
            for v, s in candidates.items():
                if speeds.get(v, 0) > 5 / 3.6:
                    for k in THRESHOLDS:
                        if s <= k / 3.6:
                            extra[k]["rapid_restart"] += 1
            candidates = {
                v: s
                for v, s in speeds.items()
                if 0.1 <= s <= 5 / 3.6
                and prev.get(v, 1) < 0.1
                and sim.vehicle.getLaneID(v) in active
            }
            prev = speeds
            f = city.step(f, {k: policy(f.signals[k]) for k in f.required})
        stats = city.metrics()
    if stats["reward"]["truncated"] or stats["collisions"] or stats["teleports"]:
        raise RuntimeError("Incomplete trajectory")
    cars = stats["reward"]["vehicles"]
    return {
        "vehicles": cars["requested"],
        "strict": cars["wait_s"] - extra[5]["added"],
        "extra": extra,
    }


def audit(job):
    seed, rate = job
    cfg = scenario(seed)
    cfg["city"].update(signalized_ratio=1, pedestrian_crossings=True)
    cfg["traffic"].update(
        duration_s=420,
        vehicles_per_hour=rate,
        pedestrians_per_hour=240,
        profile="morning",
    )
    with TemporaryDirectory() as tmp:
        folder = Path(tmp) / "case"
        generate(cfg, folder)
        return {
            "config": cfg,
            "runs": {
                p.__name__: measure(folder, seed, p)
                for p in (actuated, cycle, pedestrian_priority)
            },
        }


if __name__ == "__main__":
    with ProcessPoolExecutor(6) as pool:
        rows = list(
            pool.map(
                audit, [(i, v) for i in range(6301, 6307) for v in (600, 2100, 4500)]
            )
        )
    out = Path("scenarios/creeping.json")
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(rows, indent=2))
    runs = [run for r in rows for run in r["runs"].values()]
    print(
        "Vehicles",
        sum(r["vehicles"] for r in runs),
        "strict",
        sum(r["strict"] for r in runs),
    )
    for k in THRESHOLDS:
        print(k, sum((r["extra"][k] for r in runs), Counter()))

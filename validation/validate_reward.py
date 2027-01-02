"""Audit team rewards on paired runs without training or changing the policies."""

import json
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory

from tempo_simulator import generate
from tempo_simulator.control import actuated
from tempo_simulator.reward import RewardConfig
from tempo_simulator.simulator import Simulator
from validation.validate_arrivals import cycle
from validation.validate_cities import scenario


def pedestrian_priority(obs):
    """Same gap policy, pedestrian calls win when choosing the next service."""
    bonus = max(obs.waiting) + 1
    ordering = tuple(
        wait + bonus if service.crossings else wait
        for wait, service in zip(obs.waiting, obs.services, strict=True)
    )
    return actuated(replace(obs, waiting=ordering))


def measure(folder, seed, policy):
    with Simulator(folder, reward=RewardConfig(), drain=3600) as city:
        f = city.reset(seed)
        total = 0.0
        while not f.done:
            f = city.step(f, {k: policy(f.signals[k]) for k in f.required})
            total += city.last_reward.value
        stats = city.metrics()
    reward = stats["reward"]
    cars, peds = reward["vehicles"], reward["pedestrians"]
    assert cars["system_s"] == stats["vehicle_seconds"]
    assert cars["unfinished"] == stats["unfinished"]
    assert peds["unfinished"] == stats["unfinished_walks"]
    assert isclose(total, reward["return"], abs_tol=1e-8)
    base = cars["system_s"] + peds["system_s"]
    extra = cars["extra_cost"] + peds["extra_cost"]
    return {
        "reward": reward,
        "costs": {str(w): base + w * extra for w in (0, 0.5, 1, 2)},
        **{
            k: stats[k]
            for k in (
                "duration_s",
                "arrived",
                "pedestrians_arrived",
                "unfinished_at_demand_end",
                "collisions",
                "teleports",
                "uninserted_at_end",
                "max_call_s",
                "clearance_extension_s",
                "warnings",
            )
        },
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
        runs = {
            p.__name__: measure(folder, seed, p)
            for p in (actuated, cycle, pedestrian_priority)
        }
    valid = all(
        not (r["collisions"] or r["teleports"] or r["reward"]["truncated"])
        for r in runs.values()
    )
    return {
        "config": cfg,
        "runs": runs,
        "complete_without_collision_or_teleport": valid,
    }


if __name__ == "__main__":
    jobs = [(seed, rate) for seed in range(6301, 6307) for rate in (600, 2100, 4500)]
    with ProcessPoolExecutor(6) as pool:
        results = list(pool.map(audit, jobs))
    path = Path("scenarios/reward-5kmh.json")
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(results, indent=2))
    clean = [r["runs"] for r in results if r["complete_without_collision_or_teleport"]]
    print("Eligible scenarios", len(clean), "/", len(results))
    for w in ("0", "0.5", "1", "2"):
        print(
            w,
            "lowest cost (ties included)",
            {
                name: sum(
                    r[name]["costs"][w] == min(x["costs"][w] for x in r.values())
                    for r in clean
                )
                for name in ("actuated", "cycle", "pedestrian_priority")
            },
        )

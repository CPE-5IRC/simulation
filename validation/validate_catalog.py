"""Compile, replay and measure each family. Visualization is opt-in and offline."""

import argparse
import json
import xml.etree.ElementTree as ET
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from tempo_simulator import generate
from tempo_simulator.catalog import FAMILIES, LEVELS, scenario


def snapshot(sim, t):
    def pos(domain, key):
        x, y = domain.getPosition(key)
        return [round(x, 1), round(y, 1)]

    return [
        t,
        [pos(sim.vehicle, k) for k in sim.vehicle.getIDList()],
        [pos(sim.person, k) for k in sim.person.getIDList()],
        {
            k: sim.trafficlight.getRedYellowGreenState(k)
            for k in sim.trafficlight.getIDList()
        },
    ]


def evaluate(job):
    import libsumo as sim

    from tempo_simulator.control import actuated
    from tempo_simulator.reward import RewardConfig
    from tempo_simulator.simulator import Simulator

    folder, kind, level, seed, record = job
    cfg = scenario(kind, level, seed)
    if folder.exists():
        if json.loads((folder / "config.json").read_text()) != cfg:
            raise ValueError(f"Different configuration in {folder}")
        summary = json.loads((folder / "summary.json").read_text())
    else:
        summary = generate(cfg, folder)
    frames = []
    peak = 0
    edges = summary["directed_roles"]
    off = [k for k, v in edges.items() if v == "ramp" and "off_" in k]
    routes = ET.parse(folder / "traffic.rou.xml")
    paths = {e.get("id"): e.get("edges").split() for e in routes.findall("route")}
    paths = [paths[v.get("route")] for v in routes.findall("vehicle")]
    with Simulator(folder, save=True, reward=RewardConfig(), drain=1800) as city:
        f = city.reset(seed=seed)
        while not f.done:
            if record and f.time_s % 2 == 0 and f.time_s <= 300:
                frames.append(snapshot(sim, f.time_s))
            if off:
                peak = max(peak, max(sim.edge.getLastStepHaltingNumber(e) for e in off))
            f = city.step(f, {k: actuated(f.signals[k]) for k in f.required})
        m = city.metrics()
    if frames:
        (folder / "frames.json").write_text(json.dumps(frames, separators=(",", ":")))
    result = {
        "city": kind,
        "level": level,
        "seed": seed,
        "lights": summary["signals"],
        "crossings": summary["crossings"],
        "rate": summary["vehicles_per_hour"],
        "reference": summary["reference_vph"],
        "vehicles": summary["vehicles"],
        "pedestrians": summary["pedestrians"],
        "missing_car": summary["vehicles"] - m["arrived"],
        "missing_walk": summary["pedestrians"] - m["pedestrians_arrived"],
        "seconds": m["duration_s"],
        "collisions": m["collisions"],
        "teleports": m["teleports"],
        "auto_wait": m["reward"]["vehicles"]["mean_wait_s"],
        "walk_wait": m["reward"]["pedestrians"]["mean_wait_s"],
        "warnings": len(m["warnings"]),
        "off_ramp_trips": sum(any(e in off for e in p) for p in paths),
        "peak_ramp_stopped": peak,
        "detours": len(m["detours"]),
    }
    result["valid"] = not any(
        result[k] for k in ("missing_car", "missing_walk", "collisions", "teleports")
    )
    (folder / "check.json").write_text(json.dumps(result, indent=2))
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--seed", type=int, default=431)
    parser.add_argument("--workers", type=int, default=5)
    parser.add_argument("--record", action="store_true")
    parser.add_argument("--levels", nargs="+", choices=LEVELS, default=list(LEVELS))
    args = parser.parse_args()
    args.folder.mkdir(parents=True, exist_ok=True)
    results = []
    with ProcessPoolExecutor(args.workers) as pool:
        jobs = {
            pool.submit(
                evaluate, (args.folder / k / l, k, l, args.seed, args.record)
            ): (k, l)
            for l in args.levels
            for k in FAMILIES
        }
        for task in as_completed(jobs):
            kind, level = jobs[task]
            try:
                r = task.result()
            except Exception as exc:  # noqa: BLE001 - record failing scenarios and exit nonzero
                r = {"city": kind, "level": level, "valid": False, "error": str(exc)}
            results.append(r)
            print(kind, level, "OK" if r["valid"] else r, flush=True)
    results.sort(key=lambda r: (r["city"], r["level"]))
    (args.folder / "results.json").write_text(json.dumps(results, indent=2))
    if not all(r["valid"] for r in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

"""Paired stress tests. Identical trips across controllers and incident controls."""

import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from tempo_simulator import generate
from tempo_simulator.control import run


def evaluate(task):
    name, seed = task
    base = name if name in ("isolated", "radial", "downtown") else "incident"
    cfg = json.loads(Path(f"examples/{base}.json").read_text())
    traffic = cfg["traffic"]
    traffic.pop("load", None)
    traffic.update(seed=seed, vehicles_per_hour=1836)
    if name == "witness":
        del traffic["incidents"]
    if name in ("isolated", "radial", "downtown"):
        cfg["city"].update(signalized_ratio=1, pedestrian_crossings=True)
        traffic.update(vehicles_per_hour=4800, pedestrians_per_hour=900, duration_s=600)
    with TemporaryDirectory() as tmp:
        folder = Path(tmp) / "case"
        generate(cfg, folder)
        return {
            "case": name,
            "config": cfg,
            "fixed": run(folder, None, drain=3600),
            "raw": run(folder, recover=False, drain=3600),
            "reactive": run(folder, drain=3600),
        }


if __name__ == "__main__":
    tasks = [
        (name, seed)
        for name in ("incident", "witness", "isolated", "radial", "downtown")
        for seed in (15, 16, 17)
    ]
    with ProcessPoolExecutor(5) as pool:
        rows = list(pool.map(evaluate, tasks))
    path = Path("scenarios/stress.json")
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(rows, indent=2))
    for row in rows:
        print(
            row["case"],
            row["config"]["traffic"]["seed"],
            [
                (
                    x["unfinished"],
                    x["unfinished_walks"],
                    len(x["detours"]),
                    x["max_ped_stop_s"],
                    x.get("max_call_s"),
                    x["collisions"],
                    x["teleports"],
                )
                for x in (row["fixed"], row["raw"], row["reactive"])
            ],
        )

    for row in rows:
        for mode in ("fixed", "raw", "reactive"):
            x = row[mode]
            if (
                x["collisions"]
                or x["teleports"]
                or x["requested"]
                != x["arrived"] + x["on_road_at_end"] + x["uninserted_at_end"]
            ):
                raise RuntimeError((row["case"], mode, x))
            if mode != "raw" and (x["unfinished"] or x["unfinished_walks"]):
                raise RuntimeError((row["case"], mode, x))
            if row["case"] != "incident" and x["detours"]:
                raise RuntimeError("Unexpected detour in control")

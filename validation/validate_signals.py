"""Short paired control experiment, no training or geographical holdout."""

import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory

from tempo_simulator import generate
from tempo_simulator.control import actuated, run
from validation.validate_cities import scenario


def evaluate(seed):
    cfg = scenario(seed)
    cfg["city"]["pedestrian_crossings"] = True
    cfg["city"]["signalized_ratio"] = 1
    cfg["traffic"].update(
        profile="morning",
        duration_s=600,
        vehicles_per_hour=540,
        pedestrians_per_hour=180,
        district_walk_share=0.4,
    )
    with TemporaryDirectory() as tmp:
        folder = Path(tmp) / "signal"
        generate(cfg, folder)
        return {
            "config": cfg,
            "fixed": run(folder, policy=None),
            "separate": run(folder, pair_opposites=False),
            "paired": run(folder, actuated),
            "every_second": run(folder, decision=1),
            "every_five": run(folder, decision=5),
        }


if __name__ == "__main__":
    with ProcessPoolExecutor(6) as pool:
        rows = list(pool.map(evaluate, range(42)))
    path = Path("scenarios/signals.json")
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(rows, indent=2))
    for mode in ("fixed", "separate", "paired", "every_second", "every_five"):
        group = [r[mode] for r in rows]
        print(
            mode,
            len(group),
            mean(x["vehicle_seconds"] / x["requested"] for x in group),
            mean(x["ped_stopped_seconds"] / x["pedestrians"] for x in group),
            max(x.get("max_call_s", 0) for x in group),
        )
        for x in group:
            if (
                x["requested"] != x["arrived"]
                or x["pedestrians"] != x["pedestrians_arrived"]
                or x["collisions"]
                or x["teleports"]
            ):
                raise RuntimeError(x)

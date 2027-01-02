"""Measure requested, inserted and finished traffic at the end of demand and after drain."""

import json
import subprocess
import xml.etree.ElementTree as ET
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory

import sumo

from tempo_simulator import generate


def measure(task):
    name, seed, rate = task
    config = json.loads((Path("examples") / f"{name}.json").read_text())
    config["traffic"].update(seed=seed, vehicles_per_hour=rate)
    duration = config["traffic"]["duration_s"]
    with TemporaryDirectory() as tmp:
        folder = Path(tmp) / "scenario"
        summary = generate(config, folder)
        proc = subprocess.run(
            [
                str(Path(sumo.SUMO_HOME) / "bin" / "sumo"),
                "-c",
                "city.sumocfg",
                "--no-step-log",
                "--end",
                str(duration + 1800),
                "--summary-output",
                "flow.xml",
                "--collision.action",
                "warn",
            ],
            cwd=folder,
            timeout=60,
            capture_output=True,
            check=True,
        )
        snapshots = ET.parse(folder / "flow.xml").findall("step")

        def counts(step):
            inserted = int(step.get("inserted"))
            arrived = int(step.get("arrived"))
            return {
                "waiting": summary["vehicles"] - inserted,
                "on_road": int(step.get("running")),
                "arrived": arrived,
                "removed": inserted - arrived - int(step.get("running")),
            }

        return {
            "profile": name,
            "seed": seed,
            "rate": rate,
            "requested": summary["vehicles"],
            "end": counts(snapshots[duration - 1]),
            "drain": counts(snapshots[-1]),
            "warnings": proc.stderr.decode(errors="replace").splitlines(),
        }


if __name__ == "__main__":
    tasks = [
        (p, i, r)
        for p in ("morning", "evening")
        for r in (600, 1200, 2400, 4800)
        for i in range(5)
    ]
    with ProcessPoolExecutor(6) as pool:
        rows = list(pool.map(measure, tasks))
    root = Path("scenarios")
    root.mkdir(exist_ok=True)
    (root / "load.json").write_text(json.dumps(rows, indent=2))
    for name, rate in sorted({(x["profile"], x["rate"]) for x in rows}):
        group = [x for x in rows if x["profile"] == name and x["rate"] == rate]
        print(
            name,
            rate,
            mean(x["requested"] for x in group),
            [
                mean(x["end"][k] for x in group)
                for k in ("waiting", "on_road", "arrived")
            ],
            sum(x["requested"] - x["drain"]["arrived"] for x in group),
            sum(len(x["warnings"]) for x in group),
        )

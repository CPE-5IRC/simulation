"""Exercise deterministic layouts, all boundary OD pairs and sparse SUMO trips."""

import argparse
import hashlib
import json
import random
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import sumo

from tempo_simulator import generate


def scenario(seed):
    rng = random.Random(seed)
    kind = ("isolated", "corridor", "grid", "irregular", "river", "radial", "downtown")[
        seed % 7
    ]
    spec = {
        "seed": seed,
        "topology": kind,
        "signalized_ratio": rng.choice([0.5, 0.75, 1.0]),
        "max_lanes": rng.choice([2, 3]),
        "pedestrian_crossings": rng.choice([True, False]),
        "turning_lanes": rng.choice([True, False]),
    }
    if kind == "radial":
        spec.update(arms=rng.choice([4, 5]), rings=rng.choice([1, 2, 3]))
    elif kind == "corridor":
        spec.update(intersections=rng.randint(2, 8))
    elif kind != "isolated":
        spec.update(cols=rng.randint(3, 5), rows=rng.randint(2, 5))
    if kind in ("irregular", "grid", "river"):
        spec.update(one_way_ratio=rng.choice([0, 0.15, 0.25]))
    return {
        "city": spec,
        "traffic": {
            "seed": seed + 2000,
            "duration_s": 240,
            "vehicles_per_hour": 240,
            "profile": rng.choice(["steady", "peak"]),
        },
    }


def check(seed, traffic=False):
    config = scenario(seed)
    if traffic:
        config["city"]["pedestrian_crossings"] = True
        config["traffic"].update(
            profile=("morning", "evening", "mixed")[seed % 3],
            duration_s=600,
            vehicles_per_hour=540,
            pedestrians_per_hour=180,
            district_walk_share=0.6,
            driver_mix={"cautious": 20, "regular": 65, "brisk": 15},
            zone_seed=seed // 7,
            platoon_size=3 if seed % 4 == 0 else 1,
        )
    record = {"config": config}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "a", Path(tmp) / "b"
            summary = generate(config, a)
            record.update(summary)
            if config["city"]["turning_lanes"] and not summary["turn_only_lanes"]:
                raise ValueError("No dedicated turning lanes")
            if config["city"]["pedestrian_crossings"] and not summary["crossings"]:
                raise ValueError("No crossings")
            if generate(config, b) != summary:
                raise ValueError("metadata differs")
            for name in (
                "city.nod.xml",
                "city.edg.xml",
                "traffic.rou.xml",
                "city.net.xml",
                "incidents.add.xml",
                "demand.json",
            ):
                if name.endswith(".json"):
                    if (a / name).read_bytes() != (b / name).read_bytes():
                        raise ValueError(name)
                    continue
                if ET.tostring(ET.parse(a / name).getroot()) != ET.tostring(
                    ET.parse(b / name).getroot()
                ):
                    raise ValueError(name)
            record["fingerprint"] = hashlib.sha256(
                (a / "city.nod.xml").read_bytes() + (a / "city.edg.xml").read_bytes()
            ).hexdigest()
            result = subprocess.run(
                [
                    str(Path(sumo.SUMO_HOME) / "bin" / "sumo"),
                    "-c",
                    "city.sumocfg",
                    "--no-step-log",
                    "--end",
                    "4200" if traffic else "2400",
                    "--tripinfo-output",
                    "trips.xml",
                    "--collision.action",
                    "warn",
                ],
                cwd=a,
                check=False,
                capture_output=True,
                timeout=30,
            )
            log = result.stderr.decode(errors="replace")
            record["warnings"] = (a / "conversion.log").read_text(
                errors="replace"
            ).splitlines() + log.splitlines()
            if (
                result.returncode
                or "collision" in log.lower()
                or "teleport" in log.lower()
            ):
                raise ValueError(log[:400])
            trips = ET.parse(a / "trips.xml")
            arrived = {i.get("id") for i in trips.findall("tripinfo")}
            if not arrived or arrived != {
                v.get("id") for v in ET.parse(a / "traffic.rou.xml").findall("vehicle")
            }:
                raise ValueError("incomplete trips")
            people = trips.findall("personinfo")
            if {p.get("id") for p in people} != {
                p.get("id") for p in ET.parse(a / "traffic.rou.xml").findall("person")
            } or any(float(p.find("walk").get("arrival")) < 0 for p in people):
                raise ValueError("incomplete pedestrian trips")
    except (
        OSError,
        ValueError,
        RuntimeError,
        subprocess.SubprocessError,
        ET.ParseError,
    ) as exc:
        record["error"] = str(exc)
    return record


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--traffic", action="store_true", help="Validate mixed traffic and pedestrians"
    )
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.report is None:
        args.report = Path(
            "scenarios/validation-traffic.jsonl"
            if args.traffic
            else "scenarios/validation.jsonl"
        )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    successes = Counter()
    fingerprints = set()
    with (
        args.report.open("w", encoding="utf-8") as file,
        ProcessPoolExecutor(args.workers) as pool,
    ):
        for i, row in enumerate(
            pool.map(check, range(args.count), [args.traffic] * args.count), 1
        ):
            if "error" not in row:
                if row["fingerprint"] in fingerprints:
                    row["error"] = "duplicate network"
                else:
                    fingerprints.add(row["fingerprint"])
                    successes[row["topology"]] += 1
            if "error" in row and i <= 40:
                print(i - 1, row["error"][:160])
            print(json.dumps(row), file=file, flush=True)
            if i % 100 == 0:
                print(i, sum(successes.values()), flush=True)
    print(successes)
    if sum(successes.values()) != args.count:
        raise SystemExit(1)

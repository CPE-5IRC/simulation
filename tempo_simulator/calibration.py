"""Estimate an operational load threshold under the generated signal plan."""

import json
import math
import shutil
import subprocess
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

import sumo

from . import demand

SEEDS = (371201, 371202, 371203)


def measure(folder, duration, seed):
    # Include vehicles that never entered. Charge unfinished trips until cutoff.
    cutoff = duration + 900
    proc = subprocess.run(
        [
            str(Path(sumo.SUMO_HOME) / "bin" / "sumo"),
            "-n",
            "city.net.xml",
            "-r",
            "traffic.rou.xml",
            "--time-to-teleport",
            "-1",
            "--end",
            str(cutoff),
            "--no-step-log",
            "--tripinfo-output",
            "trips.xml",
            "--collision.action",
            "warn",
        ],
        cwd=folder,
        timeout=120,
        capture_output=True,
        check=True,
    )
    departures = {
        v.get("id"): int(v.get("depart"))
        for v in ET.parse(folder / "traffic.rou.xml").findall("vehicle")
    }
    arrivals = {
        v.get("id"): float(v.get("arrival"))
        for v in ET.parse(folder / "trips.xml").findall("tripinfo")
    }
    if not departures:
        raise ValueError("No trips in calibration. Increase duration_s")
    seconds = sum(arrivals.get(k, cutoff) - t for k, t in departures.items())
    return {
        "seed": seed,
        "requested": len(departures),
        "unfinished": len(departures) - len(arrivals),
        "seconds_per_request": seconds / len(departures),
        "warnings": proc.stderr.decode(errors="replace").splitlines(),
    }


def calibrate(folder, net, gates, traffic, load):
    if (
        type(load) not in (int, float)
        or not math.isfinite(load)
        or load <= 0
        or "vehicles_per_hour" in traffic
    ):
        raise ValueError("Provide either positive load or vehicles_per_hour")
    duration = traffic.get("duration_s")
    if type(duration) is not int or duration < 300:
        raise ValueError("Load calibration needs duration_s >= 300")
    curves = []

    def probe(rate):
        with ThreadPoolExecutor(len(SEEDS)) as pool:
            jobs = []
            for seed in SEEDS:
                path = Path(temp) / str(seed)
                if not path.exists():
                    path.mkdir()
                    shutil.copyfile(folder / "city.net.xml", path / "city.net.xml")
                demand.generate(
                    path,
                    net,
                    gates,
                    **{**traffic, "vehicles_per_hour": rate, "seed": seed},
                )
                jobs.append(pool.submit(measure, path, duration, seed))
            samples = [job.result() for job in jobs]
        cost = median(s["seconds_per_request"] for s in samples)
        curves.append({"rate": rate, "median_seconds": cost, "samples": samples})
        return cost

    with TemporaryDirectory(dir=folder) as temp:
        # Keep each worker's files separate while sharing one compiled network.
        low = 240
        target = 1.5 * probe(low)
        high = low * 2
        while probe(high) < target:
            low = high
            high *= 2
            if high > 15360:
                raise ValueError("No congestion threshold found. Use vehicles_per_hour")
        for _ in range(4):
            mid = (low + high) // 2
            if probe(mid) >= target:
                high = mid
            else:
                low = mid
    report = {
        "baseline_vph": 240,
        "threshold_seconds": target,
        "bracket_vph": [low, high],
        "load": load,
        "probes": curves,
    }
    (folder / "calibration.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    return high

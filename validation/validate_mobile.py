"""Offline sampling study on an existing Tempo replay, never a policy input."""

import argparse
import json
from collections import Counter, deque
from math import isfinite
from pathlib import Path

import libsumo as sim

from tempo_simulator.matching import Matcher, roads
from tempo_simulator.mobile import MobileConfig, Transmitter, noisy_position, phone


def score(metric, match, truth):
    if match is None:
        metric["abstained"] += 1
        return
    edge, distance = truth
    correct = match.edge == edge
    metric["correct" if correct else "wrong"] += 1
    metric[match.confidence] += 1
    if correct:
        metric["absolute_error_m"] += abs(distance - match.remaining_m)
    else:
        metric[match.confidence + "_wrong"] += 1
        if edge.startswith(":"):
            metric["inside_junction_wrong"] += 1


def summary(metric):
    correct, wrong = metric["correct"], metric["wrong"]
    return {
        "correct": correct,
        "wrong": wrong,
        "abstained": metric["abstained"],
        "inside_junction_wrong": metric["inside_junction_wrong"],
        "high": metric["high"],
        "high_wrong": metric["high_wrong"],
        "medium": metric["medium"],
        "medium_wrong": metric["medium_wrong"],
        "precision_percent": round(100 * correct / (correct + wrong), 3)
        if correct + wrong
        else None,
        "distance_mae_m": round(metric["absolute_error_m"] / correct, 3)
        if correct
        else None,
    }


def evaluate(folder, seeds=(), sigma_m=0.0):
    if not isfinite(sigma_m) or sigma_m < 0:
        raise ValueError("Invalid GPS noise")
    stats = json.loads((folder / "tempo.json").read_text())
    periods = (1, 5, 10, 20)
    expected = dict.fromkeys(periods, 0.0)
    events = 0
    history = deque(maxlen=16)
    feeds = {
        cfg: Transmitter(cfg)
        for seed in seeds
        for period in (5, 10)
        for percent in (0, 10, 25, 50, 100)
        for cfg in [MobileConfig(percent, period, seed)]
    }
    matcher = Matcher(roads(folder / "tempo.net.xml")) if feeds else None
    covered = Counter()
    usable = Counter()
    metrics = {cfg: Counter() for cfg in feeds}
    trip_ids = {}
    sim.start(
        [
            "sumo",
            "-c",
            str(folder / "tempo.sumocfg"),
            "--no-step-log",
            "--collision.action",
            "warn",
        ]
    )
    try:
        by_lane = {}
        for loop in sim.inductionloop.getIDList():
            if loop.startswith("up_"):
                lane = sim.inductionloop.getLaneID(loop)
                by_lane[lane] = (
                    loop,
                    sim.lane.getEdgeID(lane),
                    sim.inductionloop.getPosition(loop),
                )
        if not by_lane:
            raise ValueError("Regenerate the replay with the dual loops")
        for t in range(stats["duration_s"]):
            for event in stats["detours"]:
                if t == event["time"]:
                    sim.vehicle.setRoute(event["vehicle"], event["replacement"])
            before = {}
            truth = {}
            for v in sim.simulation.getDepartedIDList():
                for seed in seeds:
                    trip_ids[seed, v] = phone(seed, v).trip_id
            for v in sim.vehicle.getIDList():
                lane = sim.vehicle.getLaneID(v)
                truth[v] = (
                    sim.vehicle.getRoadID(v),
                    sim.lane.getLength(lane) - sim.vehicle.getLanePosition(v),
                )
                if lane in by_lane:
                    _, edge, position = by_lane[lane]
                    if sim.vehicle.getLanePosition(v) < position:
                        before[v] = edge
            # Ground truth is used only to score outputs, never by Matcher.
            labels = {
                trip_ids[seed, v]: label for v, label in truth.items() for seed in seeds
            }
            cache = {}
            sent = {}
            for cfg, feed in feeds.items():
                sent[cfg] = {}
                for p in feed.tick(t):
                    if p.trip_id not in cache:
                        p = noisy_position(p, sigma_m)
                        cache[p.trip_id] = matcher.match(p, t)
                    match = cache[p.trip_id]
                    score(metrics[cfg], match, labels[p.trip_id])
                    sent[cfg][p.trip_id] = match.edge if match else None
            history.append((t, before, sent))
            sim.simulationStep()
            for loop, edge, _ in by_lane.values():
                for v, _, arrival, _, _ in sim.inductionloop.getVehicleData(loop):
                    if not t < arrival <= t + 1:
                        continue
                    events += 1
                    # Integrate exactly over uniform integer clock offsets.
                    times = [
                        s
                        for s, frame, _ in history
                        if 5 <= arrival - s <= 15 and frame.get(v) == edge
                    ]
                    for cfg in feeds:
                        key = (cfg.seed, v)
                        if any(
                            s in times and trip_ids[key] in packets[cfg]
                            for s, _, packets in history
                        ):
                            covered[cfg] += 1
                            if any(
                                s in times and packets[cfg].get(trip_ids[key]) == edge
                                for s, _, packets in history
                            ):
                                usable[cfg] += 1
                    for period in periods:
                        expected[period] += len({s % period for s in times}) / period
    finally:
        sim.close()
    if events != sum(x["entries"] for x in stats["loop_totals"].values()):
        raise RuntimeError("Replay entry count differs from the original run")
    if not events:
        raise ValueError("No upstream crossings")
    return {
        "scenario": str(folder),
        "entries": events,
        "sigma_m": sigma_m,
        "samples": [
            {
                **feed.report(),
                "covered": covered[cfg],
                "matched_crossings": usable[cfg],
                "matched_coverage_percent": round(100 * usable[cfg] / events, 2),
                "matching": summary(metrics[cfg]),
                "coverage_percent": round(100 * covered[cfg] / events, 2),
            }
            for cfg, feed in feeds.items()
        ],
        "coverage_percent_if_all_share": {
            p: round(100 * n / events, 2) for p, n in expected.items()
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    parser.add_argument("--seeds", type=int, default=5)
    parser.add_argument("--sigma-m", type=float, default=0)
    args = parser.parse_args()
    if args.seeds < 1:
        parser.error("--seeds must be positive")
    print(
        json.dumps(
            [evaluate(f, range(args.seeds), args.sigma_m) for f in args.folders],
            indent=2,
        )
    )

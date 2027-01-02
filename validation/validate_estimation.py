"""Compare sensor inputs on paired SUMO replays, with disjoint calibration/test maps."""

import json
from collections import Counter, defaultdict, deque
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import libsumo as sim

from tempo_simulator import generate
from tempo_simulator.control import run
from tempo_simulator.estimation import (
    EMPTY,
    HORIZON,
    Estimator,
    LoopHistory,
    RecentPhones,
)
from tempo_simulator.matching import Matcher, roads
from tempo_simulator.mobile import MobileConfig, Transmitter, noisy_position
from tempo_simulator.sensors import UPSTREAM_M, Detector
from tempo_simulator.signals import compile_plans
from validation.validate_cities import scenario

CONFIGS = [
    (rate, period)
    for rate in (0, 10, 25, 50, 100)
    for period in (5, 10)
    if rate or period == 5
]


def backed_up(vehicles):
    """Evaluation label from ordered (distance from line, speed) on ONE lane."""
    last = 0
    for distance, speed in vehicles:
        if speed >= 0.5 or distance - last > 10:
            break
        if distance > UPSTREAM_M:
            return True
        last = distance
    return False


def truth(lane, length):
    cars = sim.lane.getLastStepVehicleIDs(lane)
    return backed_up(
        (length - sim.vehicle.getLanePosition(v), sim.vehicle.getSpeed(v))
        for v in reversed(cars)
    )


def replay_frames(folder, stats, duration, seed):
    network = folder / "tempo.net.xml"
    matcher = Matcher(roads(network))
    plans = compile_plans(network)
    feeds = {k: Transmitter(MobileConfig(*k, seed)) for k in CONFIGS}
    phones = {k: RecentPhones() for k in CONFIGS}
    sim.start(
        [
            "sumo",
            "-c",
            str(folder / "tempo.sumocfg"),
            "--collision.action",
            "warn",
            "--no-step-log",
        ]
    )
    try:
        detectors = [Detector(p) for p in plans.values()]
        lengths = {
            lane: sim.lane.getLength(lane) for d in detectors for lane in d.totals
        }
        branches = defaultdict(list)
        for lane in lengths:
            branches[sim.lane.getEdgeID(lane)].append(lane)
        histories = {edge: LoopHistory() for edge in branches}
        for t in range(duration + 1):
            for event in stats["detours"]:
                if t == event["time"]:
                    sim.vehicle.setRoute(event["vehicle"], event["replacement"])
            readings = {
                lane: r
                for detector in detectors
                for lane, r in detector.sample(t).items()
            }
            totals = {
                e: histories[e].update([readings[l] for l in lanes])
                for e, lanes in branches.items()
            }
            cache = {}
            for key, feed in feeds.items():
                for p in feed.tick(t):
                    if p.trip_id not in cache:
                        noisy = noisy_position(p, 5)
                        cache[p.trip_id] = (noisy, matcher.match(noisy, t))
                    phones[key].receive(*cache[p.trip_id], t)
            yield t, branches, lengths, histories, totals, phones
            if t < duration:
                sim.simulationStep()
    finally:
        sim.close()


def collect(folder, stats, duration, seed):
    rows = {k: Counter() for k in CONFIGS}
    pending = deque()
    with closing(replay_frames(folder, stats, duration, seed)) as frames:
        for t, branches, lengths, histories, totals, phones in frames:
            if pending and pending[0][0] + HORIZON == t:
                _, snap, signals = pending.popleft()
                for edge, (loops, previous, queue) in snap.items():
                    arrival = totals[edge] > previous
                    for k, g in signals.items():
                        rows[k][loops, g.get(edge, EMPTY), arrival, queue] += 1
            if 30 <= t <= duration - HORIZON and t % 2 == 0:
                snap = {
                    e: (
                        histories[e].features(),
                        totals[e],
                        any(truth(l, lengths[l]) for l in lanes),
                    )
                    for e, lanes in branches.items()
                }
                pending.append((t, snap, {k: p.features(t) for k, p in phones.items()}))
    if pending:
        raise RuntimeError("Missing labels")
    return rows


def sample(i):
    cfg = scenario(700 + i)
    cfg["city"].update(pedestrian_crossings=True, signalized_ratio=1)
    cfg["traffic"].update(
        duration_s=600,
        profile="morning",
        pedestrians_per_hour=180,
        vehicles_per_hour=4200 if i >= 42 else 1800 if (i // 7) % 2 else 540,
    )
    with TemporaryDirectory() as root:
        folder = Path(root) / "case"
        generate(cfg, folder)
        stats = run(folder, save=True)
        if stats["collisions"] or stats["teleports"]:
            raise RuntimeError("Unsafe episode")
        return cfg, collect(folder, stats, 600, seed=700 + i)


def scores(model, rows):
    totals = Counter()
    bins = defaultdict(Counter)
    alarms = defaultdict(Counter)
    n = sum(rows.values())
    for (loops, gps, a, q), count in rows.items():
        predictions = {
            "prior": model.predict(),
            "loops": model.predict(loops),
            "gps": model.predict(gps=gps),
            "both": model.predict(loops, gps),
        }
        for name, est in predictions.items():
            for task, p, y in [
                ("arrival", est.arrival_10s, a),
                ("queue", est.queue_beyond_20m, q),
            ]:
                label = name + "_" + task
                totals[label] += count * (p - y) ** 2
                bins[label][min(9, int(p * 10))] += count * (p - y)
                if task == "queue":
                    alarms[name][p >= 0.5, y] += count
        totals["arrival_rate"] += count * a
        totals["queue_rate"] += count * q
    return {
        "n": n,
        "queue_alarms_at_half": {
            name: {"tp": v[True, True], "fp": v[True, False], "fn": v[False, True]}
            for name, v in alarms.items()
        },
        **{k: v / n for k, v in totals.items()},
        **{k + "_ece": sum(map(abs, b.values())) / n for k, b in bins.items()},
    }


def evaluate():
    train = {k: Counter() for k in CONFIGS}
    test = []
    configs = []
    output = Path("scenarios/estimates")
    output.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(5) as pool:
        for i, (cfg, rows) in enumerate(pool.map(sample, range(49))):
            configs.append(cfg)
            if i < 28:
                for k in CONFIGS:
                    train[k].update(rows[k])
            else:
                test.append(rows)
    results = []
    for k in CONFIGS:
        model = Estimator()
        for item, n in train[k].items():
            model.learn(*item, n)
        model_file = output / f"mobile-{k[0]}-{k[1]}s.json"
        model_file.write_text(json.dumps(model.export()))
        model = Estimator.from_rows(json.loads(model_file.read_text()))
        pooled = Counter()
        stress = Counter()
        maps = []
        for i, row in enumerate(test):
            (pooled if i < 14 else stress).update(row[k])
            maps.append(scores(model, row[k]))
        if k[0] == 0:
            for metrics in maps:
                for task in ("arrival", "queue"):
                    if metrics["loops_" + task] != metrics["both_" + task]:
                        raise RuntimeError(
                            "Zero participation changed the loop baseline"
                        )
        results.append(
            {
                "percent": k[0],
                "period_s": k[1],
                "train_n": sum(train[k].values()),
                "test": scores(model, pooled),
                "per_map": maps[:14],
                "stress": scores(model, stress),
                "stress_per_map": maps[14:],
            }
        )
    return {
        "train": configs[:28],
        "test": configs[28:42],
        "stress": configs[42:],
        "sigma_m": 5,
        "results": results,
    }


if __name__ == "__main__":
    report = evaluate()
    path = Path("scenarios/estimation.json")
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(report, indent=2))
    for row in report["results"]:
        print(
            row["percent"],
            row["period_s"],
            row["test"]["both_arrival"],
            row["stress"]["both_queue"],
        )

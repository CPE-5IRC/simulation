"""Offline evaluation of queue extent and upstream blocking on paired replays."""

import argparse
import json
import xml.etree.ElementTree as ET
from bisect import bisect_left
from collections import Counter, defaultdict, deque
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import libsumo as sim

from tempo_simulator import generate
from tempo_simulator.control import run
from tempo_simulator.queues import (
    DISTANCES,
    QueueModel,
    features,
    gps_feature,
    stopped_distances,
)
from validation.validate_cities import scenario
from validation.validate_estimation import CONFIGS, HORIZON, replay_frames


def extent(vehicles):
    """Distance to the rear bumper of the last vehicle in a continuous queue."""
    last = rear = 0
    for distance, speed, size in vehicles:
        if speed >= 0.5 or distance - last > 10:
            break
        last = distance
        rear = distance + size
    return rear


def connectors(network):
    # Only the last internal link feeding a particular receiving lane.
    links = defaultdict(list)
    for c in ET.parse(network).findall("connection"):
        if c.get("from").startswith(":") and not c.get("via"):
            links[c.get("to") + "_" + c.get("toLane")].append(
                c.get("from") + "_" + c.get("fromLane")
            )
    return links


def label(lanes, lengths, links):
    longest = 0
    blocked = False
    for lane in lanes:
        length = lengths[lane]
        distance = extent(
            (
                length - sim.vehicle.getLanePosition(v),
                sim.vehicle.getSpeed(v),
                sim.vehicle.getLength(v),
            )
            for v in reversed(sim.lane.getLastStepVehicleIDs(lane))
        )
        longest = max(longest, min(length, distance))
        if length - distance <= 10 and distance > 0:
            blocked |= any(
                sim.vehicle.getWaitingTime(v) >= 3
                for link in links[lane]
                for v in sim.lane.getLastStepVehicleIDs(link)
            )
    return longest, blocked


def collect(folder, stats, duration, seed):
    links = connectors(folder / "tempo.net.xml")
    rows = {k: Counter() for k in CONFIGS}
    pending = deque()
    start_counts = Counter()
    last = set()
    with closing(replay_frames(folder, stats, duration, seed)) as frames:
        for t, branches, lengths, histories, _, phones in frames:
            if t == 0:
                interior = {
                    e for e, lanes in branches.items() if any(links[l] for l in lanes)
                }
                sizes = {e: lengths[lanes[0]] for e, lanes in branches.items()}
            labels = {e: label(lanes, lengths, links) for e, lanes in branches.items()}
            near = {
                e
                for e, (distance, _) in labels.items()
                if e in interior and distance >= 0.8 * sizes[e]
            }
            blocked = {e for e, (_, b) in labels.items() if b and e in interior}
            if t > 30:
                start_counts.update(blocked - last)
            last = blocked
            for _, _, _, future_near, future_block in pending:
                future_near.update(near)
                future_block.update(blocked)
            if pending and pending[0][0] + HORIZON == t:
                _, snap, signals, future_near, future_block = pending.popleft()
                for e, (geo, loops, band, pct, risk1, risk2) in snap.items():
                    a = e in future_near if risk1 else None
                    b = e in future_block if risk2 else None
                    for k, g in signals.items():
                        rows[k][
                            geo,
                            loops,
                            gps_feature(g.get(e, 0), sizes[e]),
                            band,
                            pct,
                            a,
                            b,
                        ] += 1
            if 30 <= t <= duration - HORIZON and t % 2 == 0:
                snap = {}
                for e, lanes in branches.items():
                    d = labels[e][0]
                    snap[e] = (
                        *features(histories[e], sizes[e], len(lanes)),
                        bisect_left(DISTANCES, d),
                        round(100 * d / sizes[e]),
                        e in interior and e not in near,
                        e in interior and e not in blocked,
                    )
                pending.append(
                    (
                        t,
                        snap,
                        {k: stopped_distances(p, t) for k, p in phones.items()},
                        set(),
                        set(),
                    )
                )
    return dict(start_counts), rows


def sample(i):
    targeted = i >= 49
    seed = 910 + 7 * ((i - 49) // 3) + 4 + (i - 49) % 3 if targeted else 840 + i
    cfg = scenario(seed)
    cfg["city"].update(signalized_ratio=1, pedestrian_crossings=True)
    rate = 7800 if targeted else 5400 if i >= 42 else (1800, 4200)[(i // 7) % 2]
    cfg["traffic"].update(
        duration_s=900 if targeted else 600,
        profile="morning",
        vehicles_per_hour=rate,
        pedestrians_per_hour=180,
    )
    with TemporaryDirectory() as tmp:
        folder = Path(tmp) / "case"
        generate(cfg, folder)
        stats = run(folder, save=True, drain=0)
        if stats["collisions"] or stats["teleports"]:
            raise RuntimeError("Invalid run")
        starts, rows = collect(folder, stats, cfg["traffic"]["duration_s"], seed)
        return {"config": cfg, "block_starts": starts}, rows


def average_precision(hist):
    total = sum(v[1] for v in hist.values())
    if not total:
        return None
    samples = positive = area = 0
    for p in sorted(hist, reverse=True):
        count, hits = hist[p]
        samples += count
        positive += hits
        area += hits * positive / samples
    return area / total


def score(model, rows):
    n = sum(rows.values())
    counts = Counter()
    errors = defaultdict(Counter)
    cache = {}
    rankings = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for (geo, loops, gps, band, pct, a, b), weight in rows.items():
        counts["band" + str(band)] += weight
        counts["long"] += weight * (band >= 2)
        for task, y in (("near", a), ("block", b)):
            if y is not None:
                counts[task] += weight
                counts[task + "_yes"] += weight * y
        key = geo, loops, gps
        if key not in cache:
            cache[key] = {
                "loops": model.predict(geo, loops),
                "gps": model.predict(geo, gps=gps),
                "both": model.predict(geo, loops, gps),
            }
        for name, est in cache[key].items():
            err = errors[name]
            err["band"] += weight * sum(
                (p - (band == i)) ** 2 for i, p in enumerate(est.bands)
            )
            diff = abs(100 * est.fraction - pct)
            err["mae"] += weight * diff
            if band >= 2:
                err["long_mae"] += weight * diff
            for task, y, p in (
                ("near", a, est.near_full_10s),
                ("block", b, est.blocked_10s),
            ):
                if y is not None:
                    err[task] += weight * (p - y) ** 2
                    if task == "block":
                        rankings[name][p][0] += weight
                        rankings[name][p][1] += weight * y
    return {
        "n": n,
        "block_average_precision": {
            name: average_precision(hist) for name, hist in rankings.items()
        },
        "counts": dict(counts),
        **{
            mode: {
                k: v
                / (
                    counts["long"]
                    if k == "long_mae"
                    else counts[k]
                    if k in ("near", "block")
                    else n
                )
                for k, v in err.items()
            }
            for mode, err in errors.items()
        },
    }


def evaluate(targeted=False):
    ntrain = 12 if targeted else 28
    cases = range(49, 67) if targeted else range(49)
    train = {k: Counter() for k in CONFIGS}
    maps = []
    tests = []
    with ProcessPoolExecutor(5) as pool:
        for i, (meta, rows) in enumerate(pool.map(sample, cases)):
            maps.append(meta)
            if i < ntrain:
                for k in CONFIGS:
                    train[k].update(rows[k])
            else:
                tests.append(rows)
    results = []
    for k in CONFIGS:
        model = QueueModel()
        for item, n in train[k].items():
            model.learn(*item, n)
        if not targeted:
            path = Path("scenarios/estimates") / f"queue-{k[0]}-{k[1]}s.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(model.export()))
            model = QueueModel.from_rows(json.loads(path.read_text()))
        report = {"percent": k[0], "period_s": k[1]}
        for split, group in [("test", tests[:14]), ("stress", tests[14:])]:
            if not group:
                continue
            pooled = Counter()
            for row in group:
                pooled.update(row[k])
            report[split] = score(model, pooled)
            report[split + "_maps"] = [score(model, r[k]) for r in group]
            if not k[0] and report[split]["both"] != report[split]["loops"]:
                raise RuntimeError("Control mismatch")
        results.append(report)
    return {
        "train": maps[:ntrain],
        "test": maps[ntrain : ntrain + 14],
        "stress": maps[ntrain + 14 :],
        "results": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--targeted", action="store_true")
    args = parser.parse_args()
    report = evaluate(args.targeted)
    path = Path(
        "scenarios/queues-targeted.json" if args.targeted else "scenarios/queues.json"
    )
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(report, indent=2))
    print(report["results"][3]["test"])

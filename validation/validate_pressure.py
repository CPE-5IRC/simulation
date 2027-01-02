"""Paired experiments with speed probes and optional active guidance. See PRESSION.md."""

import json
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import libsumo as sim
import numpy as np

from tempo_simulator import generate
from tempo_simulator.control import actuated
from tempo_simulator.estimation import LoopHistory, RecentPhones
from tempo_simulator.matching import Matcher, roads
from tempo_simulator.mobile import MobileConfig, Transmitter
from tempo_simulator.simulator import Simulator
from validation.validate_arrivals import cycle
from validation.validate_cities import scenario

OUT = Path("scenarios/pressure")
TRAIN, TOTAL = 24, 42
DURATION, STEP = 480, 5
RATES = (10, 25, 50)
FLOW, SPEED = 60, 30


def config(i):
    seed = 5600 + 7 * (i // 6) + i % 6 + 1
    cfg = scenario(seed)
    cfg["city"].update(signalized_ratio=1, pedestrian_crossings=True)
    cfg["traffic"].update(
        duration_s=DURATION,
        vehicles_per_hour=(900, 2700, 5400)[(i % 6 + i // 6) % 3],
        pedestrians_per_hour=150,
        profile=("morning", "evening", "mixed")[i // 6 % 3],
        platoon_size=1 if (i // 6) % 2 else 3,
    )
    return cfg


class Probes:
    """Only the phone adapter sees its own plan at emission. No trip IDs in rows."""

    def __init__(self, seed, network):
        self.feed = Transmitter(MobileConfig(max(RATES), 10, seed, 5))
        self.matcher = Matcher(roads(network))
        self.latest = {}
        self.phones = [RecentPhones() for _ in RATES]

    def tick(self, t):
        packets = self.feed.tick(t)
        devices = {d.trip_id: (v, d.rank) for v, (d, _) in self.feed.active.items()}
        for p in packets:
            v, rank = devices[p.trip_id]
            match = self.matcher.match(p, t)
            # Optimistic navigation assumption: the app knows its current route index.
            i = sim.vehicle.getRouteIndex(v)
            plan = sim.vehicle.getRoute(v)[i + 1 : i + 4] if i >= 0 else ()
            self.latest[p.trip_id] = (t, rank, match, p.speed_mps, plan)
            for rate, phones in zip(RATES, self.phones, strict=True):
                if rank < rate:
                    phones.receive(p, match, t)
        self.latest = {k: v for k, v in self.latest.items() if t - v[0] < 10}

    def aggregate(self, t, limits):
        result = []
        for rate, phones in zip(RATES, self.phones, strict=True):
            speeds = defaultdict(list)
            intentions = defaultdict(Counter)
            for trip, (_, rank, match, speed, plan) in self.latest.items():
                if rank >= rate:
                    continue
                if match and match.edge in limits:
                    speeds[match.edge].append(speed / limits[match.edge])
                for edge in set(plan):
                    j = int(plan[0] != edge)
                    intentions[edge][j + 2] += 1
                    if int(trip, 16) % 2 == 0:
                        intentions[edge][j] += 1
            result.append((phones.features(t), speeds, intentions))
        return result


def mobile_features(edge, cohorts):
    for eta, speeds, counts in cohorts:
        ratios = speeds.get(edge, [])
        yield from eta.get(edge, (0, 0))
        yield len(ratios)
        yield sum(ratios) / len(ratios) if ratios else np.nan
        yield sum(v < 0.25 for v in ratios) / len(ratios) if ratios else np.nan
        yield from (counts[edge][j] for j in range(4))


def targets(truth):
    # Labels only: entries, vehicle-seconds and sum of normalized speeds.
    cumulative = np.asarray(truth, dtype=float).cumsum(axis=0)
    times = np.arange(30, len(truth) - FLOW, STEP)
    entries = (cumulative[times + FLOW] - cumulative[times])[:, :, 0]
    _, n, v = (cumulative[times + SPEED] - cumulative[times]).transpose(2, 0, 1)
    return entries.ravel(), n.ravel(), (v / np.maximum(n, 1)).ravel()


def observe(folder, seed, policy):
    probes = Probes(seed, folder / "city.net.xml")
    rows, truth, demand = [], [], []
    previous = defaultdict(set)
    with Simulator(folder, communication="both", drain=0) as city:
        f = city.reset(seed=seed)
        links = {
            a.edge: a
            for b, j in city.topology.items()
            for a in j.approaches
            if a.upstream in city.topology and a.upstream != b
        }
        limits = {e: sim.lane.getMaxSpeed(a.lanes[0]) for e, a in links.items()}
        histories = {e: LoopHistory() for e in links}
        while not f.done:
            t = f.time_s
            probes.tick(t)
            sample = 30 <= t < DURATION - FLOW and t % STEP == 0
            readings = {
                lane: r
                for obs in f.signals.values()
                for s, row in zip(obs.services, obs.readings, strict=True)
                for lane, r in zip(s.lanes, row, strict=True)
            }
            if sample:
                cohorts = probes.aggregate(t, limits)
                messages = {
                    (s.edge_id, s.kind): s.message
                    for slots in f.neighbors.values()
                    for s in slots
                }
            labels = []
            for e, a in links.items():
                h = histories[e]
                h.update([readings[l] for l in a.lanes])
                if sample:
                    up = messages[e, "release"]
                    down = messages[e, "downstream"]
                    rows.append(
                        (
                            a.length_m,
                            len(a.lanes),
                            limits[e],
                            *h.features(),
                            up["movement"] == "green",
                            up["movement"] == "yellow",
                            up["dedicated_exits_10s"],
                            up["shared_exits_10s"],
                            down["movement"] == "green",
                            down["movement"] == "yellow",
                            down["departures_10s"],
                            down["presence_10s"],
                            *mobile_features(e, cohorts),
                        )
                    )
                # Kept separate from policy and phone features, including non-users.
                vehicles = set(sim.edge.getLastStepVehicleIDs(e))
                labels.append(
                    (
                        len(vehicles - previous[e]),
                        len(vehicles),
                        sum(sim.vehicle.getSpeed(v) for v in sorted(vehicles))
                        / limits[e],
                    )
                )
                previous[e] = vehicles
            if sample:
                # Offline reference only. Never pass the full population to Probes.
                planned = Counter()
                for v in sim.vehicle.getIDList():
                    i = sim.vehicle.getRouteIndex(v)
                    if i >= 0:
                        planned.update(set(sim.vehicle.getRoute(v)[i + 1 : i + 4]))
                demand.extend(planned[e] for e in links)
            truth.append(labels)
            f = city.step(f, {k: policy(f.signals[k]) for k in f.required})
        stats = city.metrics()
        if stats["collisions"] or stats["teleports"]:
            raise RuntimeError(
                (seed, policy.__name__, stats["collisions"], stats["teleports"])
            )
    y, n, speed = targets(truth)
    assert len(rows) == len(y) > 0
    return {
        "x": np.asarray(rows, dtype="f"),
        "flow": y,
        "n": n,
        "speed": speed,
        "edges": list(links),
        "demand": demand,
    }


def collect(i):
    with TemporaryDirectory() as tmp:
        folder = Path(tmp) / "case"
        cfg = config(i)
        generate(cfg, folder)
        for j, policy in enumerate((actuated, cycle)):
            data = observe(folder, cfg["city"]["seed"], policy)
            np.savez(OUT / f"{i}-{j}.npz", **data)
        shapes = {r.edge: r.shape for r in roads(folder / "city.net.xml")}
        (OUT / f"{i}.json").write_text(
            json.dumps({e: shapes[e] for e in data["edges"]})
        )
    return i


def lag(values, steps, width):
    offset = steps // STEP * width
    result = np.full(values.shape, np.nan, dtype=float)
    result[offset:] = values[:-offset]
    return result


def load(start, end):
    rows = []
    for i in range(start, end):
        for j in range(2):
            with np.load(OUT / f"{i}-{j}.npz") as f:
                width = len(f["edges"])
                x = f["x"]
                speeds = x[:, [j + d for j in (17, 26, 35) for d in (2, 3, 4)]]
                rows.append(
                    {
                        **{k: f[k] for k in ("demand", "flow", "n", "speed")},
                        "x": np.column_stack(
                            (x, lag(speeds, 10, width), lag(speeds, 20, width))
                        ),
                        "current": lag(f["speed"], SPEED, width),
                        "current_n": lag(f["n"], SPEED, width),
                        "demand_change": f["demand"] - lag(f["demand"], 30, width),
                        "previous": lag(x, 30, width),
                        "case": np.full(len(f["flow"]), i),
                        "size": np.full(len(f["flow"]), len(f["edges"])),
                    }
                )
    return {k: np.concatenate([r[k] for r in rows]) for k in rows[0]}


def concentration(y, p, size):
    # Per snapshot, select the busiest fifth. Split the last place across ties.
    total = 0.0
    offset = 0
    while offset < len(y):
        n = int(size[offset])
        k = (n + 4) // 5
        scores = p[offset : offset + n]
        counts = y[offset : offset + n]
        cutoff = np.partition(scores, -k)[-k]
        above = scores > cutoff
        tied = scores == cutoff
        total += counts[above].sum() + counts[tied].mean() * (k - above.sum())
        offset += n
    return float(total / y.sum())


def columns(mode, rate):
    # geometry + both loop and neighbor observations are common to every model.
    cols = list(range(17))
    if mode == "base":
        return cols
    j = 17 + 9 * RATES.index(rate)
    if mode == "eta":
        return cols + [j, j + 1]
    if mode == "count":
        return cols + [j + 2]
    if mode in ("history", "history_count"):
        start = 44 + 3 * RATES.index(rate)
        return cols + [
            s + d
            for s in (j + 2, start, start + 9)
            for d in range(3 if mode == "history" else 1)
        ]
    if mode != "route":
        cols.extend((j + 2, j + 3, j + 4))
    if mode in ("route", "both", "all"):
        start = j + (7 if mode == "all" else 5)
        cols.extend((start, start + 1))
    return cols


def fit(job):
    from sklearn.ensemble import (
        HistGradientBoostingClassifier,
        HistGradientBoostingRegressor,
    )
    from sklearn.metrics import balanced_accuracy_score
    from threadpoolctl import threadpool_limits

    mode, rate = job
    cols = columns(mode, rate)
    train, test = load(0, TRAIN), load(TRAIN, TOTAL)
    result = {}
    predictions = {}
    params = {
        "max_iter": 55,
        "max_leaf_nodes": 15,
        "early_stopping": False,
        "random_state": 42,
    }
    with threadpool_limits(limits=1):
        for key in ("flow", "demand", "speed", "current", "demand_change"):
            if key == "demand_change" and mode.startswith("history"):
                continue
            is_speed = key in ("speed", "current")

            def inputs(d, key=key, is_speed=is_speed):
                if key == "demand_change":
                    valid = np.isfinite(d[key])
                    pair = np.column_stack(
                        [d[k][valid][:, cols] for k in ("x", "previous")]
                    )
                    return pair, d[key][valid], d["case"][valid]
                mask = (
                    d["current_n" if key == "current" else "n"] >= 15
                    if is_speed
                    else np.ones(len(d[key]), bool)
                )
                y = d[key][mask]
                return (
                    d["x"][mask][:, cols],
                    np.digitize(y, [0.3, 0.7]) if is_speed else y,
                    d["case"][mask],
                )

            a, b, _ = inputs(train)
            x, y, cases = inputs(test)
            if is_speed:
                model = HistGradientBoostingClassifier(**params).fit(a, b)
                p = model.predict_proba(x)
                loss = ((np.eye(3)[y] - p) ** 2).sum(axis=1)
                scores = {
                    "accuracy": float((p.argmax(1) == y).mean()),
                    "balanced": float(balanced_accuracy_score(y, p.argmax(1))),
                    "classes": np.bincount(y).tolist(),
                }
            elif key == "demand_change":
                model = HistGradientBoostingRegressor(
                    loss="absolute_error", **params
                ).fit(a, b)
                p = model.predict(x)
                loss = np.abs(p - y)
                scores = {"no_change_mae": float(np.abs(y).mean())}
                predictions[key] = model.predict(
                    np.column_stack([test[k][:, cols] for k in ("x", "previous")])
                )
                predictions[key][~np.isfinite(test[key])] = np.nan
            else:
                model = HistGradientBoostingRegressor(**params).fit(a, b)
                p = np.maximum(0, model.predict(x))
                predictions[key] = p
                loss = np.abs(p - y)
                scores = {
                    "mean": float(y.mean()),
                    "capture": concentration(y, p, test["size"]),
                    "ceiling": concentration(y, y, test["size"]),
                }
            result[key] = dict(
                train=len(b),
                test=len(y),
                loss=float(loss.mean()),
                maps=[float(loss[cases == i].mean()) for i in range(TRAIN, TOTAL)],
                **scores,
            )
    if mode == "both" and rate == 25:
        np.savez(OUT / "predictions.npz", **predictions)
    return f"{mode}-{rate}", result


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--reuse", action="store_true")
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True, parents=True)
    with ProcessPoolExecutor(6) as pool:
        if not args.reuse:
            for i in pool.map(collect, range(TOTAL)):
                print("Collected", i, flush=True)
        jobs = [("base", 0)] + [
            (m, r)
            for r in RATES
            for m in (
                "eta",
                "count",
                "speed",
                "route",
                "both",
                "all",
                "history",
                "history_count",
            )
        ]
        results = dict(pool.map(fit, jobs))
    (OUT / "results.json").write_text(json.dumps(results, indent=2))

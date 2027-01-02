"""Paired downstream saturation benchmark. See SATURATION.md."""

import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from tempo_simulator import generate
from tempo_simulator.control import actuated
from tempo_simulator.estimation import LoopHistory, RecentPhones
from tempo_simulator.matching import Matcher, roads
from tempo_simulator.mobile import MobileConfig, Transmitter
from tempo_simulator.queues import QueueModel, features, gps_feature, stopped_distances
from tempo_simulator.simulator import Simulator
from validation.validate_arrivals import RATES, cycle
from validation.validate_cities import scenario
from validation.validate_queues import connectors, label

OUT = Path("scenarios/saturation")
TRAIN, VAL, TOTAL = 24, 36, 54
H = 10
SECONDS = 480


def config(i):
    seed = 3500 + 7 * (i // 6) + 1 + i % 6
    cfg = scenario(seed)
    cfg["city"].update(signalized_ratio=1, pedestrian_crossings=True)
    cfg["traffic"].update(
        duration_s=SECONDS,
        vehicles_per_hour=(1800, 4200, 6600)[(i % 6 + i // 6) % 3],
        pedestrians_per_hour=150,
        profile="morning",
        platoon_size=1 if (i // 6) % 2 else 3,
    )
    return cfg


def future(events):
    # A full window strictly after each observation. Never pad the end.
    return np.lib.stride_tricks.sliding_window_view(events[1:], H, axis=0).any(axis=-1)


def observe(folder, seed, policy):
    network = folder / "city.net.xml"
    matcher = Matcher(roads(network))
    links = connectors(network)
    feeds = [(Transmitter(MobileConfig(r, 10, seed, 5)), RecentPhones()) for r in RATES]
    tables = []
    for r in (0, *RATES):
        path = Path("scenarios/estimates") / f"queue-{r}-{10 if r else 5}s.json"
        tables.append(QueueModel.from_rows(json.loads(path.read_text())))
    rows, near, blocked = [], [], []
    with Simulator(folder, communication="both", drain=0) as city:
        f = city.reset(seed=seed)
        roads_in = [
            (a, LoopHistory())
            for b, j in city.topology.items()
            for a in j.approaches
            if a.upstream in city.topology and a.upstream != b
        ]
        lengths = {lane: a.length_m for a, _ in roads_in for lane in a.lanes}
        while not f.done:
            t = f.time_s
            cache = {}
            gps = []
            for feed, phones in feeds:
                for p in feed.tick(t):
                    if p.trip_id not in cache:
                        cache[p.trip_id] = matcher.match(p, t)
                    phones.receive(p, cache[p.trip_id], t)
                gps.append(stopped_distances(phones, t))
            readings = {
                lane: r
                for obs in f.signals.values()
                for s, row in zip(obs.services, obs.readings, strict=True)
                for lane, r in zip(s.lanes, row, strict=True)
            }
            messages = {
                (s.edge_id, s.kind): s.message
                for slots in f.neighbors.values()
                for s in slots
            }
            full, stuck = [], []
            for a, hist in roads_in:
                hist.update([readings[l] for l in a.lanes])
                if t < 30:
                    continue
                edge = a.edge
                if t < SECONDS - H:
                    # At A: own release counters, then received downstream fields.
                    own = messages[edge, "release"]
                    down = messages[edge, "downstream"]
                    # Recompute only the optional scalar sent by B, for paired cohorts.
                    geo, loops = features(hist, a.length_m, len(a.lanes))
                    estimates = [tables[0].predict(geo, loops).fraction]
                    for table, dist in zip(tables[1:], gps, strict=True):
                        estimates.append(
                            table.predict(
                                geo, loops, gps_feature(dist.get(edge, 0), a.length_m)
                            ).fraction
                        )
                    rows.append(
                        (
                            a.length_m,
                            len(a.lanes),
                            own["movement"] == "green",
                            own["movement"] == "yellow",
                            own["dedicated_exits_10s"],
                            own["shared_exits_10s"],
                            down["movement"] == "green",
                            down["movement"] == "yellow",
                            down["departures_10s"],
                            down["presence_10s"],
                            *estimates,
                        )
                    )
                # SUMO truth for labels only.
                distance, block = label(a.lanes, lengths, links)
                full.append(distance >= 0.8 * a.length_m)
                stuck.append(block)
            if t >= 30:
                near.append(full)
                blocked.append(stuck)
            f = city.step(f, {k: policy(f.signals[k]) for k in f.required})
        stats = city.metrics()
        if stats["collisions"] or stats["teleports"]:
            raise RuntimeError(
                (seed, policy.__name__, stats["collisions"], stats["teleports"])
            )
    near = np.array(near)
    return {
        "x": np.asarray(rows, dtype="f"),
        "active": near[:-H].ravel(),
        "y": future(near).ravel(),
        "blocked": future(np.asarray(blocked)).ravel(),
        "starts": int((near[1:] & ~near[:-1]).sum()),
    }


def collect(i):
    with TemporaryDirectory() as tmp:
        folder = Path(tmp) / "case"
        cfg = config(i)
        generate(cfg, folder)
        for j, policy in enumerate((actuated, cycle)):
            data = observe(folder, cfg["city"]["seed"], policy)
            assert len(data["x"]) == len(data["y"]) > 0
            np.savez(OUT / f"{i}-{j}.npz", **data)
    return i


def load(start, end):
    rows = []
    starts = 0
    for i in range(start, end):
        for j in range(2):
            with np.load(OUT / f"{i}-{j}.npz") as f:
                rows.append(
                    (
                        f["x"],
                        f["y"],
                        f["active"],
                        f["blocked"],
                        np.full(len(f["y"]), 2 * i + j),
                    )
                )
                starts += int(f["starts"])
    return (*[np.concatenate(group) for group in zip(*rows, strict=True)], starts)


def metrics(y, p, threshold):
    from sklearn.metrics import average_precision_score

    hits = p >= threshold
    tp = int((hits & y).sum())
    return {
        "n": len(y),
        "positive": int(y.sum()),
        "alerts": int(hits.sum()),
        "true_alerts": tp,
        "precision": tp / int(hits.sum()) if hits.any() else None,
        "recall": tp / int(y.sum()) if y.any() else None,
        "ap": float(average_precision_score(y, p)) if y.any() else None,
        "brier": float(np.mean((p.astype(float) - y) ** 2)),
    }


def warnings_before_onset(active, alerts, groups):
    """Count once per onset preceded by H clear seconds with complete predictions."""
    leads = []
    for group in np.unique(groups):
        mask = groups == group
        shape = (SECONDS - 30 - H, -1)
        full = active[mask].reshape(shape)
        warned = alerts[mask].reshape(shape)
        # Time-major rows. An alert at the onset itself is too late.
        clear = ~np.lib.stride_tricks.sliding_window_view(full[:-1], H, axis=0).any(
            axis=-1
        )
        windows = np.lib.stride_tricks.sliding_window_view(warned[:-1], H, axis=0)
        for row in windows[clear & full[H:]]:
            leads.append(H - int(row.argmax()) if row.any() else 0)
    return {
        "eligible": len(leads),
        "warned": sum(t > 0 for t in leads),
        "at_least_5s": sum(t >= 5 for t in leads),
    }


def evaluate(name):
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.metrics import precision_recall_curve
    from threadpoolctl import threadpool_limits

    x, y, active, blocked, g, starts = load(VAL, TOTAL)
    if name == "presence":
        p = x[:, 9].astype(float)
        threshold = 0.8
    else:
        train, ty, *_ = load(0, TRAIN)
        val, vy, *_ = load(TRAIN, VAL)
        cols = list(range(6 if name == "local" else 10))
        if name.startswith("queue"):
            cols.append(10 + (0, *RATES).index(int(name[5:])))
        with threadpool_limits(limits=1):
            model = HistGradientBoostingClassifier(
                max_iter=70, max_leaf_nodes=15, early_stopping=False, random_state=42
            ).fit(train[:, cols], ty)
            precision, recall, thresholds = precision_recall_curve(
                vy, model.predict_proba(val[:, cols])[:, 1]
            )
            f1 = 2 * precision * recall / np.maximum(precision + recall, 1e-12)
            threshold = float(thresholds[np.argmax(f1[:-1])])
            p = model.predict_proba(x[:, cols])[:, 1]
    masks = {
        "all": np.ones(len(y), bool),
        "onset": ~active,
        "existing": active,
        "short": x[:, 0] < 50,
        "long": x[:, 0] >= 50,
        "actuated": g % 2 == 0,
        "cycle": g % 2 == 1,
    }
    result = {k: metrics(y[m], p[m], threshold) for k, m in masks.items() if m.any()}
    result["maps"] = [
        metrics(y[g // 2 == i], p[g // 2 == i], threshold) for i in range(VAL, TOTAL)
    ]
    result["blocking"] = metrics(blocked, p, threshold)
    result["lead"] = warnings_before_onset(active, p >= threshold, g)
    result["starts"] = starts
    result["threshold"] = threshold
    return name, result


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--reuse", action="store_true")
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True, parents=True)
    with ProcessPoolExecutor(7) as pool:
        if not args.reuse:
            for i in pool.map(collect, range(TOTAL)):
                print("Collected", i, flush=True)
        results = dict(
            pool.map(
                evaluate,
                [
                    "local",
                    "presence",
                    "downstream",
                    *[f"queue{r}" for r in (0, *RATES)],
                ],
            )
        )
    (OUT / "results.json").write_text(json.dumps(results, indent=2))
    for name, r in results.items():
        print(name, r["all"])

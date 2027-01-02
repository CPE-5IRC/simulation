"""Paired one-hop arrival experiment. Run via uv run --with scikit-learn -m validation.validate_arrivals."""

import os

for variable in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[variable] = "1"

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
from tempo_simulator.signals import KEEP
from tempo_simulator.simulator import Simulator
from validation.validate_cities import scenario
from validation.validate_estimation import truth

OUT = Path("scenarios/arrivals")
H = (5, 10, 15, 20, 30)
RATES = (10, 25, 50, 100)
DURATION = 360
CASES = 36
TRAIN = 24
# Order in observe(): LoopHistory (6), geometry and local state (5),
# upstream (4), then two RecentPhones counts per participation rate.
LOCAL = 11
GPS_START = LOCAL + 4
OCCUPIED = 4  # At least 8 of the last 10 seconds with upstream presence.


def config(i):
    if i == CASES:
        cfg = json.loads(Path("examples/incident.json").read_text())
        traffic = cfg["traffic"]
        del traffic["load"]
        traffic.update(duration_s=DURATION, vehicles_per_hour=4200)
        for event in traffic["incidents"]:
            event.update(begin_s=100, end_s=260)
        return cfg
    seed = 1400 + 7 * (i // 6) + 1 + i % 6
    cfg = scenario(seed)
    cfg["city"].update(signalized_ratio=1, pedestrian_crossings=True)
    level = (i % 6 + i // 6) % 3
    cfg["traffic"].update(
        duration_s=DURATION,
        vehicles_per_hour=(540, 1800, 4200)[level],
        pedestrians_per_hour=120,
        profile="morning",
        platoon_size=3 if i % 2 else 1,
    )
    return cfg


def cycle(obs):
    if obs.mode == "rest":
        return next((a for a in obs.legal if a >= 0), KEEP)
    if obs.mode == "green" and (obs.elapsed >= 18 or KEEP not in obs.legal):
        for offset in range(1, len(obs.services)):
            candidate = (obs.service + offset) % len(obs.services)
            if candidate in obs.legal:
                return candidate
    return KEEP if KEEP in obs.legal else obs.legal[0]


def labels(counts):
    end = len(counts) - max(H)
    return np.stack([counts[30 + h : end + h] > counts[30:end] for h in H], axis=-1)


def observe(folder, seed, policy):
    matcher = Matcher(roads(folder / "city.net.xml"))
    feeds = [(Transmitter(MobileConfig(r, 10, seed, 5)), RecentPhones()) for r in RATES]
    features, counts, blocked = [], [], []
    with Simulator(folder, communication="upstream", drain=0) as city:
        f = city.reset(seed=seed)
        links = [
            (k, a, LoopHistory())
            for k, j in city.topology.items()
            for a in j.approaches
            if a.upstream in city.topology and a.upstream != k
        ]
        assert links
        while not f.done:
            t = f.time_s
            cache = {}
            gps = []
            for feed, phones in feeds:
                for p in feed.tick(t):
                    if p.trip_id not in cache:
                        cache[p.trip_id] = matcher.match(p, t)
                    phones.receive(p, cache[p.trip_id], t)
                gps.append(phones.features(t))
            readings = {
                lane: r
                for obs in f.signals.values()
                for s, row in zip(obs.services, obs.readings, strict=True)
                for lane, r in zip(s.lanes, row, strict=True)
            }
            upstream = {
                slot.edge_id: slot.message
                for slots in f.neighbors.values()
                for slot in slots
            }
            totals = []
            for k, a, history in links:
                totals.append(history.update([readings[l] for l in a.lanes]))
                if 30 <= t < DURATION - max(H):
                    obs = f.signals[k]
                    active = (
                        obs.service is not None
                        and a.lanes[0] in obs.services[obs.service].lanes
                    )
                    msg = upstream[a.edge]
                    features.append(
                        (
                            *history.features(),
                            a.length_m,
                            len(a.lanes),
                            active and obs.mode == "green",
                            active and obs.mode == "yellow",
                            obs.elapsed,
                            msg["movement"] == "green",
                            msg["movement"] == "yellow",
                            msg["dedicated_exits_10s"],
                            msg["shared_exits_10s"],
                            *(n for g in gps for n in g.get(a.edge, (0, 0))),
                        )
                    )
                    # Privileged queue label only for stratified evaluation.
                    blocked.append(any(truth(l, a.length_m) for l in a.lanes))
            counts.append(totals)
            f = city.step(f, {k: policy(f.signals[k]) for k in f.required})
        stats = city.metrics()
        if stats["collisions"] or stats["teleports"]:
            raise RuntimeError(
                (seed, policy.__name__, stats["collisions"], stats["teleports"])
            )
    return (
        np.array(features, dtype="f"),
        labels(np.array(counts)).reshape(-1, len(H)),
        np.array(blocked),
    )


def collect(i):
    with TemporaryDirectory() as tmp:
        folder = Path(tmp) / "case"
        cfg = config(i)
        generate(cfg, folder)
        for j, policy in enumerate((actuated, cycle)):
            x, y, q = observe(folder, cfg["city"]["seed"], policy)
            assert len(x) == len(y) == len(q)
            np.savez(OUT / f"{i}-{j}.npz", x=x, y=y, q=q)
    return i


def load(start, end):
    rows = []
    for i in range(start, end):
        for j in range(2):
            with np.load(OUT / f"{i}-{j}.npz") as data:
                rows.append(
                    (
                        data["x"],
                        data["y"],
                        data["q"],
                        np.full(len(data["x"]), 2 * i + j),
                    )
                )
    return tuple(np.concatenate(group) for group in zip(*rows, strict=True))


def evaluate(h):
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    a, b, _, _ = load(0, TRAIN)
    x, y, q, group = load(TRAIN, CASES + 1)
    train = b[:, H.index(h)]
    test = y[:, H.index(h)]
    normal = group < CASES * 2
    busy = x[:, OCCUPIED].astype(bool)
    masks = {
        "test": normal,
        "queue": q & normal,
        "clear": ~q & normal,
        "busy": busy & normal,
        "busy_queue": busy & q & normal,
        "missed_queue": ~busy & q & normal,
        "incident": ~normal,
        "actuated": normal & (group % 2 == 0),
        "cycle": normal & (group % 2 == 1),
    }
    out = {}

    def score(name, p):
        loss = (test - p) ** 2
        out[name] = {k: float(loss[m].mean()) for k, m in masks.items()}
        out[name]["probabilities"] = {
            k: float(np.mean(p[m])) if np.ndim(p) else p for k, m in masks.items()
        }
        out[name]["maps"] = (
            np.bincount(group - normalize, weights=loss)
            / np.bincount(group - normalize)
        ).tolist()

    normalize = TRAIN * 2
    score("prior", float(train.mean()))
    for rate in (0, *RATES):
        for upstream in (False, True):
            cols = list(range(GPS_START if upstream else LOCAL))
            if rate:
                start = GPS_START + 2 * RATES.index(rate)
                cols.extend((start, start + 1))
            for name, model in [
                (
                    "logit",
                    make_pipeline(StandardScaler(), LogisticRegression(max_iter=250)),
                ),
                (
                    "boost",
                    HistGradientBoostingClassifier(
                        max_iter=45,
                        max_leaf_nodes=15,
                        early_stopping=False,
                        random_state=42,
                    ),
                ),
            ]:
                model.fit(a[:, cols], train)
                score(
                    f"{name}-{rate}-{int(upstream)}",
                    model.predict_proba(x[:, cols])[:, 1],
                )
    return {
        "horizon": h,
        "training": len(train),
        "groups": {k: [int(m.sum()), float(test[m].mean())] for k, m in masks.items()},
        "scores": out,
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--reuse",
        action="store_true",
        help="Reuse the 37 previously generated cases unchanged",
    )
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True, parents=True)
    with ProcessPoolExecutor(6) as pool:
        if not args.reuse:
            for i in pool.map(collect, range(CASES + 1)):
                print("Collected", i, flush=True)
        results = list(pool.map(evaluate, H))
    (OUT / "results.json").write_text(json.dumps(results, indent=2))
    for r in results:
        print(r["horizon"], {k: round(v["test"], 5) for k, v in r["scores"].items()})

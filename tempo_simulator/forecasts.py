"""Optional per-approach features for local policies. No SUMO calls here."""

import json
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from .estimation import EMPTY, Estimator, LoopHistory, RecentPhones
from .queues import QueueModel, features, gps_feature, stopped_distances


@dataclass(frozen=True)
class Forecasts:
    directory: Path
    arrivals: bool = True
    queues: bool = True


@dataclass(frozen=True)
class Approach:
    edge: str
    lanes: tuple[str, ...]
    length_m: float
    upstream: str


@dataclass(frozen=True)
class Forecast:
    edge: str
    arrival_10s: float | None
    queue_fraction: float | None


class Predictor:
    def __init__(self, options, mobile):
        self.phones = RecentPhones()
        self.histories = defaultdict(LoopHistory)
        self.use_gps = bool(mobile and mobile.percent)
        if self.use_gps and mobile.percent not in (10, 25, 50, 100):
            raise ValueError(
                "Forecasts require a fitted participation rate (0,10,25,50,100%)"
            )
        cohort = f"{mobile.percent:g}-{mobile.period_s}s" if self.use_gps else "0-5s"

        def load(label):
            path = Path(options.directory) / f"{label}-{cohort}.json"
            if not path.is_file():
                script = (
                    "validate_queues" if label == "queue" else "validate_estimation"
                )
                raise FileNotFoundError(
                    f"{path} missing. Run {script}.py for supported cohorts (0,10,25,50,100%)."
                )
            return json.loads(path.read_text())

        self.arrivals = (
            Estimator.from_rows(load("mobile")) if options.arrivals else None
        )
        self.queues = QueueModel.from_rows(load("queue")) if options.queues else None

    def begin_tick(self, t):
        self.moving = self.phones.features(t) if self.arrivals else {}
        self.stopped = stopped_distances(self.phones, t) if self.queues else {}

    def update(self, approach, sample, t):
        edge = approach.edge
        history = self.histories[edge]
        history.update([sample[l] for l in approach.lanes])
        arrival = queue = None
        if t >= 30:
            if self.arrivals:
                gps = self.moving.get(edge, EMPTY) if self.use_gps else None
                arrival = self.arrivals.predict(history.features(), gps).arrival_10s
            if self.queues:
                length = approach.length_m
                gps = (
                    gps_feature(self.stopped.get(edge, 0), length)
                    if self.use_gps
                    else None
                )
                queue = self.queues.predict(
                    *features(history, length, len(approach.lanes)), gps
                ).fraction
        return Forecast(edge, arrival, queue)

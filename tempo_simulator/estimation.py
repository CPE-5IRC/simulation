"""Causal, per-approach estimates. No access to simulator state or route labels."""

from collections import Counter, defaultdict, deque
from dataclasses import dataclass

from .sensors import UPSTREAM_M

HORIZON = 10
EMPTY = (0, 0)


class LoopHistory:
    """One instance per approach. Update at each simulated second."""

    def __init__(self):
        self.samples = deque(maxlen=31)

    def update(self, readings):
        entries = sum(r.entries for r in readings)
        exits = sum(r.exits for r in readings)
        up = any(r.upstream_present for r in readings)
        stop = any(r.stop_present for r in readings)
        self.samples.append((entries, exits, up, stop))
        return entries

    def features(self):
        history = self.samples
        entries, exits, up, stop = history[-1]
        earlier = history[max(0, len(history) - 11)]
        return (
            min(3, entries - earlier[0]),
            min(2, exits - earlier[1]),
            min(3, (entries - history[0][0]) // 3),
            int(up) + 2 * int(stop),
            sum(x[2] for x in list(history)[-10:]) >= 8,
            min(4, max(0, entries - exits)),
        )


class RecentPhones:
    """Keep the latest received observation per trip, including abstentions."""

    def __init__(self):
        self.latest = {}

    def receive(self, packet, match, now):
        if (
            not packet.measured_s
            <= packet.received_s
            <= now
            <= packet.measured_s + HORIZON
        ):
            return
        prev = self.latest.get(packet.trip_id)
        if prev and (prev[0].measured_s, prev[0].sequence) >= (
            packet.measured_s,
            packet.sequence,
        ):
            return
        self.latest[packet.trip_id] = (packet, match)

    def recent(self, now):
        for trip, (p, m) in list(self.latest.items()):
            age = now - p.measured_s
            if age > HORIZON:
                del self.latest[trip]
                continue
            if m and m.signal and p.received_s <= now:
                yield p, m, age

    def features(self, now):
        result = defaultdict(lambda: [0, 0])
        for p, m, age in self.recent(now):
            if m.remaining_m <= UPSTREAM_M:
                continue
            if p.speed_mps < 0.5:
                result[m.edge][1] += 1
            elif 0 < (m.remaining_m - UPSTREAM_M) / p.speed_mps - age <= HORIZON:
                result[m.edge][0] += 1
        return {k: (min(2, v[0]), min(2, v[1])) for k, v in result.items()}


@dataclass(frozen=True)
class Estimate:
    arrival_10s: float
    queue_beyond_20m: float


class Estimator:
    """Empirical event frequencies with shrinkage towards a less specific group."""

    def __init__(self):
        self.table = defaultdict(Counter)

    def learn(self, loops, gps, arrival, queue, n=1):
        for key in ((), ("loops", *loops), ("gps", *gps), ("both", *loops, *gps)):
            self.table[key][arrival, queue] += n

    def export(self):
        # Store only joint counts. Marginal tables are reconstructed by learn.
        return [
            [list(key[1:-2]), list(key[-2:]), a, q, n]
            for key, counts in self.table.items()
            if key and key[0] == "both"
            for (a, q), n in counts.items()
        ]

    @classmethod
    def from_rows(cls, rows):
        model = cls()
        for row in rows:
            model.learn(*row)
        return model

    def predict(self, loops=None, gps=None):
        def rate(key, prior, weight):
            counts = self.table.get(key, {})
            if not counts:
                return prior
            denom = sum(counts.values()) + weight
            return tuple(
                (
                    sum(n for labels, n in counts.items() if labels[i])
                    + prior[i] * weight
                )
                / denom
                for i in (0, 1)
            )

        if not self.table:
            raise ValueError("Fit the estimator first")
        base = rate((), (0, 0), 0)
        if loops is not None:
            base = rate(("loops", *loops), base, 10)
        if gps is not None:
            key = ("gps", *gps) if loops is None else ("both", *loops, *gps)
            parent = () if loops is None else ("loops", *loops)
            # If every example in this group has the same GPS state, it
            # carries no additional evidence. Do not smooth the same data twice.
            if self.table.get(key) != self.table.get(parent):
                base = rate(key, base, 20)
        return Estimate(*base)

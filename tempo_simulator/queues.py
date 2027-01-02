"""Predict the longest stopped queue on an approach from local signals only."""

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass

DISTANCES = (20, 50, 100)


def stopped_distances(phones, now):
    result = {}
    for packet, match, _ in phones.recent(now):
        if packet.speed_mps < 0.5:
            result[match.edge] = max(result.get(match.edge, 0), match.remaining_m)
    return result


def features(history, length, lanes):
    """Same static geometry for every sensor configuration."""
    up = sum(s[2] for s in history.samples)
    stop = sum(s[3] for s in history.samples)
    entries, exits, present, at_line = history.samples[-1]
    geometry = (bisect_left((80, 150, 220), length), min(2, lanes))
    loops = (
        int(present) + 2 * int(at_line),
        bisect_left((0, 5, 20), up),
        bisect_left((0, 10, 25), stop),
        min(3, max(0, entries - exits)),
    )
    return geometry, loops


def gps_feature(distance, length):
    if not distance:
        return 0
    return 1 + bisect_left(DISTANCES, distance) + 4 * int(distance >= 0.7 * length)


@dataclass(frozen=True)
class QueueEstimate:
    bands: tuple
    fraction: float
    near_full_10s: float
    blocked_10s: float


class QueueModel:
    """Smoothed frequencies. Unknown combinations fall back to loop observations."""

    def __init__(self):
        self.table = defaultdict(lambda: [0.0] * 10)

    def learn(self, geo, loops, gps, band, percent, near, blocked, n):
        # Exclude roads without an upstream junction and already active events
        # from risk training. They still contribute to queue length estimation.
        for key in [
            (),
            ("road", geo),
            ("loops", geo, loops),
            ("gps", geo, gps),
            ("both", geo, loops, gps),
        ]:
            a = self.table[key]
            a[0] += n
            a[1 + band] += n
            a[5] += percent * n / 100
            for i, y in [(6, near), (8, blocked)]:
                if y is not None:
                    a[i] += n
                    a[i + 1] += n * y

    def export(self):
        return list(self.table.items())

    @classmethod
    def from_rows(cls, rows):
        model = cls()
        for key, values in rows:
            model.table[tuple(tuple(x) if isinstance(x, list) else x for x in key)] = (
                values
            )
        return model

    def predict(self, geo, loops=None, gps=None):
        def blend(key, prev, weight):
            a = self.table.get(key)
            if not a:
                return prev
            if prev is not None and a[0] == prev[1]:
                return prev
            values = []
            for j, i in enumerate((1, 2, 3, 4, 5, 7, 9)):
                size = a[0 if i <= 5 else i - 1]
                prior = prev[0][j] if prev else 0
                values.append(
                    (a[i] + weight * prior) / (size + weight) if size else prior
                )
            return values, a[0]

        if not self.table:
            raise ValueError("No training data")
        state = blend(("road", geo), blend((), None, 0), 30)
        if loops is not None:
            state = blend(("loops", geo, loops), state, 15)
        if gps is not None:
            key = ("gps", geo, gps) if loops is None else ("both", geo, loops, gps)
            state = blend(key, state, 20)
        values = state[0]
        return QueueEstimate(tuple(values[:4]), *values[4:])

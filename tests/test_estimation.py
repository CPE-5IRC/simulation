import json
from dataclasses import replace

import pytest

from tempo_simulator.estimation import EMPTY, Estimator, LoopHistory, RecentPhones
from tempo_simulator.matching import Match
from tempo_simulator.mobile import Position
from tempo_simulator.sensors import LaneReading
from validation.validate_estimation import backed_up, scores


def test_queue_requires_stopped_connected_vehicles():
    assert backed_up([(1, 0), (7, 0), (13, 0), (19, 0), (25, 0)])
    assert not backed_up([(1, 0), (7, 0), (13, 0), (20, 0)])
    assert not backed_up([(1, 0), (7, 0), (13, 1), (19, 0), (25, 0)])
    assert not backed_up([(1, 0), (7, 0), (24, 0)])
    assert not backed_up([(25, 0)])


def test_latest_fix_only_and_expiry():
    phones = RecentPhones()
    packet = Position("x", 1, 10, 11, 0, 0, 5, 10, 90)
    road = Match("a", "j", True, 140, "medium")
    phones.receive(packet, road, 10)
    assert not phones.latest
    phones.receive(packet, road, 11)
    assert not phones.features(11)
    assert phones.features(12) == {"a": (1, 0)}
    newer = replace(packet, sequence=2, measured_s=15, received_s=15, speed_mps=0)
    phones.receive(newer, road, 15)
    phones.receive(packet, road, 16)
    assert phones.features(16) == {"a": (0, 1)}
    assert not phones.features(26)
    phones.receive(newer, road, 26)
    assert not phones.latest


def test_loop_balance_and_recent_counts():
    history = LoopHistory()
    for t in range(31):
        history.update(
            [LaneReading(t > 22, False, int(t >= 3) + int(t >= 25), int(t >= 28), None)]
        )
    assert history.features() == (1, 1, 0, 1, True, 1)


def test_no_information_gain_without_phones():
    rows = {((1,), EMPTY, True, False): 5, ((0,), EMPTY, False, True): 40}
    model = Estimator()
    with pytest.raises(ValueError):
        model.predict()
    for k, n in rows.items():
        model.learn(*k, n)
    restored = Estimator.from_rows(json.loads(json.dumps(model.export())))
    s = scores(restored, rows)
    for task in ("queue", "arrival"):
        assert s["prior_" + task] == s["gps_" + task]
        assert s["loops_" + task] == s["both_" + task]
    assert restored.predict((1,), EMPTY) == model.predict((1,))
    assert restored.predict((1,), (2, 0)) == model.predict((1,))


def test_distinct_outputs():
    model = Estimator()
    model.learn((1,), EMPTY, False, True, 50)
    model.learn((1,), (1, 0), True, False, 50)
    estimate = model.predict((1,), (1, 0))
    assert 0 < estimate.queue_beyond_20m < 0.5 < estimate.arrival_10s < 1

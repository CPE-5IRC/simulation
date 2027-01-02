from types import SimpleNamespace

import pytest

from tempo_simulator.queues import QueueModel, gps_feature
from validation import validate_queues
from validation.validate_queues import average_precision, extent, label


def test_extent_ends_at_first_gap_or_moving_vehicle():
    assert extent([]) == 0
    assert extent([(31, 0, 4)]) == 0
    stopped = [(2, 0, 4), (9, 0, 4), (17, 0.2, 4)]
    assert extent(stopped + [(23, 1, 4)]) == 21
    assert extent(stopped + [(28, 0, 4)]) == 21


def test_blockage_must_be_on_the_matching_connector(monkeypatch):
    cars = {"a": [19, 13, 7, 1], "b": [], "to_a": [], "to_b": [42]}
    vehicle = SimpleNamespace(
        getLanePosition=lambda v: 25 - v,
        getLength=lambda v: 4,
        getSpeed=lambda v: 0,
        getWaitingTime=lambda v: v,
    )
    fake = SimpleNamespace(
        lane=SimpleNamespace(getLastStepVehicleIDs=cars.get), vehicle=vehicle
    )
    monkeypatch.setattr(validate_queues, "sim", fake)
    args = (["a", "b"], {"a": 25, "b": 25}, {"a": ["to_a"], "b": ["to_b"]})
    assert label(*args) == (23, False)
    cars["to_a"] = [2]
    assert label(*args) == (23, False)
    cars["to_a"] = [3]
    assert label(*args) == (23, True)


def test_missing_or_unseen_mobile_observations_do_not_create_empty_roads():
    geo = (1, 1)
    loops = (1, 1, 1, 1)
    model = QueueModel()
    model.learn(geo, loops, 0, 2, 60, True, None, 10)
    model.learn(geo, loops, 0, 3, 95, None, True, 10)
    prior = model.predict(geo, loops)
    assert model.predict(geo, loops, 0) == model.predict(geo, loops, 8) == prior
    assert prior.bands == (0, 0, 0.5, 0.5)
    assert prior.fraction == pytest.approx(0.775)
    assert prior.near_full_10s == prior.blocked_10s == 1
    assert gps_feature(0, 100) == 0
    assert gps_feature(75, 100) != gps_feature(75, 200)


def test_precision_includes_ties_and_no_positives():
    assert average_precision({0.3: [10, 0]}) is None
    assert average_precision({0.8: [5, 2], 0.2: [5, 0]}) == pytest.approx(0.4)

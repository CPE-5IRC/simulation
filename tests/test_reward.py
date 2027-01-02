import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from tempo_simulator import generate
from tempo_simulator.control import actuated
from tempo_simulator.mobile import MobileConfig
from tempo_simulator.reward import RewardConfig, TeamReward
from tempo_simulator.simulator import Simulator


def tracker(xml, **kwargs):
    reward = TeamReward(RewardConfig(**kwargs))
    reward.start(ET.fromstring("<routes>" + xml + "</routes>"))
    return reward


def test_scheduled_wait_and_last_second_arrival():
    team = tracker('<vehicle id="a" depart="0"/><vehicle id="b" depart="119"/>')
    for t in range(119):
        step = team.advance(t, (), (), (), ())
        assert step.value == pytest.approx(-1 - (t + 1) / 60)
    # No insertion yet: a has accumulated 120s, b only one.
    assert team.advance(119, (), (), (), ()).value == pytest.approx(-4 - 1 / 60)
    assert team.advance(120, {"b"}, (), (), ()).value == -3
    assert team.advance(121, {"a"}, (), (), ()).value == 0
    assert team.report()["vehicles"]["wait_s"] == 122
    assert not team.report()["truncated"]


def test_equal_total_wait_costs_more_if_concentrated():
    xml = '<person id="p" depart="0"/><vehicle id="v" depart="0"/>'

    def score(split, weight):
        team = tracker(xml, wait_weight=weight)
        for t in range(60):
            car_moves = split and t >= 30
            team.advance(
                t, (), {"v"} if car_moves else (), (), () if car_moves else {"p"}
            )
        return team.report()

    assert score(True, 0)["return"] == score(False, 0)["return"] == -120
    assert score(True, 1)["return"] > score(False, 1)["return"]
    assert score(True, 1)["truncated"]


def test_moving_does_not_reset_wait_and_pedestrians_count_equally():
    team = tracker('<person id="p" depart="0"/><vehicle id="v" depart="0"/>')
    team.advance(0, (), (), (), ())
    assert team.advance(1, (), {"v"}, (), {"p"}).value == -2
    step = team.advance(2, (), (), (), ())
    assert step.vehicle_extra == step.pedestrian_extra == pytest.approx(2 / 60)
    with pytest.raises(ValueError):
        team.advance(2, (), (), (), ())


def test_optional_reward_no_leakage_and_reproducibility(tmp_path):
    cfg = json.loads(Path("examples/isolated.json").read_text())
    cfg["traffic"].update(
        duration_s=120, vehicles_per_hour=3600, pedestrians_per_hour=360
    )
    folder = tmp_path / "case"
    generate(cfg, folder)

    def play(city):
        frame = city.reset(seed=9)
        assert city.last_reward is None
        values = []
        while not frame.done:
            assert "reward" not in frame.as_message()
            frame = city.step(
                frame, {k: actuated(frame.signals[k]) for k in frame.required}
            )
            if city.reward_config:
                assert city.last_reward.time_s == frame.time_s
                values.append(city.last_reward.value)
        return values, city.metrics()

    with Simulator(folder, drain=0, reward=RewardConfig()) as city:
        values, stats = play(city)
        assert play(city) == (values, stats)
        report = stats["reward"]
        assert sum(values) == pytest.approx(report["return"])
        assert report["vehicles"]["system_s"] == stats["vehicle_seconds"]
        assert report["truncated"] and report["pedestrians"]["requested"] > 0
    with Simulator(
        folder, drain=0, mobile=MobileConfig(100), reward=RewardConfig()
    ) as city:
        assert play(city)[0] == values
    with Simulator(folder, drain=0) as city:
        assert play(city) == ([], {k: v for k, v in stats.items() if k != "reward"})


@pytest.mark.parametrize(
    "kwargs",
    [{"wait_weight": -1}, {"wait_weight": float("nan")}, {"cap_s": 0}, {"ramp_s": 0}],
)
def test_bad_config(kwargs):
    with pytest.raises(ValueError):
        RewardConfig(**kwargs)


def test_vehicle_wait_threshold_in_kmh():
    config = RewardConfig()
    assert not config.vehicle_moving(0)
    assert not config.vehicle_moving(5 / 3.6)
    assert config.vehicle_moving(5.01 / 3.6)
    assert RewardConfig(vehicle_wait_kmh=3).vehicle_moving(4 / 3.6)
    for speed in (-1, float("inf"), float("nan"), True):
        with pytest.raises(ValueError):
            RewardConfig(vehicle_wait_kmh=speed)

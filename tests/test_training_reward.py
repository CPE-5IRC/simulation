from types import SimpleNamespace

from bridge.training_bridge import overdue_calls, training_reward
from tempo_simulator.reward import Reward


def test_overdue_calls_count_only_active_crossing_services():
    walk = SimpleNamespace(crossings=("a", "b"))
    car = SimpleNamespace(crossings=())
    obs = SimpleNamespace(
        services=(walk, walk, walk, car),
        pending=(True, True, False, True),
        waiting=(30, 29, 60, 90),
    )
    assert overdue_calls(obs, 30) == 1
    assert overdue_calls(obs, 31) == 0


def test_training_costs_preserve_reference():
    r = Reward(1, 5, 2, 1.5, 0.5)
    assert training_reward(r, "standard") == -9
    assert training_reward(r, "pedestrian") == -14
    assert training_reward(r, "long_wait") == -13
    assert r.value == -9

from dataclasses import replace

import pytest

from tempo_simulator.forecasts import Approach, Forecast
from tempo_simulator.neighbors import Exchange
from tempo_simulator.sensors import LaneReading
from tempo_simulator.signals import Movement, Observation, Service
from tempo_simulator.simulator import Junction

A = Junction(
    (Approach("entry", ("x", "y"), 75, "outside"),),
    (Service("GggG", ("x", "y"), (), 6, 2),),
    movements=(
        Movement("x", "L", 0),
        Movement("x", "L", 1),
        Movement("y", "L", 2),
        Movement("y", "outside", 3),
    ),
)
B = Junction(
    (Approach("L", ("u", "v"), 75, "A"),),
    (Service("GG", ("u", "v"), (), 6, 2),),
    movements=(Movement("u", "exit", 0), Movement("v", "exit", 1)),
)
CITY = {"A": A, "B": B}


def observations(t):
    def obs(j, mode, n, m):
        row = tuple(LaneReading(t % 2 == 0, False, 0, x, None) for x in (n, m))
        return Observation(mode, 0, 1, (), (), (), (), (), 0, j.services, (row,), t)

    return {
        "B": replace(obs(B, "clearance", t, 0), forecasts=(Forecast("L", 0.9, 0.3),)),
        "A": obs(A, "yellow", 2 * t, 3 * t),
    }


def test_directions_and_window():
    exchange = Exchange(CITY)
    boxes = exchange.tick(0, observations(0))
    assert not any(boxes["B"][0].mask.values())
    for t in range(1, 13):
        boxes = exchange.tick(t, observations(t))
        (feed,) = boxes["B"]
        (drain,) = boxes["A"]
        assert feed.message["movement"] == "yellow"
        assert feed.message["dedicated_exits_10s"] == 2 * min(t, 10)
        assert feed.message["shared_exits_10s"] == 3 * min(t, 10)
        assert drain.message["departures_10s"] == min(t, 10)
        assert drain.message["movement"] == "red"
        assert drain.message["queue_fraction"] == 0.3
        assert drain.message["presence_10s"] == (t // 2 / t if t < 10 else 0.5)
        assert "arrival_10s" not in drain.message
    with pytest.raises(TypeError):
        feed.message["movement"] = "green"
    samples = observations(13)
    samples["A"] = replace(samples["A"], readings=(samples["A"].readings[0][:1],))
    (feed,) = exchange.tick(13, samples)["B"]
    assert feed.mask == {"dedicated_exits_10s": True, "shared_exits_10s": False}


def test_delivery():
    ex = Exchange(CITY, "upstream")
    ((src, msg),) = ex.produce(0, observations(0))
    assert not ex.inboxes()["A"]
    assert not ex.receive("B", msg)
    for invalid in [
        {"gps": 1},
        {"edge_id": "other"},
        {"measured_s": 1},
        {"episode_id": "other"},
        {"shared_exits_10s": -1},
    ]:
        assert not ex.receive(src, msg | invalid)
    assert ex.receive(src, msg)
    assert not ex.receive(src, msg)
    for t in range(1, 4):
        ((src, new),) = ex.produce(t, observations(t))
        (slot,) = ex.inboxes()["B"]
        assert slot.present == (t <= 2)
        assert slot.age_s == (t if t <= 2 else None)
    assert ex.receive(src, new)
    assert not ex.receive(src, new | {"measured_s": 2})
    assert ex.inboxes()["B"][0].present
    assert not ex.receive(src, new | {"movement": "red"})
    assert not ex.inboxes()["B"][0].present
    assert not ex.receive(src, new)


def test_order_and_modes():
    first = Exchange(CITY)
    second = Exchange(dict(reversed(CITY.items())))
    second.episode_id = first.episode_id
    signals = observations(0)
    assert first.tick(0, signals) == second.tick(0, dict(reversed(signals.items())))
    boxes = Exchange(CITY, "downstream").tick(0, signals)
    assert not boxes["B"] and len(boxes["A"]) == 1
    assert Exchange({"B": B}).tick(0, signals) == {"B": ()}


def test_missing_external_movement_disables_release(caplog):
    city = {"A": replace(A, movements=A.movements[:-1]), "B": B}
    boxes = Exchange(city).tick(0, observations(0))
    assert not boxes["B"] and len(boxes["A"]) == 1
    assert "Incomplete movement mapping" in caplog.text

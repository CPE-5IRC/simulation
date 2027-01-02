import json
from pathlib import Path

import pytest

from tempo_simulator import generate
from tempo_simulator.control import actuated, run
from tempo_simulator.estimation import Estimator
from tempo_simulator.forecasts import Forecasts
from tempo_simulator.mobile import MobileConfig
from tempo_simulator.queues import QueueModel
from tempo_simulator.replay import replay
from tempo_simulator.signals import KEEP
from tempo_simulator.simulator import Simulator


@pytest.fixture
def folder(tmp_path):
    cfg = json.loads(Path("examples/corridor.json").read_text())
    cfg["traffic"].update(duration_s=120, vehicles_per_hour=600)
    cfg["city"].update(signalized_ratio=1)
    output = tmp_path / "case"
    generate(cfg, output)
    return output


def decide(frame):
    return {k: actuated(frame.signals[k]) for k in frame.required}


def test_internal_vehicles_keep_their_lane(folder):
    from tempo_simulator.simulator import sim

    with Simulator(folder) as city:
        city.reset(seed=9)
        lanes = [
            lane
            for lane in sim.lane.getIDList()
            if "passenger" not in sim.lane.getDisallowed(lane)
        ]
        internal = [lane for lane in lanes if lane.startswith(":")]
        assert internal
        for direction in (-1, 1):
            assert all(
                not sim.lane.getChangePermissions(lane, direction) for lane in internal
            )
            assert any(
                "passenger" in sim.lane.getChangePermissions(lane, direction)
                for lane in lanes
                if not lane.startswith(":")
            )


def test_long_clearance_reported_once_per_episode_of_blockage():
    from tempo_simulator.simulator import CLEARANCE_ALERT_S, clearance_alert

    events = []
    for start in (12, 180):
        for extra in range(1, CLEARANCE_ALERT_S + 21):
            clearance_alert(events, "n", start + extra - 1, extra, [":n_1"], [])
    assert events == [
        {
            "signal": "n",
            "start_s": t,
            "detected_s": t + CLEARANCE_ALERT_S,
            "lanes": [":n_1"],
            "crossings": [],
        }
        for t in (12, 180)
    ]


def test_emissions_do_not_change_control(folder):
    from tempo_simulator.reward import RewardConfig

    results = []
    for enabled in (False, True):
        with Simulator(folder, reward=RewardConfig(), emissions=enabled) as city:
            f = city.reset(seed=9)
            if enabled:
                city.audit_crossings()
            while not f.done:
                f = city.step(f, decide(f))
            results.append(city.metrics())
    base, measured = results
    assert "emissions" not in base
    assert base["reward"] == measured["reward"]
    assert "walk_audit" not in base
    records = measured["walk_audit"].values()
    assert all(0 <= locked <= wait for wait, locked, _ in records)
    assert (
        sum(wait for wait, _, _ in records) == base["reward"]["pedestrians"]["wait_s"]
    )
    e = measured["emissions"]
    assert e["vehicles"] == base["arrived"] > 0
    assert e["unfinished"] == 0
    assert e["co2_g"] > 0
    assert e["g_per_vehicle"] == pytest.approx(e["co2_g"] / e["vehicles"])
    assert e["g_per_km"] == pytest.approx(e["co2_g"] / e["km"])


def test_neighbor_exchange_preserves_local_control(folder):
    with Simulator(folder, communication="both") as city:
        f = city.reset(seed=9)
        first = next(iter(f.neighbors.values()))[0].message["episode_id"]
        f = city.reset(seed=9)
        assert next(iter(f.neighbors.values()))[0].message["episode_id"] != first
        while not f.done:
            assert sum(map(len, f.neighbors.values())) == 20
            assert all(
                slot.age_s == 0 for slots in f.neighbors.values() for slot in slots
            )
            assert "neighbors" not in f.as_message()
            f = city.step(f, decide(f))
        assert not f.neighbors
        result = city.metrics()
    with Simulator(folder) as city:
        f = city.reset(seed=9)
        while not f.done:
            assert not f.neighbors
            f = city.step(f, decide(f))
        assert city.metrics() == result


def test_atomic_batch_stale_frame_and_reset(folder):
    with Simulator(folder) as city:
        with pytest.raises(RuntimeError):
            city.observe()
        f = city.reset(seed=9)
        assert f.time_s == 0 and f.heartbeat
        assert len(city.topology) == len(f.required) == 6
        assert len(json.loads(json.dumps(city.topology_message()))["junctions"]) == 6
        assert all(j.approaches for j in city.topology.values())
        with pytest.raises(RuntimeError):
            Simulator(folder).reset()
        with pytest.raises(TypeError):
            f.signals["bogus"] = None
        batch = decide(f)
        for invalid in [
            {},
            dict(batch, other=0),
            {**batch, f.required[-1]: True},
            {**batch, f.required[-1]: 999},
        ]:
            with pytest.raises(ValueError):
                city.step(f, invalid)
            assert city.observe() is f
        next_frame = city.step(f, batch)
        assert next_frame.time_s == 1 and not next_frame.heartbeat
        with pytest.raises(ValueError):
            city.step(f, batch)
        assert city.reset(seed=9) == f
        with pytest.raises(ValueError):
            city.step(f, batch)
        with pytest.raises(RuntimeError):
            city.metrics()


def test_step_reproducibility_and_replay(folder):
    with Simulator(folder, save=True) as city:
        for _ in range(2):
            f = city.reset(seed=7)
            while not f.done:
                assert all(ob.time_s == f.time_s for ob in f.signals.values())
                assert f.required == tuple(
                    k for k, v in f.signals.items() if len(v.legal) > 1
                )
                f = city.step(f, decide(f))
            assert city.metrics()["duration_s"] == f.time_s
            with pytest.raises(ValueError):
                city.step(f, {})
            if not _:
                baseline = city.metrics()
            else:
                assert city.metrics() == baseline
    replay(folder, gui=False)


@pytest.mark.parametrize(
    "arrivals,queues", [(True, False), (False, True), (True, True)]
)
def test_forecast_selection(folder, arrivals, queues):
    estimator = Estimator()
    estimator.learn((0,), (0, 0), True, False, 3)
    queue = QueueModel()
    queue.learn((1, 1), (0,), 0, 2, 60, None, None, 3)
    if arrivals:
        (folder / "mobile-25-5s.json").write_text(json.dumps(estimator.export()))
    if queues:
        (folder / "queue-25-5s.json").write_text(json.dumps(queue.export()))
    with Simulator(
        folder,
        mobile=MobileConfig(25, 5, 0, 5),
        forecasts=Forecasts(folder, arrivals, queues),
    ) as city:
        f = city.reset()
        for t in range(31):
            payload = json.loads(json.dumps(f.as_message()))
            assert payload["heartbeat"] == (t % 5 == 0)
            for k, obs in f.signals.items():
                assert len(obs.forecasts) == len(city.topology[k].approaches)
                for x in obs.forecasts:
                    assert x.arrival_10s == (1 if arrivals and t >= 30 else None)
                    assert x.queue_fraction == (
                        pytest.approx(0.6) if queues and t >= 30 else None
                    )
            f = city.step(f, decide(f))


def test_failure_releases_session(folder):
    def forbidden(obs):
        return 999 if KEEP in obs.legal else KEEP

    with pytest.raises(ValueError):
        run(folder, forbidden)
    assert run(folder)["arrived"] > 0

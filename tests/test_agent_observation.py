import json
from dataclasses import asdict, replace
from pathlib import Path

import pytest

from tempo_simulator import generate
from tempo_simulator.agent_observation import LocalView
from tempo_simulator.control import actuated
from tempo_simulator.forecasts import Forecast
from tempo_simulator.neighbors import Received
from tempo_simulator.simulator import Simulator


@pytest.fixture
def folder(tmp_path):
    cfg = json.loads(Path("examples/corridor.json").read_text())
    cfg["city"].update(signalized_ratio=1, pedestrian_crossings=True)
    cfg["traffic"].update(
        duration_s=120, vehicles_per_hour=1800, pedestrians_per_hour=120
    )
    output = tmp_path / "case"
    generate(cfg, output)
    return output


def test_local_view_ticks_and_mask(folder):
    with Simulator(folder, communication="both", drain=0) as city:
        f = city.reset(seed=42)
        views = {
            k: LocalView(j, upstream=True, downstream=True)
            for k, j in city.topology.items()
        }
        snapshots = []
        seen = set()
        while not f.done:
            snapshots.append(f)
            for k, obs in f.signals.items():
                view = views[k]
                row = view.update(obs, f.neighbors[k])
                seen.add(row.mode)
                assert {
                    a
                    for a, allowed in zip(view.actions, row.action_mask, strict=True)
                    if allowed
                } == set(obs.legal)
                assert row.window_s == min(10, f.time_s)
                assert row.neighbors and all(n.age_s == 0 for n in row.neighbors)
                assert not row.queues and not row.arrivals
                assert any(s.crossings for s in row.services)
                if obs.mode == "green":
                    assert row.services[obs.service].since_green_s == 0
                past = snapshots[max(0, f.time_s - 10)].signals[k]
                old = [r for group in past.readings for r in group]
                now = [r for group in obs.readings for r in group]
                for lane, before, after in zip(row.lanes, old, now, strict=True):
                    assert lane.exits_10s == (
                        after.exits - before.exits if f.time_s else None
                    )
                    assert lane.entries_10s == (
                        after.entries - before.entries if f.time_s else None
                    )
                    assert bool(lane.outgoing)
                    assert (len(lane.outgoing) == 1) == (after.only_exit is not None)
                    if f.time_s:
                        assert 0 <= lane.presence_10s <= 1
                    else:
                        assert lane.presence_10s is None
            f = city.step(f, {k: actuated(f.signals[k]) for k in f.required})
        assert seen == {"rest", "green", "yellow", "clearance"}
        k = next(iter(views))
        initial = city.reset(seed=42).signals[k]
        with pytest.raises(ValueError):
            views[k].update(initial)
        assert all(
            s.since_green_s is None
            for s in LocalView(city.topology[k]).update(initial).services
        )


def test_groups_and_missing_values(folder):
    with Simulator(folder, communication="both") as city:
        frame = city.reset()
        k = next(iter(frame.signals))
        j = city.topology[k]
        edge = j.approaches[0].edge
        obs = replace(frame.signals[k], forecasts=(Forecast(edge, 0, 0.5),))
        slot = next(s for s in frame.neighbors[k] if s.kind == "downstream")
        slots = (replace(slot, message={**slot.message, "queue_fraction": 0.8}),)
        local = LocalView(j).update(obs, slots)
        assert local == LocalView(j).update(frame.signals[k])
        basic = LocalView(j, downstream=True).update(obs, slots)
        assert basic.neighbors[0].queue_fraction is None
        complete = LocalView(j, downstream=True, queues=True, arrivals=True).update(
            obs, slots
        )
        assert complete.arrivals[0] == 0 and complete.queues[0] == 0.5
        assert complete.neighbors[0].queue_fraction == 0.8
        assert slot.message["episode_id"] not in json.dumps(
            asdict(complete), allow_nan=False
        )
        missing = Received(slot.edge_id, slot.kind, None, None)
        stale = LocalView(j, downstream=True).update(obs, (missing,))
        assert stale.neighbors[0].age_s is None
        assert stale.action_mask == complete.action_mask == local.action_mask
        with pytest.raises(ValueError):
            LocalView(j).update(replace(obs, time_s=2))

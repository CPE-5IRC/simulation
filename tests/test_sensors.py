from dataclasses import replace

import numpy as np
from helpers import make, perfect_sensors

from tempo_sim.core.types import Reading


def test_perfect_camera_sees_every_vehicle_in_its_zone():
    cfg = perfect_sensors()
    sim = make(vehicles=500, cities=2, config=cfg)
    sim.advance(None, 300)
    t, view = sim.compiled.tables, sim.observe().numpy()
    for city in range(2):
        s = sim.snapshot(city)
        lane = s["element"] < sim.compiled.n_lanes
        el, left = s["element"][lane], t["el_len"][s["element"][lane]] - s["pos"][lane]
        seen = (left <= cfg.sensor.camera_range) & (t["lane_nm"][el] > 0)
        truth = np.bincount(el[seen], minlength=sim.compiled.n_lanes)
        np.testing.assert_array_equal(view["stopped"][city] + view["moving"][city], truth)


def test_loops_count_every_passage():
    sim = make(vehicles=500, cities=2, config=perfect_sensors())
    passages = sim.advance(None, 600).passages.numpy()
    t, m = sim.compiled.tables, sim.metrics()
    for city in range(2):
        el = sim.snapshot(city)["element"]
        before = ((el < sim.compiled.n_lanes) & (t["lane_nm"][np.minimum(el, sim.compiled.n_lanes - 1)] > 0)).sum()
        assert passages[city, :, 0].sum() == m["entered"][city] - before


def test_a_short_street_has_its_loop_at_the_entrance():
    sim = make(vehicles=500, config=perfect_sensors(), entry_length=60.0)
    m, count = sim.metrics, lambda: sim.advance(None, 1).passages.numpy()[0, :, 2].sum()
    for _ in range(300):
        counted = count()
    just_in = (sim.snapshot()["pos"] < 8.0).sum()
    assert 0 <= m()["entered"][0] - counted <= just_in


def test_latency_delays_the_reading():
    now = perfect_sensors()
    a = make(config=now)
    history = [a.advance(None, 1).numpy() for _ in range(60)]
    for latency in (1, 2):
        b = make(config=replace(now, sensor=replace(now.sensor, latency=float(latency))))
        view = b.advance(None, 60).numpy()
        for name in Reading.vars:
            np.testing.assert_array_equal(view[name], history[59 - latency][name])


def test_failed_sensor_freezes_and_ages():
    cfg = perfect_sensors()
    cfg = replace(cfg, sensor=replace(cfg.sensor, failure_rate=3600.0, repair_time=1e9))
    sim = make(config=cfg)
    first = sim.advance(None, 60).numpy()["moving"]
    view = sim.advance(None, 30)
    np.testing.assert_array_equal(view.moving.numpy(), first)
    assert (view.age.numpy() >= 89).all()

from dataclasses import replace

import pytest

from tempo_sim import Demand, Network, Simulation, grid, load_config


def test_grid_has_expected_shape():
    net = grid(2, 3)
    assert len(net.junctions) == 6
    assert len(net.entries) == len(net.exits) == 10
    assert len(net.neighbours) == 14


def test_network_survives_a_round_trip(tmp_path):
    net = grid(1, 2, protected_left=True)
    net.save(tmp_path / "net.json")
    assert Network.load(tmp_path / "net.json") == net


def test_crossing_greens_are_refused():
    net = grid()
    phase = replace(net.junctions[0].phases[0], green=("NS", "EW", "walk-NS", "walk-EW"))
    with pytest.raises(ValueError, match="both green"):
        replace(net, junctions=(replace(net.junctions[0], phases=(phase,)),))


def test_config_reads_toml_and_refuses_typos(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text("dt = 0.25\n[driver]\nheadway = 1.1\n[sensor]\nloops = [0.0, 50.0]\n")
    cfg = load_config(path)
    assert (cfg.dt, cfg.driver.headway, cfg.sensor.loops) == (0.25, 1.1, (0.0, 50.0))
    path.write_text("[driver]\nheadwya = 1.1\n")
    with pytest.raises(ValueError, match="headwya"):
        load_config(path)


def test_unknown_demand_is_refused():
    with pytest.raises(ValueError, match="unknown edge"):
        Simulation(grid(), Demand({"nowhere": (100.0,)}))

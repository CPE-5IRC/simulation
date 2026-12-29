"""Import of streets and calibration on counts, on a small drawn town."""

from dataclasses import replace

import numpy as np
import pytest

from tempo_sim import Demand, Network, SimConfig, Simulation
from tempo_sim.city.calibration import CalibrationConfig, Trips, geh
from tempo_sim.city.counts import Count, CountConfig, match_counts
from tempo_sim.city.osm import RoadConfig, _share, build
from tempo_sim.city.plans import PlanConfig, fit_plans
from tempo_sim.config import load_config
from tempo_sim.core.types import GREEN
from tempo_sim.geometry import Projection

BBOX = (45.0, 5.0, 45.01, 5.01)
CENTER = Projection(BBOX)


def node(i, x, y, **tags):
    """Node at x, y metres from the middle of the box."""
    lon0, lat0 = CENTER(0.0, 0.0)
    lon1, lat1 = CENTER(1.0, 1.0)
    return {"type": "node", "id": i, "lon": (x - lon0) / (lon1 - lon0), "lat": (y - lat0) / (lat1 - lat0), "tags": tags}


def way(i, nodes, highway="residential", **tags):
    return {"type": "way", "id": i, "nodes": nodes, "tags": {"highway": highway, "name": f"Rue Numero{i}", **tags}}


def town(*, east_tags=None, extra=()):
    """A two-way avenue from west to east, crossed by two one-way streets, north then south."""
    light = {"highway": "traffic_signals"}
    return [
        node(1, -700, 0), node(2, -100, 0, **light), node(3, 100, 0, **light), node(4, 700, 0),
        node(5, -100, -900), node(6, -100, 900), node(7, 100, 900), node(8, 100, -900),
        way(1, [1, 2, 3], "secondary"), way(4, [3, 4], "secondary", **(east_tags or {})),
        way(2, [5, 2, 6], oneway="yes"), way(3, [7, 3, 8], oneway="yes"),
        *extra,
    ]  # fmt: skip


def network(elements=None, **roads) -> Network:
    return build(elements or town(), BBOX, RoadConfig(**roads), "town", 80.0)


def turns(net, source):
    return {(m.to_edge, m.turn) for m in net.movements if m.from_edge == source}


def test_streets_become_edges_with_the_allowed_turns_only():
    net = network()
    assert {e.id for e in net.edges} == {
        "n1>n2", "n2>n1", "n2>n3", "n3>n2", "n3>n4", "n4>n3", "n5>n2", "n2>n6", "n7>n3", "n3>n8",
    }  # fmt: skip
    assert turns(net, "n1>n2") == {("n2>n3", "through"), ("n2>n6", "left")}
    assert turns(net, "n5>n2") == {("n2>n6", "through"), ("n2>n1", "left"), ("n2>n3", "right")}


def test_lanes_and_speed_come_from_the_map_then_from_the_configuration():
    net = network(town(east_tags={"lanes": "6", "maxspeed": "50"}), edge_lanes={"n4>n3": 1})
    edges = {e.id: e for e in net.edges}
    assert (edges["n3>n4"].lanes, edges["n4>n3"].lanes, edges["n1>n2"].lanes, edges["n5>n2"].lanes) == (3, 1, 2, 1)
    assert edges["n3>n4"].speed == pytest.approx(50 / 3.6)
    assert edges["n5>n2"].speed == pytest.approx(30 / 3.6)


def test_a_turn_restriction_removes_the_movement():
    members = [{"role": "from", "ref": 1}, {"role": "via", "ref": 2}, {"role": "to", "ref": 2}]
    rule = {"type": "relation", "id": 9, "members": members, "tags": {"type": "restriction"}}
    rule["tags"]["restriction"] = "no_left_turn"
    assert turns(network(town(extra=[rule])), "n1>n2") == {("n2>n3", "through")}


def test_close_crossings_are_one_junction():
    assert len(network().junctions) == 2
    assert len(network(merge_distance=250.0).junctions) == 1


def test_lights_follow_the_map_and_opposite_approaches_share_a_phase():
    net = network()
    assert all(j.phases for j in net.junctions)
    group = {m.from_edge: m.group for m in net.movements}
    assert group["n1>n2"] == group["n3>n2"] != group["n5>n2"]
    dark = [{**e, "tags": {}} if e["type"] == "node" else e for e in town()]
    assert not any(j.phases for j in network(dark).junctions)


@pytest.mark.parametrize("lanes", range(1, 6))
@pytest.mark.parametrize("weights", [[1], [1, 1], [1, 2, 1], [1, 1, 1, 1]])
def test_lanes_are_shared_without_crossing_paths(lanes, weights):
    parts = _share(lanes, weights, False)
    assert {k for part in parts for k in part} == set(range(lanes))
    assert all(len(part) > 0 for part in parts)
    assert all(a.stop - 1 <= b.start for a, b in zip(parts, parts[1:], strict=False))


def test_left_turns_keep_their_own_lane_on_wide_streets():
    assert _share(3, [1, 2, 1], True) == [range(0, 1), range(0, 2), range(2, 3)]


def counter(name, x, y, *, to_line, peak=500, day=6000, year=2023):
    lon, lat = (node(0, x, y)[k] for k in ("lon", "lat"))
    properties = {
        "nom": name, "typepostemesure": "Comptage véhicules", "moyennejoursouvrable": day, "debithorairemax": peak,
        "horairedebitmax": "08h00", "distancelignearret": to_line, "anneereference": year,
    }  # fmt: skip
    return {"properties": properties, "geometry": {"coordinates": [lon, lat]}}


def test_counters_find_their_street_and_direction():
    net = network()
    features = [
        counter("1_Numero_A_B", -300, -3, to_line=190),  # eastwards, 190 m before the junction n2
        counter("2_Autre_A_B", -300, -3, to_line=190),  # another street name
        counter("3_Numero_A_B", -100, -300, to_line=290, year=2010),  # too old
    ]
    found = match_counts(features, net, CENTER, (8, 14), CountConfig())
    assert [(c.name, c.edge) for c in found] == [("1_Numero_A_B", "n1>n2")]
    assert found[0].flows == pytest.approx((500.0, 420.0))  # published peak, then 7 % of the day


def test_calibration_reproduces_consistent_counts():
    net = network()
    trips = Trips(net, SimConfig(), CalibrationConfig())
    truth = trips.guess * np.random.default_rng(0).uniform(0.5, 1.5, len(trips.guess))
    flows = trips.flows(truth)
    counts = [Count(e, e, (float(flows[trips.index[e]]),)) for e in ("n1>n2", "n4>n3", "n5>n2", "n2>n3")]
    fitted = trips.fit(counts, 0)
    assert (geh(trips.flows(fitted)[[trips.index[c.edge] for c in counts]], [c.flows[0] for c in counts]) < 1).all()
    demand = trips.demand([fitted])
    assert sum(rate for (rate,) in demand.entries.values()) == pytest.approx(fitted.sum(), rel=1e-3)


def light_starts(net, sim, seconds=400.0):
    """Moments when the main street turns green, for each junction."""
    city = Simulation(net, Demand.uniform(net, 100.0), sim)
    main = [next(m.group for m in net.movements if m.from_edge == e) for e in ("n1>n2", "n2>n3")]
    rows = [groups.index(g) for groups, g in zip(city.compiled.group_ids, main, strict=True)]
    green = []
    for _ in range(sim.steps(seconds)):
        city.step(None)
        green.append(city.snapshot()["light"][[0, 1], rows] == GREEN)
    return [np.flatnonzero(np.diff(np.array(green, int)[:, j]) == 1) * sim.dt for j in (0, 1)]


def test_reference_plans_share_one_cycle_and_let_platoons_through():
    net, sim = network(), SimConfig()
    turns = {(m.from_edge, m.to_edge): 5.0 for m in net.movements}
    turns |= {("n1>n2", "n2>n3"): 900.0, ("n2>n3", "n3>n4"): 900.0}
    net = fit_plans(net, turns, sim, PlanConfig(cycle=80.0))
    for j in net.junctions:
        main, side = sorted(j.phases, key=lambda p: -p.plan_green)
        assert main.plan_green > 2 * side.plan_green
    first, second = light_starts(net, sim)
    assert set(np.diff(first)) == set(np.diff(second)) == {80.0}
    street = next(e for e in net.edges if e.id == "n2>n3")
    late = (second[1] - first[1]) % 80.0
    assert min(late, 80.0 - late) <= street.length / street.speed + 5.0  # green before or as the platoon arrives


def test_two_carriageways_are_crossed_in_two_steps():
    apart = [e for e in town() if e["id"] != 1 or e["type"] == "node"]
    apart += [node(12, -700, 12), node(13, -100, 12), node(14, 100, 12)]
    apart = [{**e, "nodes": [5, 2, 13, 6]} if e["type"] == "way" and e["id"] == 2 else e for e in apart]
    apart = [{**e, "nodes": [7, 14, 3, 8]} if e["type"] == "way" and e["id"] == 3 else e for e in apart]
    apart += [way(1, [1, 2, 3], "secondary", oneway="yes"), way(5, [14, 13, 12], "secondary", oneway="yes")]
    together, split = (network(apart, refuges=r) for r in (False, True))
    assert len(split.crosswalks) > len(together.crosswalks)
    west = [next(c.length for c in n.crosswalks if c.edge == "n1>n2") for n in (together, split)]
    assert west == pytest.approx([12.8, 6.4])


def test_a_district_file_reaches_every_setting(tmp_path):
    from tempo_sim.city.district import DistrictConfig

    path = tmp_path / "town.toml"
    path.write_text('name = "town"\nbbox = [45.0, 5.0, 45.01, 5.01]\n[roads]\nleft_lane = 2\n[simulation]\ndt = 0.25\n')
    cfg = load_config(path, DistrictConfig)
    assert cfg.roads.left_lane == 2 and cfg.simulation.dt == 0.25
    assert replace(cfg, name="other").bbox == BBOX

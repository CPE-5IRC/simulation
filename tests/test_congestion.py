from types import SimpleNamespace as Obj
from xml.etree import ElementTree as ET

import pytest

from tempo_simulator.congestion import Congestion, saturation
from tempo_simulator.zone_cost import Zones


def test_off_ramp_ownership_and_no_double_count(tmp_path):
    (tmp_path / "city.net.xml").write_text("""<net>
        <edge id="fast" from="x" to="y"/>
        <edge id="off" from="y" to="tls"/>
        <edge id="on" from="tls" to="z"/>
        <edge id="out" from="tls" to="g1"/></net>""")
    routes = ET.fromstring(
        '<routes><route id="r" edges="fast off on"/><vehicle id="a" route="r"/></routes>'
    )
    z = Zones({"tls": Obj(approaches=[Obj(edge="off")])}, tmp_path, routes)
    cars = Obj(open={"a"}, wait={"a": 60}, extra=lambda n: n / 60)
    reward = Obj(
        cars=cars, walkers=Obj(open=set()), last=Obj(value=-2), config=Obj(cap_s=120)
    )
    vehicle = Obj(getIDList=list)
    sim = Obj(vehicle=vehicle)
    for edge, expected in [
        (None, 0),
        ("fast", 0),
        ("off", -2),
        (":tls_1", -2),
        ("on", 0),
        ("out", -2),
    ]:
        if edge:
            vehicle.getIDList = lambda: ["a"]
            vehicle.getRoadID = lambda _, e=edge: e
        assert z.split(sim, reward, set(), set())["tls"] == expected
        assert z.outside + expected == -2


def test_saturation_is_clipped():
    assert saturation(3, 24) == 0
    assert saturation(7, 48) == 0.5
    assert saturation(5, 24) == 1


@pytest.mark.parametrize(
    ("color", "tail", "moving", "expected"),
    [
        ("G", 6, set(), 1),
        ("r", 6, set(), 0),
        ("G", 15, set(), 0),
        ("G", 6, {"tail"}, 0),
        ("G", 6, {"lead"}, 0),
    ],
)
def test_receiving_space_and_signal(color, tail, moving, expected):
    c = Congestion.__new__(Congestion)
    c.lanes = {"in_0": ("k", 60)}
    c.links = {("in_0", "out"): [(0, "out_0")]}
    sim = Obj(
        lane=Obj(getLastStepVehicleIDs=lambda l: ["lead"] if l == "in_0" else ["tail"]),
        trafficlight=Obj(getRedYellowGreenState=lambda k: color),
        vehicle=Obj(
            getLanePosition=lambda v: 59 if v == "lead" else tail,
            getRoute=lambda v: ["in", "out"],
            getRouteIndex=lambda v: 0,
            getLength=lambda v: 4.3,
        ),
    )
    assert c.sample(sim, moving).get("k", [0, 0])[1] == expected

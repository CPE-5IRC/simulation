from types import SimpleNamespace as Obj

import pytest

from tempo_simulator import prevention
from tempo_simulator.reward import RewardConfig
from tempo_simulator.signals import KEEP, REST


def test_missed_walk_only_on_real_decision(monkeypatch):
    s = Obj(
        person=Obj(
            getIDList=lambda: ["a", "b", "c"],
            getNextEdge=lambda p: "other" if p == "c" else "x",
            getSpeed=lambda p: 1 if p == "b" else 0,
        )
    )
    monkeypatch.setattr(prevention, "sim", s)
    score = prevention.Prevention(
        {"limits": [25, 45, 65], "opportunity": True, "downstream": 0},
        2,
        RewardConfig(),
    )
    obs = Obj(services=[Obj(crossings=["x"])], pending=[True], legal=[0, KEEP])
    frame = Obj(required=["j"], signals={"j": obs})
    crowd = Obj(wait={"a": 65, "b": 80, "c": 70})
    assert score.before(frame, {"j": 0}, crowd)["j"] == 0
    assert score.before(frame, {"j": KEEP}, crowd)["j"] == 16
    obs.legal = [KEEP]
    assert score.before(frame, {"j": KEEP}, crowd)["j"] == 0
    frame.required = []
    assert not score.before(frame, {}, crowd)
    assert score.stats["missed60"] == 1


@pytest.mark.parametrize(
    "action,state,free,expected",
    [
        (0, "GG", False, 4),
        (KEEP, "GG", False, 4),
        (REST, "GG", False, 0),
        (0, "GG", True, 0),
        (0, "Gr", True, 4),
        (0, "rr", False, 0),
    ],
)
def test_green_towards_full_exit(monkeypatch, action, state, free, expected):
    lanes = {"in_0": ["lead"], "out_0": ["tail"], "out_1": [] if free else ["tail2"]}
    s = Obj(
        lane=Obj(getLength=lambda _: 50, getLastStepVehicleIDs=lanes.get),
        vehicle=Obj(
            getLanePosition=lambda v: 49 if v == "lead" else 6,
            getLength=lambda _: 4.3,
            getSpeed=lambda _: 0,
            getRoute=lambda _: ["in", "out"],
            getRouteIndex=lambda _: 0,
        ),
        trafficlight=Obj(
            getControlledLinks=lambda _: [
                [("in_0", "out_0", "")],
                [("in_0", "out_1", "")],
            ]
        ),
    )
    monkeypatch.setattr(prevention, "sim", s)
    score = prevention.Prevention(
        {"opportunity": False, "downstream": 2}, 2, RewardConfig()
    )
    obs = Obj(mode="green", service=0, services=[Obj(lanes=["in_0"], state=state)])
    frame = Obj(required=["j"], signals={"j": obs})
    assert score.before(frame, {"j": action}, None)["j"] == expected

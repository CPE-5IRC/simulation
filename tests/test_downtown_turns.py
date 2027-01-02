from tempo_simulator import generate
from tempo_simulator.catalog import scenario
from tempo_simulator.control import actuated
from tempo_simulator.signals import compile_plans, prepare
from tempo_simulator.simulator import Simulator


def test_conflicting_turns_downtown(tmp_path):
    seed = 220302084
    cfg = scenario("downtown", "regular", seed)
    cfg["traffic"].update(
        duration_s=180, pedestrians_per_hour=(140, 420, 750)[seed % 3]
    )
    folder = tmp_path / "case"
    generate(cfg, folder)
    net = tmp_path / "paired.xml"
    prepare(folder / "city.net.xml", net)
    before = compile_plans(net)
    after = compile_plans(net, split_turns=True)
    assert len(after["n0x1"].services) == len(before["n0x1"].services) + 1
    for k, plan in after.items():
        assert plan.movements == before[k].movements
        assert plan.interior == before[k].interior
        assert [s for s in plan.services if s.crossings] == [
            s for s in before[k].services if s.crossings
        ]
    with Simulator(folder, split_turns=True) as city:
        f = city.reset(seed=seed)
        while not f.done:
            f = city.step(f, {k: actuated(f.signals[k]) for k in f.required})
        m = city.metrics()
    assert (
        m["unfinished"]
        == m["unfinished_walks"]
        == m["teleports"]
        == m["collisions"]
        == 0
    )

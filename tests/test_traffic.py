import json
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import sumo

from tempo_simulator import generate


def example():
    return json.loads(
        (Path(__file__).parents[1] / "examples/incident.json").read_text()
    )


def test_automatic_load(tmp_path):
    cfg = example()
    output = tmp_path / "rush"
    stats = generate(cfg, output)
    trace = json.loads((output / "calibration.json").read_text())
    low, high = trace["bracket_vph"]
    costs = {p["rate"]: p["median_seconds"] for p in trace["probes"]}
    assert costs[low] < trace["threshold_seconds"] <= costs[high]
    assert stats["vehicles_per_hour"] == high * cfg["traffic"]["load"]
    assert sum(stats["drivers"].values()) == stats["vehicles"]
    assert 0 < stats["district_walks"] < stats["pedestrians"]
    cfg["traffic"].pop("load")
    cfg["traffic"].pop("incidents")
    cfg["traffic"]["vehicles_per_hour"] = stats["vehicles_per_hour"]
    control = tmp_path / "baseline"
    generate(cfg, control)
    for name in ("traffic.rou.xml", "demand.json"):
        assert (output / name).read_bytes() == (control / name).read_bytes()


def test_lane_closure_and_recovery(tmp_path):
    cfg = example()
    cfg["traffic"].pop("load")
    cfg["traffic"]["vehicles_per_hour"] = 1836
    folder = tmp_path / "paired"
    counts = generate(cfg, folder)
    event = cfg["traffic"]["incidents"][0]
    run = subprocess.run(
        [
            str(Path(sumo.SUMO_HOME) / "bin" / "sumo"),
            "-c",
            "city.sumocfg",
            "--no-step-log",
            "--end",
            "3600",
            "--fcd-output",
            "fcd.xml",
            "--tripinfo-output",
            "trips.xml",
            "--collision.action",
            "warn",
        ],
        cwd=folder,
        check=True,
        capture_output=True,
        timeout=60,
    )
    assert b"collision" not in run.stderr.lower()
    trips = ET.parse(folder / "trips.xml")
    assert len(trips.findall("tripinfo")) == counts["vehicles"]
    assert len(trips.findall("personinfo/walk")) == counts["pedestrians"]
    before = after = False
    for _, step in ET.iterparse(folder / "fcd.xml"):
        if step.tag != "timestep":
            continue
        time = float(step.get("time"))
        if any(v.get("lane") == event["lane"] for v in step.findall("vehicle")):
            before |= time < event["begin_s"]
            after |= time >= event["end_s"]
            # Allow vehicles already committed at closure to leave.
            assert not event["begin_s"] + 15 <= time < event["end_s"]
        step.clear()
    assert before and after
    steps = ET.parse(folder / "incidents.add.xml").findall("variableSpeedSign/step")
    assert [s.get("time") for s in steps] == ["270", "570"]
    assert float(steps[0].get("speed")) == pytest.approx(15 / 3.6)
    assert float(steps[1].get("speed")) == pytest.approx(13.89)


@pytest.mark.parametrize(
    "change",
    [
        {"vehicles_per_hour": 1200},
        {"load": -1},
        {"driver_mix": {"regular": 0}},
        {"district_walk_share": 1.1},
        {
            "incidents": [
                {"type": "closure", "lane": "n2x3_n2x2_0", "begin_s": 10, "end_s": 20}
            ]
        },
    ],
)
def test_bad_options(change, tmp_path):
    cfg = example()
    cfg["traffic"].update(change)
    with pytest.raises(ValueError):
        generate(cfg, tmp_path / "bad")
    assert not (tmp_path / "bad").exists()


def test_missed_turn_recovery_and_replay(tmp_path):
    from tempo_simulator.control import run
    from tempo_simulator.replay import replay

    cfg = example()
    cfg["traffic"].pop("load")
    cfg["traffic"]["vehicles_per_hour"] = 1836
    folder = tmp_path / "incident"
    generate(cfg, folder)
    raw = run(folder, recover=False)
    assert raw["unfinished"] > 0
    assert raw["missed_turns_at_end"]
    stats = run(folder, save=True)
    assert stats["arrived"] == raw["requested"] == 454
    assert stats["pedestrians_arrived"] == 62
    assert stats["collisions"] == stats["teleports"] == 0
    assert stats["max_call_s"] <= 120
    assert stats["unfinished_at_demand_end"] > 0
    assert not stats["missed_turns_at_end"]
    assert stats["detours"] and len({d["vehicle"] for d in stats["detours"]}) == len(
        stats["detours"]
    )
    for d in stats["detours"]:
        assert d["route"][0] == d["replacement"][0]
        assert d["route"][-1] == d["replacement"][-1]
        assert d["route"][1] != d["replacement"][1]
    replay(folder, gui=False)

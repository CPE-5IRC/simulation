import json
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import sumo

from tempo_simulator import generate
from tempo_simulator.demand import schedule


def example(profile):
    return json.loads(
        (Path(__file__).parents[1] / "examples" / f"{profile}.json").read_text()
    )


def load(folder):
    root = ET.parse(folder / "traffic.rou.xml")
    paths = {r.get("id"): r.get("edges").split() for r in root.findall("route")}
    return [(v.get("depart"), paths[v.get("route")]) for v in root.findall("vehicle")]


def test_commute_pair(tmp_path):
    a, b = tmp_path / "morning", tmp_path / "evening"
    first = generate(example("morning"), a)
    last = generate(example("evening"), b)
    assert first["vehicles"] == last["vehicles"] == sum(first["trip_types"].values())
    assert set(first["trip_types"]) == {"internal", "inbound", "outbound", "transit"}
    for (t, p), (u, q) in zip(load(a), load(b), strict=True):
        assert u == t
        if 300 <= int(t) < 600:
            assert set(p[0].split("_")) == set(q[-1].split("_"))
            assert set(p[-1].split("_")) == set(q[0].split("_"))
        else:
            assert p == q
    morning, evening = [json.loads((x / "demand.json").read_text()) for x in (a, b)]
    assert morning["zones"] == evening["zones"]
    assert morning["periods"][1]["od"] == list(
        map(list, zip(*evening["periods"][1]["od"], strict=True))
    )


def test_pedestrians_independent(tmp_path):
    cfg = example("morning")
    a, b = tmp_path / "a", tmp_path / "b"
    report = generate(cfg, a)
    cfg["traffic"]["pedestrians_per_hour"] = 0
    generate(cfg, b)
    assert load(a) == load(b)
    subprocess.run(
        [
            str(Path(sumo.SUMO_HOME) / "bin" / "sumo"),
            "-c",
            "city.sumocfg",
            "--no-step-log",
            "--tripinfo-output",
            "trips.xml",
            "--end",
            "3600",
        ],
        cwd=a,
        check=True,
        timeout=30,
    )
    trips = ET.parse(a / "trips.xml")
    assert len(trips.findall("tripinfo")) == report["vehicles"]
    assert len(trips.findall("personinfo/walk")) == report["pedestrians"] > 0


def test_batches_and_custom(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    c = example("custom")
    c["traffic"]["windows"][1]["od"] = [[0, 0, 0], [1, 0, 0], [0, 0, 0]]
    generate(c, a)
    c["traffic"]["platoon_size"] = 1
    generate(c, b)
    report = json.loads((a / "demand.json").read_text())
    mid = report["periods"][1]
    assert mid["od"][1][0] == mid["vehicles"] > 0
    assert len(load(a)) == len(load(b))
    assert len({tuple(p) for _, p in load(a)[:4]}) == 1
    assert sum(
        (w["end_s"] - w["start_s"]) * w["expected_vph"] for w in report["periods"]
    ) / 900 == pytest.approx(1200)


def test_invalid_inputs(tmp_path):
    with pytest.raises(ValueError):
        schedule("custom", 120, [{"until_s": 60, "factor": 1, "od": [[1] * 3] * 3}])
    with pytest.raises(ValueError):
        schedule("custom", 60, [{"until_s": 60, "factor": 1, "od": [[-1] * 3] * 3}])
    cfg = example("morning")
    cfg["city"]["pedestrian_crossings"] = False
    with pytest.raises(ValueError, match="crossings"):
        generate(cfg, tmp_path / "bad")

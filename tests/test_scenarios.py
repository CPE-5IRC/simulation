import json
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import sumo

from tempo_simulator import generate


@pytest.fixture
def config():
    return json.loads(
        (Path(__file__).parents[1] / "examples/quartier.json").read_text()
    )


@pytest.mark.parametrize(
    "cols,rows,profile", [(1, 1, "steady"), (3, 2, "peak"), (5, 4, "steady")]
)
def test_sumo(tmp_path, config, cols, rows, profile):
    config["city"].update(cols=cols, rows=rows, seed=7)
    config["traffic"]["profile"] = profile
    output = tmp_path / "test"
    result = generate(config, output)
    gui = ET.parse(output / "city.sumocfg").find("gui_only/delay")
    assert gui is not None and float(gui.get("value")) > 0
    assert result["signals"] == cols * rows
    if cols == 5:
        assert 0 < result["tees"] < cols * rows
    net = ET.parse(output / "city.net.xml")
    assert len(net.findall("tlLogic")) == cols * rows
    traffic = ET.parse(output / "traffic.rou.xml")
    paths = {r.get("id"): r.get("edges").split() for r in traffic.findall("route")}
    assert len(paths) == result["gates"] * (result["gates"] - 1)
    for path in paths.values():
        assert path[0].split("_")[0] != path[-1].split("_")[-1]
    vehicles = traffic.findall("vehicle")
    assert len(vehicles) == result["vehicles"] > 0
    assert all(v.get("route") in paths for v in vehicles)
    times = [int(v.get("depart")) for v in vehicles]
    assert times == sorted(times) and 0 <= times[0] <= times[-1] < 900
    subprocess.run(
        [
            str(Path(sumo.SUMO_HOME) / "bin" / "sumo"),
            "-c",
            "city.sumocfg",
            "--no-step-log",
            "--tripinfo-output",
            "trips.xml",
            "--end",
            "5400",
        ],
        cwd=output,
        check=True,
        timeout=30,
    )
    trips = ET.parse(output / "trips.xml").findall("tripinfo")
    assert {t.get("id") for t in trips} == {v.get("id") for v in vehicles}


def test_reproduction(tmp_path, config):
    a, b, c = (tmp_path / k for k in "abc")
    generate(config, a)
    generate(config, b)
    config["traffic"]["seed"] += 1
    generate(config, c)
    for filename in ["city.nod.xml", "city.edg.xml", "traffic.rou.xml"]:
        assert (a / filename).read_bytes() == (b / filename).read_bytes()
        assert ((a / filename).read_bytes() == (c / filename).read_bytes()) == (
            filename != "traffic.rou.xml"
        )
    with pytest.raises(FileExistsError):
        generate(config, a)


def test_invalid_config(tmp_path, config):
    config["traffic"]["profile"] = "unknown"
    with pytest.raises(ValueError):
        generate(config, tmp_path / "bad")
    assert not (tmp_path / "bad").exists()

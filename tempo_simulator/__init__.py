"""Compile a portable SUMO scenario from a JSON document."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import city, demand, incidents
from .calibration import calibrate


def generate(config: dict, output: Path):
    if output.exists():
        raise FileExistsError(
            f"Destination déjà présente, choisir un autre dossier ({output})"
        )
    if not isinstance(config, dict) or set(config) != {"city", "traffic"}:
        raise ValueError("Deux sections attendues, city et traffic")
    for section in config.values():
        if not isinstance(section, dict) or type(section.get("seed")) is not int:
            raise ValueError("Chaque section doit préciser une graine entière")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        folder = Path(tmp) / "scenario"
        folder.mkdir()
        net, gates, stats = city.generate(folder, **config["city"])
        settings = config["traffic"].copy()
        if "axis_share" in settings:
            share = settings.pop("axis_share")
            if (
                not stats["axis_gates"]
                or type(share) not in (int, float)
                or not 0 <= share <= 1
            ):
                raise ValueError(
                    "axis_share needs an arterial layout and a fraction in [0,1]"
                )
            a, b = stats["axis_gates"]
            settings["flows"] = [
                *settings.get("flows", []),
                {"origin": a, "destination": b, "share": share / 2},
                {"origin": b, "destination": a, "share": share / 2},
            ]
        events = settings.pop("incidents", [])
        incidents.write(folder, net, events, settings.get("duration_s", 0))
        reference = None
        if "load" in settings:
            load = settings.pop("load")
            reference = calibrate(folder, net, gates, settings, load)
            settings["vehicles_per_hour"] = reference * load
        traffic = demand.generate(folder, net, gates, **settings)
        summary = {
            **stats,
            "gates": len(gates),
            "reference_vph": reference,
            "incidents": len(events),
            **traffic,
        }
        for name, doc in (("config", config), ("summary", summary)):
            (folder / f"{name}.json").write_text(
                json.dumps(doc, indent=2) + "\n", encoding="utf-8"
            )
        (folder / "city.sumocfg").write_text(
            """<configuration>
  <input>
    <net-file value="city.net.xml"/>
    <route-files value="traffic.rou.xml"/>
    <additional-files value="incidents.add.xml"/>
  </input>
  <processing>
    <time-to-teleport value="-1"/>
  </processing>
  <gui_only>
    <delay value="150"/>
  </gui_only>
</configuration>
""",
            encoding="utf-8",
        )
        folder.rename(output)
    return summary

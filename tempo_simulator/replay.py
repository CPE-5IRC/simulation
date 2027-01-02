"""Replay signal traces and timed detours with SUMO or SUMO GUI."""

import argparse
import json
from pathlib import Path

import sumo
import traci


def replay(folder, gui=True):
    folder = Path(folder)
    stats = json.loads((folder / "tempo.json").read_text())
    program = "sumo-gui" if gui else "sumo"
    command = [
        str(Path(sumo.SUMO_HOME) / "bin" / program),
        "-c",
        str(folder / "tempo.sumocfg"),
        "--no-step-log",
        "--collision.action",
        "warn",
    ]
    if gui:
        command.extend(["--start", "--quit-on-end"])
    traci.start(command)

    def advance(target):
        if gui:
            for _ in range(target - int(traci.simulation.getTime())):
                traci.simulationStep()
        else:
            traci.simulationStep(float(target))

    try:
        if stats.get("internal_lanes_locked"):
            from tempo_simulator.simulator import lock_internal_lanes

            lock_internal_lanes(traci)
        for event in stats["detours"]:
            advance(event["time"])
            car = event["vehicle"]
            if traci.vehicle.getLaneID(car) != event["lane"]:
                raise RuntimeError(f"Replay diverged for {car}")
            traci.vehicle.setRoute(car, event["replacement"])
        advance(stats["duration_s"])
        if (
            traci.vehicle.getIDCount() != stats["on_road_at_end"]
            or traci.person.getIDCount() != stats["unfinished_walks"]
        ):
            raise RuntimeError("Replay diverged at completion")
    finally:
        traci.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    replay(parser.parse_args().folder)

import argparse
import json
import subprocess
from pathlib import Path

from . import generate


def main():
    parser = argparse.ArgumentParser(
        description="Générer une ville et son trafic pour SUMO."
    )
    parser.add_argument("config", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        config = json.loads(args.config.read_text(encoding="utf-8-sig"))
        summary = generate(config, args.output)
    except (OSError, ValueError, TypeError, subprocess.CalledProcessError) as err:
        parser.error(str(err))
    print(
        f"Carrefours : {summary['intersections']} (à feux : {summary['signals']}, en T : {summary['tees']}). Véhicules : {summary['vehicles']}"
    )
    print(args.output / "city.sumocfg")


if __name__ == "__main__":
    main()

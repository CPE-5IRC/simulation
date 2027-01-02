"""Run a policy with the shared step interface and optionally export the replay."""

import argparse
import json
from pathlib import Path

from .forecasts import Forecasts
from .guidance import Guidance
from .mobile import MobileConfig
from .signals import KEEP, REST
from .simulator import Simulator


def actuated(obs):
    """Oldest call first, gap-out or 20s split under competing demand."""
    targets = sorted(
        (i for i in obs.legal if i >= 0 and obs.pending[i]),
        key=lambda i: -obs.waiting[i],
    )
    if obs.mode == "rest" and targets:
        return targets[0]
    if KEEP not in obs.legal:
        return targets[0] if targets else REST
    if obs.mode != "green":
        return KEEP
    # Both loops can be clear while a car travels between them.
    gap = obs.empty_s >= 2 and not any(obs.counts[obs.service])
    if targets and (gap or obs.elapsed >= 20):
        return targets[0]
    if REST in obs.legal and gap:
        return REST
    return KEEP


def run(folder, policy=actuated, **options):
    """Compatibility adapter for local policies. None uses the native SUMO program."""
    with Simulator(folder, fixed=policy is None, **options) as city:
        frame = city.reset()
        while not frame.done:
            frame = city.step(
                frame, {k: policy(frame.signals[k]) for k in frame.required}
            )
        return city.metrics()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--separate", action="store_true")
    parser.add_argument("--no-recovery", action="store_true")
    parser.add_argument("--mobile-percent", type=float)
    parser.add_argument("--guidance-percent", type=int, default=0)
    parser.add_argument("--guidance-margin", type=float, default=15)
    parser.add_argument("--guidance-seed", type=int, default=0)
    parser.add_argument("--mobile-period", type=int, choices=(5, 10), default=5)
    parser.add_argument("--mobile-seed", type=int, default=0)
    parser.add_argument("--mobile-sigma", type=float, default=0)
    parser.add_argument("--forecast", choices=("arrivals", "queues", "both"))
    parser.add_argument("--models", type=Path, default=Path("scenarios/estimates"))
    parser.add_argument("--realtime", action="store_true")
    args = parser.parse_args()
    result = run(
        args.folder,
        pair_opposites=not args.separate,
        save=True,
        recover=not args.no_recovery,
        guidance=Guidance(
            args.guidance_percent, args.guidance_margin, args.guidance_seed
        ),
        forecasts=Forecasts(
            args.models, args.forecast != "queues", args.forecast != "arrivals"
        )
        if args.forecast
        else None,
        realtime=args.realtime,
        mobile=MobileConfig(
            args.mobile_percent, args.mobile_period, args.mobile_seed, args.mobile_sigma
        )
        if args.mobile_percent is not None
        else None,
    )
    print(json.dumps(result, indent=2))
    if result["detours"]:
        print(
            f'Pour rejouer les deviations : uv run python -m tempo_simulator.replay "{args.folder}"'
        )

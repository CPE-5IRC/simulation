"""Compile fixed departures before simulation, independent of signal control."""

import json
import math
import random
import xml.etree.ElementTree as ET
from collections import Counter

from .walks import pedestrians
from .zones import MIXED, MORNING, ZONES, District, weights

# Acceleration, desired headway and desired speed as a fraction of the limit.
DRIVERS = {
    "cautious": (1.7, 1.7, 0.85),
    "regular": (2.4, 1.3, 0.96),
    "brisk": (3.0, 1.05, 1.0),
}


def schedule(profile, duration, windows):
    if profile == "custom":
        if not isinstance(windows, list) or not windows:
            raise ValueError("custom requires windows")
        start = 0
        total = 0
        for w in windows:
            if not isinstance(w, dict) or set(w) != {"until_s", "factor", "od"}:
                raise ValueError("Expected until_s, factor and od")
            end, f = w["until_s"], w["factor"]
            if (
                type(end) is not int
                or not start < end <= duration
                or type(f) not in (int, float)
                or not math.isfinite(f)
                or f < 0
            ):
                raise ValueError("Invalid window")
            total += (end - start) * f
            start = end
        if start != duration or not 0 < total < math.inf:
            raise ValueError("Windows must cover duration_s with positive total demand")
        return [
            (w["until_s"], w["factor"] * duration / total, weights(w["od"]))
            for w in windows
        ]
    if windows is not None:
        raise ValueError("windows requires custom profile")
    if profile == "steady":
        return [(duration, 1, None)]
    if profile == "mixed":
        return [(duration, 1, weights(MIXED))]
    if profile not in ("morning", "evening", "peak"):
        raise ValueError("Unknown traffic profile")
    background = None if profile == "peak" else weights(MIXED)
    # Reverse the sampled streets for the evening rush, including one-way networks.
    rush = None if profile == "peak" else weights(MORNING)
    return [
        (duration / 3, 0.75, background),
        (2 * duration / 3, 1.5, rush),
        (duration, 0.75, background),
    ]


def transit_routes(net, gates):
    for i, (start, _) in enumerate(gates):
        for j, (_, end) in enumerate(gates):
            if i == j:
                continue
            path, _ = net.getFastestPath(
                net.getEdge(start), net.getEdge(end), vClass="passenger"
            )
            if not path:
                raise ValueError((start, end))
            yield (i, j), tuple(e.getID() for e in path)


def departures(clock, start, end, rate, platoon_size):
    """Keep the Poisson volume, concentrating batches at two-second headways."""
    t = start
    group = []
    while rate and (t := t + clock.expovariate(rate)) < end:
        if group and (len(group) == platoon_size or group[-1] + 2 >= end):
            yield group
            group = []
        group.append(group[-1] + 2 if group else int(t))
    if group:
        yield group


def flow_windows(flows, duration, count):
    """Reserve fractions of the existing volume. Other trips keep the base OD."""
    for f in flows:
        if (
            not isinstance(f, dict)
            or not {"origin", "destination", "share"} <= f.keys()
            or f.keys() - {"origin", "destination", "share", "start_s", "end_s"}
        ):
            raise ValueError("Invalid OD flow")
        pair = (f["origin"], f["destination"])
        start, end = f.get("start_s", 0), f.get("end_s", duration)
        if (
            any(type(i) is not int or not 0 <= i < count for i in pair)
            or pair[0] == pair[1]
            or type(start) is not int
            or type(end) is not int
            or not 0 <= start < end <= duration
            or type(f["share"]) not in (int, float)
            or not 0 <= f["share"] <= 1
        ):
            raise ValueError("Invalid gates, interval or fraction")
    for t in {f.get("start_s", 0) for f in flows}:
        if (
            sum(
                f["share"]
                for f in flows
                if f.get("start_s", 0) <= t < f.get("end_s", duration)
            )
            > 1 + 1e-12
        ):
            raise ValueError("Simultaneous OD shares exceed 100%")


def generate(
    folder,
    net,
    gates,
    *,
    seed: int,
    duration_s: int,
    vehicles_per_hour: float,
    profile: str,
    pedestrians_per_hour=0,
    windows=None,
    zone_seed=0,
    platoon_size=1,
    driver_mix=None,
    district_walk_share=0,
    flows=(),
    pedestrian_bursts=(),
):
    if (
        type(district_walk_share) not in (int, float)
        or not 0 <= district_walk_share <= 1
    ):
        raise ValueError("district_walk_share must be between 0 and 1")
    for rate in (vehicles_per_hour, pedestrians_per_hour):
        if type(rate) not in (int, float) or not math.isfinite(rate) or rate < 0:
            raise ValueError("Invalid hourly demand")
    if (
        type(duration_s) is not int
        or duration_s < 1
        or type(zone_seed) is not int
        or not (vehicles_per_hour or pedestrians_per_hour)
    ):
        raise ValueError("Invalid duration, zone seed or empty demand")
    if type(platoon_size) is not int or platoon_size < 1:
        raise ValueError("platoon_size must be a positive integer")
    periods = schedule(profile, duration_s, windows)
    if not isinstance(flows, (list, tuple)):
        raise TypeError("Expected a list of OD flows")
    flow_windows(flows, duration_s, len(gates))
    if flows and periods[0][2]:
        raise ValueError("Explicit gate flows require steady or peak")
    flow_rng = random.Random(f"flow:{seed}")
    reserved = [0] * len(flows)
    rng = random.Random(f"od:{seed}")
    clock = random.Random(f"time:{seed}")
    sampler = random.Random(f"streets:{seed}")
    routes = ET.Element("routes")
    driver_rng = random.Random(f"driver:{seed}")
    drivers = Counter()
    if driver_mix is None:
        ET.SubElement(routes, "vType", id="car", length="4.3", minGap="1.7")
    else:
        if (
            not isinstance(driver_mix, dict)
            or not driver_mix.keys() <= DRIVERS.keys()
            or any(type(v) not in (int, float) or v < 0 for v in driver_mix.values())
            or not 0 < sum(driver_mix.values()) < math.inf
        ):
            raise ValueError(
                "driver_mix requires nonnegative weights for cautious, regular or brisk"
            )
        distribution = [driver_mix.get(name, 0) for name in DRIVERS]
        for name, (accel, tau, speed) in DRIVERS.items():
            ET.SubElement(
                routes,
                "vType",
                id=name,
                length="4.3",
                minGap="1.7",
                accel=str(accel),
                tau=str(tau),
                speedFactor=str(speed),
                speedDev="0",
            )
    events = []
    ids = {}
    gate_ids = {}
    # Preserve the reachability checks and boundary-only presets.
    district = District(net, gates, zone_seed) if periods[0][2] else None
    for pair, path in transit_routes(net, gates):
        if district is None:
            gate_ids[pair] = f"r{pair[0]}_{pair[1]}"
            ids[path] = gate_ids[pair]
    hot = rng.randrange(len(gates))
    types = Counter()
    report = []
    start = 0
    for window, (end, factor, od) in enumerate(periods):
        if district:
            district.validate(od)
        matrix = [[0] * 3 for _ in ZONES]
        before = len(events)
        rate = vehicles_per_hour * factor / 3600
        reverse = profile == "evening" and window == 1
        for batch in departures(clock, start, end, rate, platoon_size):
            attrs = {}
            if district:
                i, j = divmod(rng.choices(range(9), weights=od)[0], 3)
                path = district.sample(sampler, i, j, reverse)
                if reverse:
                    i, j = j, i
                matrix[i][j] += len(batch)
                rid = ids.setdefault(path, f"od{len(ids)}")
                inside = path[0] not in district.entries
                ends_inside = path[-1] not in district.exits
                if inside:
                    attrs["departPos"] = (
                        f"{net.getEdge(path[0]).getLength() * 0.35:.2f}"
                    )
                if ends_inside:
                    attrs["arrivalPos"] = (
                        f"{net.getEdge(path[-1]).getLength() * 0.65:.2f}"
                    )
                category = (
                    ("internal" if ends_inside else "outbound")
                    if inside
                    else ("inbound" if ends_inside else "transit")
                )
            else:
                i = (
                    hot
                    if factor > 1 and rng.random() < 0.45
                    else rng.randrange(len(gates))
                )
                j = rng.randrange(len(gates) - 1)
                if j >= i:
                    j += 1
                rid = gate_ids[i, j]
                category = "transit"
            for t in batch:
                selected = rid
                if flows:
                    u = flow_rng.random()
                    for index, f in enumerate(flows):
                        if f.get("start_s", 0) <= t < f.get("end_s", duration_s):
                            u -= f["share"]
                            if u < 0:
                                selected = gate_ids[f["origin"], f["destination"]]
                                reserved[index] += 1
                                break
                types[category] += 1
                driver = (
                    "car"
                    if driver_mix is None
                    else driver_rng.choices(tuple(DRIVERS), weights=distribution)[0]
                )
                drivers[driver] += 1
                events.append(
                    ET.Element(
                        "vehicle",
                        id=f"v{len(events)}",
                        type=driver,
                        depart=str(t),
                        departLane="best",
                        route=selected,
                        **attrs,
                    )
                )
        report.append(
            {
                "start_s": start,
                "end_s": end,
                "expected_vph": rate * 3600,
                "vehicles": len(events) - before,
                "od": matrix if district else None,
            }
        )
        start = end
    for path, rid in ids.items():
        ET.SubElement(routes, "route", id=rid, edges=" ".join(path))
    people, long_walks = pedestrians(
        folder, net, seed, duration_s, pedestrians_per_hour, district_walk_share
    )
    if not isinstance(pedestrian_bursts, (list, tuple)):
        raise TypeError("Expected a list of pedestrian bursts")
    bursts = []
    for index, f in enumerate(pedestrian_bursts):
        if not isinstance(f, dict) or set(f) != {
            "junction",
            "start_s",
            "end_s",
            "per_hour",
        }:
            raise ValueError("Expected junction, start_s, end_s, per_hour")
        a, b, rate = f["start_s"], f["end_s"], f["per_hour"]
        if (
            type(a) is not int
            or type(b) is not int
            or not 0 <= a < b <= duration_s
            or type(rate) not in (int, float)
            or not 0 < rate < math.inf
            or not isinstance(f["junction"], str)
        ):
            raise ValueError("Invalid pedestrian burst")
        group, _ = pedestrians(
            folder,
            net,
            f"{seed}:burst:{index}",
            b - a,
            rate,
            0,
            junction_id=f["junction"],
        )
        for person in group:
            person.set("id", f"p{len(people)}")
            person.set("depart", str(int(person.get("depart")) + a))
            people.append(person)
        bursts.append({**f, "requested": len(group)})
    routes.extend(sorted(events + people, key=lambda v: int(v.get("depart"))))
    ET.indent(routes)
    ET.ElementTree(routes).write(folder / "traffic.rou.xml")
    detail = {
        "periods": report,
        "zone_order": ZONES if district else [],
        "zones": district.labels if district else {},
        "gates": gates,
        "reserved_flows": [
            {**f, "requested": n} for f, n in zip(flows, reserved, strict=True)
        ],
        "pedestrian_bursts": bursts,
    }
    (folder / "demand.json").write_text(json.dumps(detail, indent=2), encoding="utf-8")
    return {
        "vehicles": len(events),
        "peak_entry": gates[hot][0] if profile == "peak" else None,
        "pedestrians": len(people),
        "district_walks": long_walks,
        "drivers": dict(drivers),
        "vehicles_per_hour": vehicles_per_hour,
        "trip_types": dict(types),
    }

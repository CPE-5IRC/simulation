"""Mix local crossings with sidewalk-to-sidewalk trips routed by SUMO."""

import random
import xml.etree.ElementTree as ET


def pedestrians(folder, net, seed, duration, rate, district_share, *, junction_id=None):
    if not rate:
        return [], 0
    options = []
    for crossing in ET.parse(folder / "city.net.xml").findall(
        "edge[@function='crossing']"
    ):
        ids = crossing.get("crossingEdges").split()
        if len(ids) != 2:
            continue
        junction = crossing.get("id")[1:].rsplit("_c", 1)[0]
        if junction_id is not None and junction != junction_id:
            continue
        a, b = (net.getEdge(k) for k in ids)
        if b.getToNode().getID() == junction:
            a, b = b, a
        if a.getToNode().getID() != junction or b.getFromNode().getID() != junction:
            continue
        if a.allows("pedestrian") and b.allows("pedestrian"):
            options.append((a, b))
    if not options:
        raise ValueError("Pedestrians require crossings with two opposite sidewalks")
    clock = random.Random(f"ped-time:{seed}")
    rng = random.Random(f"ped-path:{seed}")
    district = random.Random(f"ped-district:{seed}")
    sidewalks = sorted(
        (e for e in net.getEdges() if e.allows("pedestrian")), key=lambda e: e.getID()
    )
    destinations = {}
    long_walks = 0
    result = []
    t = 0
    while (t := t + clock.expovariate(rate / 3600)) < duration:
        a, b = rng.choice(options)
        start = max(0, a.getLength() - 8)
        end = min(8, b.getLength() * 0.5)
        if rng.random() < 0.5:
            a, b, start, end = b, a, end, start
        if district.random() < district_share:
            if a not in destinations:
                endpoints = {a.getFromNode(), a.getToNode()}
                destinations[a] = [
                    e
                    for e in sidewalks
                    if e.getFromNode() not in endpoints
                    and e.getToNode() not in endpoints
                ]
            if destinations[a]:
                b = district.choice(destinations[a])
                start = a.getLength() / 2
                end = b.getLength() / 2
                long_walks += 1
        person = ET.Element(
            "person",
            id=f"p{len(result)}",
            depart=str(int(t)),
            departPos=str(round(start, 2)),
        )
        ET.SubElement(
            person,
            "walk",
            {"from": a.getID(), "to": b.getID(), "arrivalPos": str(round(end, 2))},
        )
        result.append(person)
    return result, long_walks

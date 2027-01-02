"""Connected city centre, radial suburbs and optional grade-separated expressway."""

import itertools
import math
from collections import Counter

from .layout import Layout, bypass


def outskirts(net, rng, n, unit):
    """Build a secondary road network beyond the motorway, with one exit per feeder."""
    previous = None
    for i in range(n):
        x, y = net.points[f"n{i}"]
        first = f"p{i}"
        net.points[first] = (
            x + rng.uniform(-0.12, 0.12) * unit,
            y + rng.uniform(0.95, 1.25) * unit,
        )
        net.streets[f"n{i}", first] = True
        last = f"q{i}"
        net.points[last] = (
            x + rng.uniform(-0.22, 0.22) * unit,
            y + rng.uniform(2.35, 2.8) * unit,
        )
        net.streets[first, last] = True
        net.gate(last, math.pi / 2 + rng.uniform(-0.2, 0.2), unit, True)
        if previous:
            # Connect neighbouring feeders at one or both levels.
            a, b = previous
            mode = rng.randrange(3)
            if mode != 1:
                net.streets[a, first] = False
            if mode != 0:
                net.streets[b, last] = False
        if i in (0, n - 1):
            direction = -1 if i == 0 else 1
            u, v = f"u{i}", f"v{i}"
            net.points[u] = (x + direction * unit * rng.uniform(1, 1.6), y + unit)
            net.points[v] = (x + direction * unit * rng.uniform(1, 1.6), y + 2.4 * unit)
            net.streets[first, u] = net.streets[u, v] = net.streets[v, last] = False
            net.gate(rng.choice([u, v]), math.pi if i == 0 else 0, unit, False)
        previous = first, last


def verify_interchanges(net, layout):
    """Check direct passenger movements, forbidding detours via other exits."""
    paths = []

    def check(nodes):
        ids = [f"{a}_{b}" for a, b in itertools.pairwise(nodes)]
        edges = [net.getEdge(k) for k in ids]
        for a, b in itertools.pairwise(edges):
            if not any(
                c.getFromLane().allows("passenger")
                and c.getToLane().allows("passenger")
                for c in a.getOutgoing().get(b, ())
            ):
                raise ValueError(
                    f"Missing interchange movement {a.getID()} -> {b.getID()}"
                )
        return ids

    feeders = {
        s[1:]: city
        for s, city in layout.streets
        if s.startswith("s") and city.startswith("c")
    }
    exits = {
        v
        for (u, v), role in layout.directed.items()
        if role == "ramp" and u.endswith("off")
    }
    if not exits or exits != {side + i for side in "sn" for i in feeders}:
        raise ValueError("Incomplete motorway access")
    for i, city in feeders.items():
        s = f"s{i}"
        north = f"n{i}"
        outside = next(
            a for a, b in layout.streets if b == f"q{i}" and a.startswith("g")
        )
        for node in (s, north):
            before = next(
                a
                for (a, b), role in layout.directed.items()
                if b == node + "off" and role == "express"
            )
            after = next(
                b
                for (a, b), role in layout.directed.items()
                if a == node + "on" and role == "express"
            )
            check([before, node + "off", node])
            check([node, node + "on", after])
            for dest, route in (
                ("city", ([north] if node == north else []) + [s, city]),
                (
                    "outside",
                    ([s] if node == s else []) + [north, f"p{i}", f"q{i}", outside],
                ),
            ):
                ids = check([node + "off", *route])
                check([*reversed(route), node + "on"])
                paths.append({"exit": node, "destination": dest, "edges": ids})
    return paths


def metropolis(rng, cols, rows, lo, hi, interchanges, river):
    if min(cols, rows) < 3 or (interchanges and interchanges > (cols + 1) // 2):
        raise ValueError(
            "Use a core of at least 3x3 with one interchange per two columns at most"
        )
    if river and interchanges:
        raise ValueError("Choose either river or interchanges")
    unit = (lo + hi) / 2
    pitch = rng.uniform(0.72, 0.88) * unit
    net = Layout()
    if interchanges:
        # Keep the existing motorway geometry. Replace south entrances with
        # through avenues to the centre, preserving both express gate pairs.
        n = interchanges
        span = pitch * (cols - 1) / (n - 1) / 2.4 if n > 1 else unit
        net = bypass(rng, n, span, span, south_gates=False, north_gates=False)
        offset = (cols - 1) * pitch / 2 - (n - 1) * 1.2 * span
        net.points = {
            k: (x + offset, y + span / 2 + 1.6 * unit)
            for k, (x, y) in net.points.items()
        }
        for i in range(n):
            col = round(i * (cols - 1) / (n - 1)) if n > 1 else cols // 2
            net.streets[f"s{i}", f"c{col}r0"] = True

    def core(i, j):
        return f"c{i}r{j}"

    def noise():
        return rng.uniform(-0.08, 0.08) * pitch

    # Keep two-way boulevards and vary which local streets are one-way.
    avenue, boulevard = rng.randrange(1, cols - 1), rng.randrange(1, rows - 1)
    permeability = rng.uniform(0.52, 0.96)
    slant = 0 if river else rng.uniform(-0.22, 0.22)
    bank = cols // 2
    y = 0
    for j in range(rows):
        if j:
            y -= pitch * rng.uniform(0.78, 1.35)
        for i in range(cols):
            k = core(i, j)
            net.points[k] = ((i + slant * j) * pitch + noise(), y + noise())
            if i:
                a = core(i - 1, j)
                if river and i == bank:
                    if j == boulevard:
                        net.bridge = (a, k)
                        net.streets[a, k] = True
                elif j not in (0, boulevard, rows - 1):
                    # Merge adjacent blocks without cutting the north-south
                    # streets or the continuous east-west boulevard.
                    if rng.random() < permeability:
                        if rng.random() < 0.65:
                            net.link(*((a, k) if j % 2 else (k, a)), "local")
                        else:
                            net.streets[a, k] = False
                else:
                    net.streets[a, k] = j == boulevard
            if j:
                net.streets[core(i, j - 1), k] = i == avenue

    # Expand each frontage independently. Missing links form T junctions,
    # with a continuous collector at the far end of each district.
    def grow(label, front, depth, heading, main, density):
        dx, dy = math.cos(heading), math.sin(heading)
        mid = (len(front) - 1) / 2
        flare = rng.uniform(0.28, 0.47)
        bend = rng.uniform(-0.15, 0.15)
        ends = []
        previous = front
        for level in range(1, depth + 1):
            band = []
            for i, origin in enumerate(front):
                x, y = net.points[origin]
                t = (i - mid) / mid
                along = level * unit * (1.27 - 0.18 * t * t)
                across = unit * level * (flare * t + bend * level / depth)
                if river and label == "d":
                    across = unit * level * flare * (i - bank + 0.5) / mid
                # West and east frontages both run north to south.
                if label != "d" and t < 0:
                    across *= min(1, 1.4 / depth)
                if label == "e":
                    across = -across
                k = f"{label}{level}r{i}"
                net.points[k] = (
                    x + dx * along - dy * across + noise(),
                    y + dy * along + dx * across + noise(),
                )
                band.append(k)
                net.streets[previous[i], k] = i == main
                bridge_gap = river and label == "d" and i == bank and level < depth
                if i and not bridge_gap and (level == depth or rng.random() < density):
                    net.streets[band[i - 1], k] = level == depth and depth > 1
            previous = band
            ends.append(band[-1])
        for i in sorted({main, 0 if label != "d" else rng.choice([0, len(front) - 1])}):
            net.gate(band[i], heading, unit, i == main)
        return ends

    depth = rng.randint(2, max(2, (cols + rows) // 2))
    grow(
        "d", [core(i, rows - 1) for i in range(cols)], depth, -math.pi / 2, avenue, 0.55
    )
    limit = rng.choice([None, None, "e", "w"])
    for label, col, heading in (("w", 0, math.pi), ("e", cols - 1, 0)):
        if label == limit:
            net.gate(core(col, boulevard), heading, unit, True)
            continue
        wing = grow(
            label,
            [core(col, j) for j in range(rows)],
            rng.randint(max(1, depth - 2), depth + 1),
            heading,
            boulevard,
            rng.uniform(0.25, 0.8),
        )
        # A diagonal distributor crosses a variable number of orbital streets.
        x, y = net.points[core(col, rows - 1)]
        previous = None
        for level in range(1, min(depth, len(wing)) + 1):
            outer = level == min(depth, len(wing))
            if not outer and rng.random() < 0.35:
                continue
            a, b = (
                wing[-1 if outer else level - 1],
                f"d{depth if outer else level}r{col}",
            )
            k = f"{label}bend{level}"
            radius = unit * 0.91 * level
            net.points[k] = (x + (-1 if not col else 1) * radius, y - radius)
            net.streets[a, k] = net.streets[k, b] = outer
            if previous:
                net.streets[previous, k] = False
            previous = k

    if interchanges:
        outskirts(net, rng, interchanges, unit)
        # A smooth bend shared by the two carriageways and their approaches.
        phase = rng.uniform(0, math.tau)
        net.points = {
            k: (x, y + 0.55 * unit * math.sin(phase + x / (2.3 * unit)))
            for k, (x, y) in net.points.items()
        }
    else:
        for col in sorted({0, avenue, cols - 1}):
            net.gate(core(col, 0), math.pi / 2, unit, col == avenue)
    degree = Counter(k for pair in net.streets for k in pair)
    net.uncontrolled.update(k for k in net.junctions if degree[k] < 3)
    return net

"""Draw undirected streets before choosing their directions or compiling to SUMO."""

import math
import random
from collections import Counter
from dataclasses import dataclass, field


@dataclass
class Layout:
    points: dict[str, tuple[float, float]] = field(default_factory=dict)
    streets: dict[tuple[str, str], bool] = field(default_factory=dict)
    gates: list[tuple[str, str]] = field(default_factory=list)
    bridge: tuple[str, str] | None = None
    directed: dict[tuple[str, str], str] = field(default_factory=dict)
    uncontrolled: set[str] = field(default_factory=set)
    axis: tuple[int, int] | None = None

    def link(self, a, b, kind):
        self.streets[a, b] = kind == "express"
        self.directed[a, b] = kind

    def gate(self, node, angle, length, main):
        x, y = self.points[node]
        g = f"g{len(self.gates)}"
        self.points[g] = (x + length * math.cos(angle), y + length * math.sin(angle))
        self.streets[g, node] = main
        self.gates.append((f"{g}_{node}", f"{node}_{g}"))

    @property
    def junctions(self):
        return [k for k in self.points if not k.startswith("g")]


def bypass(rng, n, lo, hi, *, south_gates=True, north_gates=True):
    """Unrolled length of ring road. Each cross street spans both carriageways."""
    layout = Layout()
    span = rng.uniform(lo, hi)
    pitch = 2.4 * span
    for i in range(n):
        x = i * pitch
        layout.streets[f"s{i}", f"n{i}"] = True
        for side, d in (("s", 1), ("n", -1)):
            node = f"{side}{i}"
            layout.points[node] = (x, -d * span * 0.5)
            if (side == "s" and south_gates) or (side == "n" and north_gates):
                layout.gate(node, -d * math.pi / 2, rng.uniform(lo, hi), True)
            off, on = f"{node}off", f"{node}on"
            layout.points[off] = (x - d * 0.75 * span, -d * 9)
            layout.points[on] = (x + d * 0.75 * span, -d * 9)
            layout.uncontrolled.update([off, on])
            layout.link(off, node, "ramp")
            layout.link(node, on, "ramp")
            layout.link(off, on, "express")
            if 0 <= i - d < n:
                layout.link(f"{side}{i - d}on", off, "express")
    for i, d in ((0, 1), (n - 1, -1)):
        a, b = f"g{len(layout.gates)}in", f"g{len(layout.gates)}out"
        start, end = (f"s{i}", f"n{i}") if d == 1 else (f"n{i}", f"s{i}")
        x = i * pitch - d * (0.75 * span + hi)
        layout.points[a] = (x, -d * 9)
        layout.points[b] = (x, d * 9)
        layout.link(a, start + "off", "express")
        layout.link(end + "on", b, "express")
        layout.gates.append((f"{a}_{start}off", f"{end}on_{b}"))
    layout.axis = (len(layout.gates) - 2, len(layout.gates) - 1)
    return layout


def special(kind, rng, n, lo, hi):
    layout = Layout()
    step = rng.uniform(lo, hi)
    if kind == "roundabout":
        radius = step / (2 * math.sin(math.pi / n))
        for i in range(n):
            angle = i * math.tau / n
            k = f"r{i}"
            layout.points[k] = (radius * math.cos(angle), radius * math.sin(angle))
            layout.link(k, f"r{(i + 1) % n}", "circle")
            layout.gate(k, angle, rng.uniform(lo, hi), False)
        return layout
    # Gated arterial, with alternating side streets or connected residential blocks.
    for i in range(n):
        k = f"b{i}"
        layout.points[k] = (i * step, 0)
        if i:
            layout.streets[f"b{i - 1}", k] = True
    layout.gate("b0", math.pi, step, True)
    layout.gate(f"b{n - 1}", 0, step, True)
    layout.axis = (0, 1)
    for i in range(n):
        k = f"b{i}"
        for sign in (-1, 1):
            angle = sign * math.pi / 2
            if kind == "boulevard" or (kind == "mixed" and sign == -1):
                layout.gate(k, angle, rng.uniform(lo, hi), False)
            elif kind == "mixed" or sign == (-1) ** i:
                j = f"h{i}"
                layout.points[j] = (i * step, sign * step)
                layout.streets[k, j] = False
                layout.gate(j, angle, rng.uniform(lo, hi), False)
                if kind == "mixed" and i:
                    layout.streets[f"h{i - 1}", j] = False
                if kind == "residential" or i in (0, n - 1):
                    west = i == 0 if kind == "mixed" else i % 2 == 0
                    layout.gate(j, math.pi if west else 0, lo, False)
    return layout


def radial(rng, arms, rings, lo, hi, main_roads):
    # Bound the chords of the outer ring as well as each radial section.
    chord = 2 * math.sin(math.pi / arms)
    limit = min(hi, hi / (rings * chord))
    if limit < lo:
        raise ValueError(
            "Increase max_road_length or reduce rings for this radial layout"
        )
    layout = Layout()
    layout.points["hub"] = (0, 0)
    offset = rng.random() * math.tau
    radius = 0
    angles = [offset + math.tau * i / arms for i in range(arms)]
    for j in range(1, rings + 1):
        radius += rng.uniform(lo, limit)
        for i, angle in enumerate(angles):
            k = f"r{j}a{i}"
            layout.points[k] = (radius * math.cos(angle), radius * math.sin(angle))
            prev = "hub" if j == 1 else f"r{j - 1}a{i}"
            layout.streets[prev, k] = i < main_roads
            layout.streets[k, f"r{j}a{(i + 1) % arms}"] = False
            if j == rings:
                layout.gate(k, angle, rng.uniform(lo, hi), i < main_roads)
    return layout


def rectangular(rng, kind, cols, rows, n, lo, hi, main_roads):
    layout = Layout()
    rough = kind in ("irregular", "downtown")
    margin = min(8, (hi - lo) / 8, lo / 10) if rough else 0

    def positions(size):
        p = [0]
        for _ in range(size - 1):
            p.append(p[-1] + rng.uniform(lo + 3 * margin, hi - 3 * margin))
        return p

    xs, ys = positions(cols), positions(rows)
    cells = {(i % cols, i // cols): f"n{i % cols}x{i // cols}" for i in range(n)}
    axes = [(axis, i) for axis, size in enumerate((rows, cols)) for i in range(size)]
    axes.sort(key=lambda a: (abs(a[1] - (rows if a[0] == 0 else cols) // 2), a[0]))
    main = set(axes[:main_roads])
    cut = set()
    channel = cols // 2
    for (x, y), k in cells.items():
        layout.points[k] = (
            xs[x] + rng.uniform(-margin, margin),
            ys[y] + rng.uniform(-margin, margin),
        )
        for dx, dy in [(1, 0), (-1, 0), (0, 1), (0, -1)]:
            avenue = (0, y) in main if dx else (1, x) in main
            other = cells.get((x + dx, y + dy))
            if other is None:
                layout.gate(k, math.atan2(dy, dx), rng.uniform(lo, hi), avenue)
            elif dx == 1:
                if kind == "river" and x + 1 == channel:
                    if y != rows // 2:
                        continue
                    layout.bridge = (k, other)
                    avenue = True
                layout.streets[k, other] = avenue
            elif dy == 1:
                # A continuous first column keeps even a partial final row connected.
                if (
                    rough
                    and x > 0
                    and not avenue
                    and k not in cut
                    and rng.random() < 0.42
                ):
                    cut.add(other)
                else:
                    layout.streets[k, other] = avenue
    return layout


def districts(rng, cols, rows, lo, hi, main_roads):
    """Connected blocks with offset axes, a dense core and sparser side streets."""
    if min(cols, rows) < 3 or main_roads > cols + rows:
        raise ValueError("Districts require at least three rows and columns")
    layout = Layout()
    axes = [(0, i) for i in range(rows)] + [(1, i) for i in range(cols)]
    core = (rng.randrange(1, cols - 1), rng.randrange(1, rows - 1))
    main = [(0, core[1]), (1, core[0])]
    rng.shuffle(main)
    remaining = [a for a in axes if a not in main]
    rng.shuffle(remaining)
    main = set((main + remaining)[:main_roads])
    margin = min(lo / 5, (hi - lo) / 6)

    def offsets(n):
        centers, shift = [0.0], [0.0]
        for _ in range(n - 1):
            centers.append(centers[-1] + rng.uniform(lo + margin, hi - 2 * margin))
            shift.append(shift[-1] + rng.uniform(-margin, margin))
        return centers, shift

    xs, yshear = offsets(cols)
    ys, xshear = offsets(rows)
    cells = {(x, y): f"n{x}x{y}" for y in range(rows) for x in range(cols)}
    for (x, y), k in cells.items():
        layout.points[k] = (xs[x] + xshear[y], ys[y] + yshear[x])
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            other = cells.get((x + dx, y + dy))
            arterial = ((0, y) if dx else (1, x)) in main
            if other is None:
                layout.gate(k, math.atan2(dy, dx), rng.uniform(lo, hi), arterial)
            elif dx + dy == 1:
                layout.streets[k, other] = arterial
    candidates = [
        (a, b)
        for (a, b), arterial in layout.streets.items()
        if not arterial and not a.startswith("g")
    ]
    rng.shuffle(candidates)
    graph = {k: set() for k in cells.values()}
    for a, b in layout.streets:
        if a in graph:
            graph[a].add(b)
            graph[b].add(a)
    protected = {
        k for (x, y), k in cells.items() if abs(core[0] - x) + abs(core[1] - y) <= 1
    }
    for a, b in candidates:
        if (
            a in protected
            or b in protected
            or min(len(graph[a]), len(graph[b])) <= 2
            or rng.random() > 0.48
        ):
            continue
        graph[a].remove(b)
        graph[b].remove(a)
        seen = {a}
        todo = [a]
        while todo and b not in seen:
            fresh = graph[todo.pop()] - seen
            seen.update(fresh)
            todo.extend(fresh)
        if b in seen:
            del layout.streets[a, b]
            protected.update((a, b))
        else:
            graph[a].add(b)
            graph[b].add(a)
    return layout


def draw(
    *,
    seed,
    topology=None,
    cols=None,
    rows=None,
    intersections=None,
    irregular=None,
    min_road_length=50,
    max_road_length=250,
    main_roads=2,
    arms=5,
    rings=None,
    interchanges=None,
    river=False,
):
    if type(river) is not bool or river and topology != "metropolis":
        raise ValueError("river option requires metropolis")
    if irregular is not None and (type(irregular) is not bool or topology is not None):
        raise ValueError("Choose topology or irregular")
    kind = topology if topology is not None else ("irregular" if irregular else "grid")
    if interchanges is not None and kind not in ("bypass", "metropolis"):
        raise ValueError("interchanges requires bypass or metropolis")
    if kind not in (
        "isolated",
        "corridor",
        "grid",
        "irregular",
        "downtown",
        "districts",
        "metropolis",
        "river",
        "radial",
        "boulevard",
        "residential",
        "mixed",
        "roundabout",
        "bypass",
        "crossing",
    ):
        raise ValueError("Unknown topology")
    for number in (cols, rows, intersections, rings, arms, interchanges):
        if number is not None and (type(number) is not int or number < 1):
            raise ValueError("Positive integer expected")
    lo, hi = min_road_length, max_road_length
    if not 40 <= lo <= hi or not math.isfinite(hi):
        raise ValueError("Invalid centre-to-centre lengths")
    if type(main_roads) is not int or main_roads < 0:
        raise ValueError("Invalid main_roads")
    rng = random.Random(seed)
    if kind == "metropolis":
        from .metropolis import metropolis

        if intersections or rings or arms != 5:
            raise ValueError("Use cols, rows and optional interchanges")
        return kind, metropolis(rng, cols or 5, rows or 4, lo, hi, interchanges, river)
    if kind == "crossing":
        if cols or rows or rings or intersections not in (1, None) or arms != 5:
            raise ValueError("A mid-block crossing has one signal")
        layout = Layout()
        layout.points["walk"] = (0, 0)
        for angle in (0, math.pi):
            layout.gate("walk", angle, rng.uniform(lo, hi), True)
        return kind, layout
    if kind in ("boulevard", "residential", "mixed", "roundabout", "bypass"):
        if cols or rows or rings or arms != 5:
            raise ValueError("Use intersections or interchanges for this layout")
        if kind == "bypass":
            if intersections:
                raise ValueError("Use interchanges for bypass")
            return kind, bypass(rng, interchanges or 3, lo, hi)
        n = intersections or (4 if kind == "roundabout" else 6)
        if n < 3 or (kind == "roundabout" and n > 8):
            raise ValueError(
                "At least three intersections, at most eight on a roundabout"
            )
        if kind in ("residential", "mixed"):
            if n < 6 or n % 2:
                raise ValueError("Expected an even count >= 6")
            n //= 2
        return kind, special(kind, rng, n, lo, hi)
    if kind == "radial":
        if cols or rows or arms not in (4, 5, 6) or main_roads > arms:
            raise ValueError("Use 4 to 6 arms for radial")
        rings = rings or ((intersections - 1) // arms if intersections else 2)
        if not rings or intersections and intersections != 1 + arms * rings:
            raise ValueError("Expected 1 + arms * rings intersections")
        return kind, radial(rng, arms, rings, lo, hi, main_roads)
    if rings is not None or arms != 5:
        raise ValueError("arms and rings require radial")
    if intersections is not None and (cols or rows):
        raise ValueError("Choose intersections or cols and rows")
    if kind == "isolated":
        if any(v not in (1, None) for v in (cols, rows, intersections)):
            raise ValueError("Expected one intersection")
        cols = rows = 1
    elif kind == "corridor":
        if rows not in (1, None):
            raise ValueError("Expected one row")
        cols, rows = intersections or cols or 6, 1
    elif intersections:
        cols = math.ceil(math.sqrt(intersections))
        rows = math.ceil(intersections / cols)
    if not cols or not rows or main_roads > cols + rows:
        raise ValueError("Invalid grid dimensions or main_roads")
    if kind == "districts":
        if intersections and intersections != cols * rows:
            raise ValueError("Districts require a complete rectangle")
        return kind, districts(rng, cols, rows, lo, hi, main_roads)
    if kind == "river" and (
        min(cols, rows) < 2 or intersections and intersections != cols * rows
    ):
        raise ValueError("River requires a complete rectangle at least 2 by 2")
    return kind, rectangular(
        rng, kind, cols, rows, intersections or cols * rows, lo, hi, main_roads
    )


def orient(layout, seed, ratio):
    """Keep both directions on gates, bridges and any street needed for reachability."""
    internal = [pair for pair in layout.streets if not pair[0].startswith("g")]
    rng = random.Random(f"orientation:{seed}")
    rng.shuffle(internal)
    outgoing = Counter(k for pair in layout.streets for k in pair)
    incoming = outgoing.copy()
    arcs = {pair for a, b in internal for pair in ((a, b), (b, a))}

    def connected(src, dst):
        seen = {src}
        todo = [src]
        while todo:
            node = todo.pop()
            if node == dst:
                return True
            for a, b in arcs:
                if a == node and b not in seen:
                    todo.append(b)
                    seen.add(b)
        return False

    removed = set()
    target = round(len(internal) * ratio)
    for a, b in internal:
        if len(removed) >= target:
            break
        if rng.random() < 0.5:
            a, b = b, a
        for u, v in [(a, b), (b, a)]:
            if outgoing[u] < 3 or incoming[v] < 3:
                continue
            arcs.remove((u, v))
            if connected(u, v):
                removed.add((u, v))
                outgoing[u] -= 1
                incoming[v] -= 1
                break
            arcs.add((u, v))
    return removed, target

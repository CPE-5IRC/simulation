"""Generated networks: a grid of four-way junctions. One junction is ``grid(1, 1)``."""

from __future__ import annotations

import math
from collections.abc import Iterator
from itertools import combinations, product

from .model import LANE_WIDTH, Conflict, Crosswalk, Edge, Junction, Movement, Network, Phase, Point

# Where each approach comes from: vehicles on N drive south.
_SIDES = {"N": (0.0, 1.0), "E": (1.0, 0.0), "S": (0.0, -1.0), "W": (-1.0, 0.0)}
_ORDER = ["N", "E", "S", "W"]
_OPPOSITE = {"N": "S", "S": "N", "E": "W", "W": "E"}


def _exit_side(approach: str, turn: str) -> str:
    # From the north, heading south: right is west, left is east.
    i = _ORDER.index(approach)
    return {"through": _OPPOSITE[approach], "right": _ORDER[(i - 1) % 4], "left": _ORDER[(i + 1) % 4]}[turn]


def _right(start: Point, end: Point, lanes: int) -> tuple[Point, Point]:
    """Middle of the lanes of a direction, on the right of the axis of the street."""
    way = math.dist(start, end)
    dx, dy = (end[0] - start[0]) / way, (end[1] - start[1]) / way
    half = LANE_WIDTH * lanes / 2
    return tuple((x + dy * half, y - dx * half) for x, y in (start, end))


def grid(
    rows: int = 1,
    cols: int = 1,
    *,
    spacing: float = 200.0,
    entry_length: float = 250.0,
    lanes: int = 2,
    speed: float = 50 / 3.6,
    protected_left: bool = False,
    plan_green: float = 30.0,
    crosswalks: bool = True,
    signalised: bool = True,
) -> Network:
    """Grid of ``rows`` x ``cols`` junctions with ``lanes`` lanes per direction.

    With two lanes or more, lane 0 goes through and right, the last lane goes through and left.
    ``protected_left`` keeps the last lane for left turns and gives them their own phases.
    """
    if protected_left and lanes < 2:
        raise ValueError("protected_left needs at least two lanes")
    size = 6.0 + 7.0 * lanes  # junction width, m
    edges, movements, conflicts, walks, junctions = [], [], [], [], []

    def name(r: int, c: int) -> str:
        return f"J{r}{c}" if rows * cols > 1 else "J"

    def inside(r: int, c: int) -> bool:
        return 0 <= r < rows and 0 <= c < cols

    incoming: dict[tuple[str, str], str] = {}
    outgoing: dict[tuple[str, str], str] = {}
    for r in range(rows):
        for c in range(cols):
            x, y = c * spacing, -r * spacing
            for side, (dx, dy) in _SIDES.items():
                r2, c2 = r - int(dy), c + int(dx)
                j = name(r, c)
                near = (x + dx * size / 2, y + dy * size / 2)
                if inside(r2, c2):
                    k = name(r2, c2)
                    eid = f"{k}>{j}"
                    length = spacing - size
                    far = (x + dx * (spacing - size / 2), y + dy * (spacing - size / 2))
                    edges.append(Edge(eid, lanes, length, speed, _right(far, near, lanes)))
                    incoming[j, side] = eid
                    outgoing[k, _OPPOSITE[side]] = eid
                else:
                    far = (x + dx * (entry_length + size / 2), y + dy * (entry_length + size / 2))
                    edges.append(Edge(f"in:{j}:{side}", lanes, entry_length, speed, _right(far, near, lanes)))
                    edges.append(Edge(f"out:{j}:{side}", lanes, entry_length, speed, _right(near, far, lanes)))
                    incoming[j, side] = f"in:{j}:{side}"
                    outgoing[j, side] = f"out:{j}:{side}"

    for r in range(rows):
        for c in range(cols):
            j = name(r, c)
            mine: dict[tuple[str, str], list[Movement]] = {}
            for a in _ORDER:
                axis = "NS" if a in "NS" else "EW"
                for turn in ("right", "through", "left"):
                    out = _exit_side(a, turn)
                    if turn == "right":
                        used = [0]
                    elif turn == "left":
                        used = [lanes - 1]
                    else:
                        used = list(range(lanes - 1 if protected_left else lanes))
                    length, v = {
                        "right": (max(8.0, size * 0.55), 20 / 3.6),
                        "through": (size, speed),
                        "left": (size * 1.05, 25 / 3.6),
                    }[turn]
                    group = f"{axis}-left" if protected_left and turn == "left" else axis
                    for lane in used:
                        mine.setdefault((a, turn), []).append(
                            Movement(
                                id=f"{j}:{a}:{turn}:{lane}",
                                junction=j,
                                from_edge=incoming[j, a],
                                from_lane=lane,
                                to_edge=outgoing[j, out],
                                to_lane=lane,
                                turn=turn,
                                length=length,
                                speed=v,
                                group=group if signalised else None,
                                crosswalk=f"{j}:walk:{out}" if crosswalks and turn != "through" else None,
                            )
                        )
            movements.extend(m for group in mine.values() for m in group)
            conflicts.extend(_conflicts(mine))
            if crosswalks:
                for a in _ORDER:
                    # The crosswalk over the north arm is used while east-west traffic is green.
                    group = ("walk-EW" if a in "NS" else "walk-NS") if signalised else None
                    walks.append(Crosswalk(f"{j}:walk:{a}", j, incoming[j, a], 7.0 * lanes, group))
            phases = []
            if signalised:
                for axis in ("NS", "EW"):
                    walk = (f"walk-{axis}",) if crosswalks else ()
                    phases.append(Phase(axis, (axis, *walk), plan_green))
                    if protected_left:
                        phases.append(Phase(f"{axis}-left", (f"{axis}-left",), max(8.0, plan_green / 3)))
            junctions.append(Junction(j, (c * spacing, -r * spacing), tuple(phases)))
    return Network(
        f"grid-{rows}x{cols}",
        tuple(edges),
        tuple(junctions),
        tuple(movements),
        tuple(conflicts),
        tuple(walks),
    )


def _conflicts(mine: dict[tuple[str, str], list[Movement]]) -> Iterator[Conflict]:
    """Crossing and merging pairs of one junction, with a strict priority inside each pair."""
    rank = {"through": 0, "right": 1, "left": 2}
    for ((a, ta), xs), ((b, tb), ys) in combinations(mine.items(), 2):
        if a == b:
            continue  # same approach: vehicles diverge
        for x, y in product(xs, ys):
            merge = (x.to_edge, x.to_lane) == (y.to_edge, y.to_lane)
            if merge or _cross(a, ta, b, tb):
                first, second = (x, y) if (rank[ta], a) <= (rank[tb], b) else (y, x)
                yield Conflict(yields=second.id, over=first.id)


def _cross(a: str, ta: str, b: str, tb: str) -> bool:
    if "right" in (ta, tb):
        return False  # a right turn hugs the kerb, it only merges
    if _OPPOSITE[a] == b:
        return (ta == "left") != (tb == "left")  # opposite left turns pass in front of each other
    return True

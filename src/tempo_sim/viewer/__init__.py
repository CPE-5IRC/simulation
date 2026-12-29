"""Records cities and replays them in a single HTML file, side by side when there are several.

The file needs neither a server nor the network. Several recordings must share the same streets.
"""

from __future__ import annotations

import base64
import gzip
import json
from pathlib import Path

import numpy as np

from ..geometry import lane_shape, path
from ..network.compiled import CompiledNetwork
from ..simulation import Simulation

ASSETS = Path(__file__).parent / "assets"


class Recorder:
    """Keeps the exact state of one city. Call :meth:`capture` at a regular pace."""

    def __init__(self, sim: Simulation, label: str, city: int = 0) -> None:
        self.sim, self.label, self.city = sim, label, city
        self._frames: list[dict[str, np.ndarray]] = []

    def capture(self) -> None:
        s = self.sim.snapshot(self.city)
        m = {k: float(v[self.city]) for k, v in self.sim.metrics().items()}
        stats = [
            float(self.sim.time[self.city]),
            float((s["speed"] < 1.0).sum()) + m["outside"],
            (m["delay"] + m["outside_time"]) / max(m["entered"] + m["outside"], 1.0),
            m["arrived"],
        ]
        lights = [s["light"][j, : len(groups)] for j, groups in enumerate(self.sim.compiled.group_ids)]
        self._frames.append({
            "uid": s["uid"].astype("<u4"),
            "element": s["element"].astype("<u2"),
            "position": np.round(s["pos"] * 10).clip(0, 65535).astype("<u2"),
            "speed": np.round(s["speed"] * 10).clip(0, 255).astype("u1"),
            "length": np.round(s["length"] * 10).clip(0, 255).astype("u1"),
            "crosswalk": s["crosswalk"].astype("<u2"),
            "walked": np.round((s["walked"] + 1) * 5).clip(0, 255).astype("u1"),
            "light": np.concatenate(lights).astype("u1") if lights else np.zeros(0, "u1"),
            "stats": np.array(stats, "<f4"),
        })  # fmt: skip

    def pack(self) -> dict:
        """Label, number of items per frame, and every array one after the other, compressed."""
        names = list(self._frames[0])
        return {
            "label": self.label,
            "vehicles": [len(f["uid"]) for f in self._frames],
            "walkers": [len(f["crosswalk"]) for f in self._frames],
            "data": {n: _compress(np.concatenate([f[n] for f in self._frames])) for n in names},
        }


def _compress(array: np.ndarray) -> str:
    return base64.b64encode(gzip.compress(array.tobytes(), mtime=0)).decode()


def scene(city: CompiledNetwork) -> dict:
    """What does not move, in metres. Elements and signal groups are in the order of the simulation."""
    net = city.network
    movements = {m.id: m for m in net.movements}
    edges = {e.id: e for e in net.edges}
    group = {}
    for j, names in zip(net.junctions, city.group_ids, strict=True):
        for g in names:
            group[j.id, g] = len(group)
    lights = {(m.from_edge, m.from_lane, m.turn): group[m.junction, m.group] for m in net.movements if m.group}
    ends = {m.from_edge: m.junction for m in net.movements}

    def points(shape: np.ndarray) -> list[list[float]]:
        return np.round(shape, 1).tolist()

    return {
        "name": net.id,
        "streets": [
            {"name": e.name, "main": e.kind in ("primary", "secondary"), "lanes": e.lanes, "speed": e.speed,
             "shape": points(np.array(e.shape))}
            for e in net.edges
        ],
        "elements": [
            *({"street": k, "length": e.length, "shape": points(lane_shape(e, lane))}
              for k, e in enumerate(net.edges) for lane in range(e.lanes)),
            *({"length": m.length, "shape": points(path(m, edges))} for m in map(movements.get, city.movement_ids)),
        ],
        "lights": [
            {"at": points(lane_shape(edges[e], lane))[-2:], "turn": turn, "group": g}
            for (e, lane, turn), g in lights.items()
        ],
        "crosswalks": [
            {"at": points(np.array(edges[c.edge].shape))[-2:] if ends.get(c.edge) == c.junction
             else points(np.array(edges[c.edge].shape))[1::-1],
             "length": c.length, "lanes": edges[c.edge].lanes, "group": group.get((c.junction, c.group), -1)}
            for c in net.crosswalks
        ],
    }  # fmt: skip


def write(file: str | Path, recorders: list[Recorder], title: str, note: str = "") -> None:
    """Writes the replay. ``note`` says how the recording was made."""
    data = {
        "title": title,
        "note": note,
        "scene": scene(recorders[0].sim.compiled),
        "recordings": [r.pack() for r in recorders],
    }
    Path(file).write_text(fill((ASSETS / "viewer.html").read_text(), data))


def fill(page: str, data: dict) -> str:
    """Puts the data, the fonts and the logo in a page, so that it needs no other file."""
    for name in ("Gabarito-Bold", "Figtree-Medium", "DMMono-Regular"):
        page = page.replace(f"{{{{{name}}}}}", base64.b64encode((ASSETS / f"{name}.woff2").read_bytes()).decode())
    page = page.replace("{{logo}}", (ASSETS / "logo-inverse.svg").read_text())
    return page.replace("{{data}}", json.dumps(data, separators=(",", ":")).replace("<", "\\u003c"))

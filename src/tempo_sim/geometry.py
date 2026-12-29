"""Shapes of streets and paths, in metres. Angles are in degrees, counted anticlockwise.

The shape of an edge is the middle of its own lanes, not of the whole street.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .network.model import LANE_WIDTH, Edge, Movement


@dataclass(frozen=True)
class Projection:
    """Longitude and latitude to metres around the centre of a box (south, west, north, east)."""

    bbox: tuple[float, float, float, float]

    def __call__(self, lon: float, lat: float) -> tuple[float, float]:
        south, west, north, east = self.bbox
        middle = (south + north) / 2
        scale = 111_320.0
        return (lon - (west + east) / 2) * scale * math.cos(math.radians(middle)), (lat - middle) * scale

    def contains(self, lon: float, lat: float) -> bool:
        south, west, north, east = self.bbox
        return south <= lat <= north and west <= lon <= east


def distances(points: np.ndarray) -> np.ndarray:
    """Distance of every vertex from the start."""
    return np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))])


def along(points: np.ndarray, at: np.ndarray) -> np.ndarray:
    """Points of a polyline at the given distances from its start."""
    known = distances(points)
    return np.column_stack([np.interp(at, known, points[:, k]) for k in (0, 1)])


def cut(points: np.ndarray, start: float, end: float) -> np.ndarray:
    """Removes ``start`` and ``end`` metres at the two ends, and the vertices within 0.5 m of them."""
    at = distances(points)
    stop = at[-1] - end
    return along(points, np.array([start, *at[(at > start + 0.5) & (at < stop - 0.5)], stop]))


def shift(points: np.ndarray, offset: float) -> np.ndarray:
    """Moves a polyline ``offset`` metres to its right."""
    way = np.gradient(points, axis=0)
    way /= np.linalg.norm(way, axis=1, keepdims=True)
    return points + offset * np.column_stack([way[:, 1], -way[:, 0]])


def heading(shape, *, end: bool, over: float = 15.0) -> float:
    """Direction of travel at the start or at the end, averaged over a few metres."""
    points = np.asarray(shape, float)
    total = distances(points)[-1]
    at = np.array([max(0.0, total - over), total] if end else [0.0, min(over, total)])
    (x0, y0), (x1, y1) = along(points, at)
    return math.degrees(math.atan2(y1 - y0, x1 - x0))


def turn_angle(a: float, b: float) -> float:
    """Change of heading between -180 and 180, positive to the left."""
    return (b - a + 180.0) % 360.0 - 180.0


def project(points: np.ndarray, x: float, y: float) -> tuple[float, float]:
    """Distance from a point to a polyline, and what remains from there to its end."""
    a, d = points[:-1], np.diff(points, axis=0)
    size = np.maximum((d**2).sum(1), 1e-9)
    t = np.clip((([x, y] - a) * d).sum(1) / size, 0, 1)
    gap = np.linalg.norm(a + t[:, None] * d - [x, y], axis=1)
    k = int(gap.argmin())
    at = distances(points)
    return float(gap[k]), float(at[-1] - at[k] - t[k] * math.sqrt(size[k]))


def lane_shape(edge: Edge, lane: int) -> np.ndarray:
    """Middle of a lane, lane 0 on the right."""
    return shift(np.array(edge.shape), LANE_WIDTH * ((edge.lanes - 1) / 2 - lane))


def lane_end(edge: Edge, lane: int, *, end: bool) -> tuple[float, float]:
    """Middle of a lane at the start or at the end of an edge."""
    x, y = edge.shape[-1 if end else 0]
    a = math.radians(heading(edge.shape, end=end) - 90.0)
    offset = LANE_WIDTH * ((edge.lanes - 1) / 2 - lane)
    return x + offset * math.cos(a), y + offset * math.sin(a)


def path(m: Movement, edges: dict[str, Edge]) -> np.ndarray:
    """Curve followed through the junction, one point per metre."""
    a, b = edges[m.from_edge], edges[m.to_edge]
    p, q = np.array(lane_end(a, m.from_lane, end=True)), np.array(lane_end(b, m.to_lane, end=False))
    reach = 0.4 * math.dist(p, q)
    ha, hb = (math.radians(heading(e.shape, end=k)) for e, k in ((a, True), (b, False)))
    c = p + reach * np.array([math.cos(ha), math.sin(ha)])
    d = q - reach * np.array([math.cos(hb), math.sin(hb)])
    t = np.linspace(0, 1, 13)[:, None]
    curve = (1 - t) ** 3 * p + 3 * (1 - t) ** 2 * t * c + 3 * (1 - t) * t**2 * d + t**3 * q
    return along(curve, np.arange(0.0, distances(curve)[-1] + 1.0))

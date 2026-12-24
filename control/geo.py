"""
Map maths for the offline map. No tiles and no internet: the map is drawn
from config.yaml in Kestrel's own frame, (north, east) metres from take-off.

Screen convention: north is up, east is right. Qt's y grows downward, so a
scene point is (x=east, y=-north).
"""
from __future__ import annotations

import math
from collections import deque


def to_scene(north: float, east: float) -> tuple[float, float]:
    return east, -north


def bounds(points, margin: float = 10.0, min_size: float = 40.0):
    """(x, y, w, h) of a scene rectangle around (north, east) points, padded
    by `margin` metres and at least `min_size` across so a tiny site isn't
    zoomed to absurdity. Includes home (0, 0)."""
    pts = [to_scene(n, e) for n, e in points] + [(0.0, 0.0)]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    x0, x1, y0, y1 = min(xs) - margin, max(xs) + margin, min(ys) - margin, max(ys) + margin
    if x1 - x0 < min_size:
        c = (x0 + x1) / 2
        x0, x1 = c - min_size / 2, c + min_size / 2
    if y1 - y0 < min_size:
        c = (y0 + y1) / 2
        y0, y1 = c - min_size / 2, c + min_size / 2
    return x0, y0, x1 - x0, y1 - y0


def grid_step(span_m: float) -> float:
    """A round grid spacing (1, 2, 5 x 10^n) giving roughly 5-10 lines."""
    raw = max(span_m, 1e-6) / 8
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag


class Trail:
    """The drone's recent path. Drops points closer than min_step_m to the last
    one (a hovering drone shouldn't fill the buffer) and keeps at most max_points."""

    def __init__(self, max_points: int = 600, min_step_m: float = 0.5):
        self.points: deque[tuple[float, float]] = deque(maxlen=max_points)
        self.min_step_m = min_step_m

    def add(self, north: float, east: float) -> bool:
        if self.points and math.dist(self.points[-1], (north, east)) < self.min_step_m:
            return False
        self.points.append((north, east))
        return True

    def clear(self) -> None:
        self.points.clear()

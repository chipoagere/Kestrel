"""
Maths for a fence made of GPS pins: GPS to metres and back, and the flight
path that stays a safety gap inside the fence.

Points are (north, east) in metres, as everywhere else in Kestrel. No files,
no screen and no drone here, so every sum can be tested on its own.
"""
from __future__ import annotations

import math

from . import geometry
from .geometry import Point

# The shape of the Earth that GPS uses (WGS84): slightly flattened, so the
# distance from its centre to the equator is more than to the poles.
EQUATOR_M = 6378137.0
FLATTENING = 1 / 298.257223563
E2 = FLATTENING * (2 - FLATTENING)


def _xyz(lat: float, lon: float) -> tuple[float, float, float]:
    """A place on the ground as metres from the centre of the Earth."""
    la, lo = math.radians(lat), math.radians(lon)
    r = EQUATOR_M / math.sqrt(1 - E2 * math.sin(la) ** 2)
    return r * math.cos(la) * math.cos(lo), r * math.cos(la) * math.sin(lo), r * (1 - E2) * math.sin(la)


class LocalFrame:
    """A flat sheet of metres laid on the Earth at one place.

    Good to a few millimetres on a site 10 km wide. The simpler formula used
    elsewhere treats the Earth as a ball, and is about 55 m out over 10 km."""

    def __init__(self, lat: float, lon: float):
        self.lat, self.lon = lat, lon
        self._at = _xyz(lat, lon)
        la, lo = math.radians(lat), math.radians(lon)
        # Which way north and east point, seen from the Earth's centre.
        self._north = (-math.sin(la) * math.cos(lo), -math.sin(la) * math.sin(lo), math.cos(la))
        self._east = (-math.sin(lo), math.cos(lo), 0.0)

    def to_metres(self, lat: float, lon: float) -> Point:
        away = [a - b for a, b in zip(_xyz(lat, lon), self._at)]
        return (sum(a * b for a, b in zip(away, self._north)),
                sum(a * b for a, b in zip(away, self._east)))

    def to_latlon(self, north: float, east: float) -> tuple[float, float]:
        # Guess, see how many metres out the guess is, correct it, repeat.
        # Each round is hundreds of times closer, so a few are plenty.
        lat, lon = self.lat, self.lon
        for _ in range(6):
            n, e = self.to_metres(lat, lon)
            lat += math.degrees((north - n) / EQUATOR_M)
            lon += math.degrees((east - e) / (EQUATOR_M * math.cos(math.radians(lat))))
        return lat, lon


def loop_length(points: list[Point]) -> float:
    """All the way round and back to the first point."""
    return sum(math.dist(p, points[(i + 1) % len(points)]) for i, p in enumerate(points))


# ---------- the flight path: the fence, moved inwards ----------

def _signed_area(poly: list[Point]) -> float:
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1])) / 2


def inset(fence: list[Point], gap: float) -> list[list[Point]]:
    """Routes that are at least `gap` metres inside the fence everywhere.

    Usually one. None means there's no room. Two or more means the site has a
    neck too narrow to fly through, which cuts the route into parts.

    How: slide every side of the fence inwards by the gap. The slid lines run
    past each other at the corners, so cut them wherever they cross, throw away
    every piece that is too near the fence, and join up what is left."""
    poly = [p for i, p in enumerate(fence) if math.dist(p, fence[i - 1]) > 1e-6]
    if len(poly) < 3 or not geometry.is_simple_polygon(poly):
        return []
    if _signed_area(poly) < 0:
        poly.reverse()                  # always the same way round, so "inwards" is one side
    lines, caps = _slide(poly, gap)
    pieces = [piece for i, line in enumerate(lines) for piece in _cut(line, lines[:i] + lines[i + 1:])]

    def far_enough(a: Point, b: Point) -> bool:
        mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        return (geometry.point_in_polygon(mid, poly)
                and geometry.distance_to_boundary(mid, poly) >= gap - 1e-6
                and not any(_well_inside(mid, c) for c in caps))

    loops = [_tidy(loop) for loop in _join([p for p in pieces if far_enough(*p)])]
    loops = [loop for loop in loops if len(loop) >= 3 and geometry.polygon_area(loop) > 1.0]
    # Check the answer itself, not just the method.
    if any(_closest(loop, poly) < gap - 0.01 for loop in loops):
        return []
    return loops


def _slide(poly: list[Point], gap: float):
    """The sides moved inwards, plus short lines going round any corner that
    sticks into the site. Also the area each of those corners keeps clear."""
    n, lines, caps = len(poly), [], []
    way = []                            # each side's direction, one metre long
    for i, a in enumerate(poly):
        b = poly[(i + 1) % n]
        d = math.dist(a, b)
        way.append(((b[0] - a[0]) / d, (b[1] - a[1]) / d))

    def inwards(p: Point, w: Point, by: float = gap) -> Point:
        return p[0] - w[1] * by, p[1] + w[0] * by

    for i, a in enumerate(poly):
        b = poly[(i + 1) % n]
        lines.append((inwards(a, way[i]), inwards(b, way[i])))
        nxt = way[(i + 1) % n]
        turn = math.atan2(way[i][0] * nxt[1] - way[i][1] * nxt[0], way[i][0] * nxt[0] + way[i][1] * nxt[1])
        if turn >= -1e-9:
            continue                    # an ordinary corner: the slid lines simply cross
        # This corner points into the site. Go round it in straight steps,
        # each turning 90 degrees at most, staying outside the gap's circle.
        steps = math.ceil(-turn / (math.pi / 2) - 1e-9)
        part = turn / steps
        round_it = [inwards(b, way[i])]
        for k in range(steps):
            angle = part * (k + 0.5)
            w = (way[i][0] * math.cos(angle) - way[i][1] * math.sin(angle),
                 way[i][0] * math.sin(angle) + way[i][1] * math.cos(angle))
            round_it.append(inwards(b, w, gap / math.cos(part / 2)))
        round_it.append(inwards(b, nxt))
        lines += list(zip(round_it, round_it[1:]))
        caps.append([b] + round_it)
    return [(a, b) for a, b in lines if math.dist(a, b) > 1e-9], caps


def _cut(line, others) -> list[tuple[Point, Point]]:
    """Cut one line wherever another crosses or touches it."""
    (a, b), at = line, [0.0, 1.0]
    dn, de = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dn, de)
    for c, d in others:
        fn, fe = d[0] - c[0], d[1] - c[1]
        cross = dn * fe - de * fn
        if abs(cross) > 1e-12 * length * math.hypot(fn, fe):
            t = ((c[0] - a[0]) * fe - (c[1] - a[1]) * fn) / cross
            s = ((c[0] - a[0]) * de - (c[1] - a[1]) * dn) / cross
            if 0 < t < 1 and -1e-9 <= s <= 1 + 1e-9:
                at.append(t)
        else:                           # side by side: cut where the other one starts and ends
            for p in (c, d):
                if geometry.distance_to_segment(p, a, b) < 1e-6:
                    at.append(((p[0] - a[0]) * dn + (p[1] - a[1]) * de) / length ** 2)
    at = sorted(t for t in at if 0 <= t <= 1)
    return [((a[0] + dn * s, a[1] + de * s), (a[0] + dn * t, a[1] + de * t))
            for s, t in zip(at, at[1:]) if (t - s) * length > 1e-6]


def _well_inside(p: Point, poly: list[Point]) -> bool:
    return geometry.point_in_polygon(p, poly) and geometry.distance_to_boundary(p, poly) > 1e-6


def _join(pieces) -> list[list[Point]]:
    """Follow the pieces end to start until each loop closes."""
    left, loops = list(pieces), []
    while left:
        loop = list(left.pop(0))
        while math.dist(loop[0], loop[-1]) > 1e-4:
            i = next((i for i, (a, _) in enumerate(left) if math.dist(a, loop[-1]) <= 1e-4), None)
            if i is None:
                break                   # a loose end: not a route
            loop.append(left.pop(i)[1])
        else:
            loops.append(loop[:-1])
    return loops


def _tidy(loop: list[Point]) -> list[Point]:
    """Drop points in the middle of a straight side: the drone stops to look
    round at every point, so there should only be one at each corner."""
    out = list(loop)
    i = 0
    while len(out) > 2 and i < len(out):
        if geometry.distance_to_segment(out[i], out[i - 1], out[(i + 1) % len(out)]) < 1e-3:
            out.pop(i)
        else:
            i += 1
    return out


def _closest(loop: list[Point], fence: list[Point]) -> float:
    """The smallest distance between a route and the fence. Two straight lines
    that don't cross are always closest at an end of one of them."""
    if any(geometry.segments_intersect(a, b, c, d) for a, b in zip(loop, loop[1:] + loop[:1])
           for c, d in zip(fence, fence[1:] + fence[:1])):
        return 0.0
    return min([geometry.distance_to_boundary(p, fence) for p in loop]
               + [geometry.distance_to_boundary(p, loop) for p in fence])

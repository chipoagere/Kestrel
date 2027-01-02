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


# ---------- the drone's own metres ----------

AUTOPILOT_M_PER_DEG = 111318.84502145034


class DroneFrame:
    """GPS to metres exactly the way ArduPilot does it.

    The autopilot's metres are slightly stretched (see LocalFrame). That
    doesn't matter as long as both sides stretch the same way: a corner turned
    into metres with THIS formula is flown to the right place on the ground."""

    def __init__(self, lat: float, lon: float):
        self.lat, self.lon = lat, lon

    @classmethod
    def from_fix(cls, lat: float, lon: float, north: float, east: float) -> "DroneFrame":
        """From where the drone is, said both ways: GPS, and metres."""
        lat0 = lat - north / AUTOPILOT_M_PER_DEG
        return cls(lat0, lon - east / (AUTOPILOT_M_PER_DEG * math.cos(math.radians((lat + lat0) / 2))))

    def to_metres(self, lat: float, lon: float) -> Point:
        return ((lat - self.lat) * AUTOPILOT_M_PER_DEG,
                (lon - self.lon) * AUTOPILOT_M_PER_DEG * math.cos(math.radians((lat + self.lat) / 2)))

    def to_latlon(self, north: float, east: float) -> tuple[float, float]:
        lat = self.lat + north / AUTOPILOT_M_PER_DEG
        return lat, self.lon + east / (AUTOPILOT_M_PER_DEG * math.cos(math.radians((lat + self.lat) / 2)))


# ---------- getting from A to B without cutting across the fence ----------

def room(p: Point, fence: list[Point]) -> float:
    """Metres from p to the fence, or 0 if p is outside it."""
    return geometry.distance_to_boundary(p, fence) if geometry.point_in_polygon(p, fence) else 0.0


def line_room(a: Point, b: Point, fence: list[Point]) -> float:
    """The least room anywhere on the straight line from a to b."""
    if not geometry.point_in_polygon(a, fence) or any(
            geometry.segments_intersect(a, b, c, d) for c, d in zip(fence, fence[1:] + fence[:1])):
        return 0.0
    return min(geometry.distance_to_boundary(a, fence), geometry.distance_to_boundary(b, fence),
               min(geometry.distance_to_segment(c, a, b) for c in fence))


class Ways:
    """Finds the way from one place in the site to another.

    Straight if it can be. If that would cut across a corner of the fence, it
    goes by the patrol's own corners, which are known to be safe."""

    MOST_CORNERS = 80       # above this, only go corner to next corner (still safe, just longer)

    def __init__(self, fence: list[Point], corners: list[Point], clear: float):
        self.fence, self.corners, self.clear = fence, corners, clear
        n = len(corners)
        self._next: dict[int, list[int]] = {i: [] for i in range(n)}
        for i in range(n):
            for j in range(i + 1, n):
                if (n <= self.MOST_CORNERS or j == i + 1 or (i == 0 and j == n - 1)) \
                        and line_room(corners[i], corners[j], fence) >= clear:
                    self._next[i].append(j)
                    self._next[j].append(i)

    def open(self, a: Point, b: Point) -> bool:
        """Is the straight line safe? Somebody blown close to the fence must
        be able to fly away from it, so then it only has to get no closer."""
        need = min(self.clear, room(a, self.fence))
        return need > 0 and line_room(a, b, self.fence) >= need - 1e-6

    def find(self, a: Point, b: Point, people=(), keep_off: float = 0.0) -> list[Point] | None:
        """The stops after a, ending at b. None: no safe way.
        Corners within keep_off metres of any of the people aren't used."""
        if self.open(a, b):
            return [b]
        # Shortest route over the corners (Dijkstra's method): always carry
        # on from the nearest corner reached so far.
        busy = {i for i, c in enumerate(self.corners) if any(math.dist(c, p) < keep_off for p in people)}
        best = {i: (math.dist(a, c), [i]) for i, c in enumerate(self.corners) if i not in busy and self.open(a, c)}
        last = {i for i, c in enumerate(self.corners) if line_room(c, b, self.fence) >= self.clear - 1e-6}
        done, answer = set(), None
        while True:
            left = [(d, i) for i, (d, _) in best.items() if i not in done]
            if not left or (answer and min(left)[0] >= answer[0]):
                break
            d, i = min(left)
            done.add(i)
            path = best[i][1]
            if i in last:
                total = d + math.dist(self.corners[i], b)
                if answer is None or total < answer[0]:
                    answer = (total, path)
            for j in self._next[i]:
                further = d + math.dist(self.corners[i], self.corners[j])
                if j not in busy and (j not in best or further < best[j][0]):
                    best[j] = (further, path + [j])
        return [self.corners[i] for i in answer[1]] + [b] if answer else None


def way_length(a: Point, way: list[Point]) -> float:
    return sum(math.dist(p, q) for p, q in zip([a] + way, way))


def simplify(loop: list[Point], within: float) -> list[Point]:
    """Fewer points for the same outline, never more than `within` metres from
    the original line (the Douglas-Peucker method)."""
    # A loop has no ends, so cut it at the two points furthest apart (nearly).
    far = max(range(len(loop)), key=lambda i: math.dist(loop[0], loop[i]))
    closed = loop + loop[:1]
    keep, todo = {0, far}, [(0, far), (far, len(loop))]
    while todo:
        a, b = todo.pop()
        if b - a < 2:
            continue
        d, i = max((geometry.distance_to_segment(closed[i], closed[a], closed[b]), i) for i in range(a + 1, b))
        if d > within:                  # the point that sticks out most has to stay
            keep.add(i)
            todo += [(a, i), (i, b)]
    return [loop[i] for i in sorted(keep)]

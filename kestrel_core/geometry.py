"""
Flat-ground geometry in the local frame: (north, east) metres from home.

A mine site is a few hundred metres across, so treating the ground as flat
costs millimetres of error and keeps the maths simple enough to test by hand.
Hand-written rather than using shapely so there is no extra dependency on the
drone's computer.
"""
from __future__ import annotations

import math

Point = tuple[float, float]


def _orientation(a: Point, b: Point, c: Point) -> float:
    """>0 if a->b->c turns left, <0 if right, 0 if the three are in a line."""
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_segment(a: Point, b: Point, p: Point) -> bool:
    """p is already known to be in line with a-b; is it between them?"""
    return (min(a[0], b[0]) <= p[0] <= max(a[0], b[0])
            and min(a[1], b[1]) <= p[1] <= max(a[1], b[1]))


def segments_intersect(a: Point, b: Point, c: Point, d: Point) -> bool:
    """True if segment a-b touches or crosses segment c-d."""
    o1, o2 = _orientation(a, b, c), _orientation(a, b, d)
    o3, o4 = _orientation(c, d, a), _orientation(c, d, b)
    # The usual case: each segment's ends lie on opposite sides of the other.
    if ((o1 > 0) != (o2 > 0)) and o1 != 0 and o2 != 0 \
            and ((o3 > 0) != (o4 > 0)) and o3 != 0 and o4 != 0:
        return True
    # Edge cases: an endpoint lies exactly on the other segment.
    return ((o1 == 0 and _on_segment(a, b, c)) or (o2 == 0 and _on_segment(a, b, d))
            or (o3 == 0 and _on_segment(c, d, a)) or (o4 == 0 and _on_segment(c, d, b)))


def polygon_area(poly: list[Point]) -> float:
    """Unsigned area (shoelace formula). Near zero means the points are in a line."""
    s = 0.0
    for i, a in enumerate(poly):
        b = poly[(i + 1) % len(poly)]
        s += a[0] * b[1] - b[0] * a[1]
    return abs(s) / 2


def is_simple_polygon(poly: list[Point]) -> bool:
    """True if no two non-neighbouring edges touch, i.e. the outline doesn't
    cross itself. A figure-of-eight fence would make "inside" meaningless."""
    n = len(poly)
    edges = [(poly[i], poly[(i + 1) % n]) for i in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            # Neighbouring edges always share a corner; that's not a crossing.
            if j == i + 1 or (i == 0 and j == n - 1):
                continue
            if segments_intersect(*edges[i], *edges[j]):
                return False
    return True


def point_in_polygon(p: Point, poly: list[Point]) -> bool:
    """Ray casting: shoot a ray from p and count edge crossings; odd = inside."""
    inside = False
    n = len(poly)
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        if (a[1] > p[1]) != (b[1] > p[1]):
            north_at_crossing = a[0] + (p[1] - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
            if p[0] < north_at_crossing:
                inside = not inside
    return inside


def distance_to_segment(p: Point, a: Point, b: Point) -> float:
    dn, de = b[0] - a[0], b[1] - a[1]
    length_sq = dn * dn + de * de
    if length_sq == 0:
        return math.dist(p, a)
    # Project p onto the line, then clamp so we measure to the segment, not the infinite line.
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dn + (p[1] - a[1]) * de) / length_sq))
    return math.dist(p, (a[0] + t * dn, a[1] + t * de))


def distance_to_boundary(p: Point, poly: list[Point]) -> float:
    """Distance from p to the nearest edge, whether p is inside or outside."""
    n = len(poly)
    return min(distance_to_segment(p, poly[i], poly[(i + 1) % n]) for i in range(n))


def inside_with_margin(p: Point, poly: list[Point], margin: float) -> bool:
    """Inside the polygon, or outside it by no more than `margin` metres.
    This is the geofence: the perimeter plus a buffer."""
    return point_in_polygon(p, poly) or distance_to_boundary(p, poly) <= margin

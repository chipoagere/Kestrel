"""GPS to metres and back, and the flight path inside the fence."""
import math
import random

import pytest

from kestrel_core import geometry
from kestrel_core import gps_maths as m

LAT, LON = -20.1234, 30.5678


def vincenty(a, b):
    """Distance on the Earth's true shape, by a separate published method
    (Vincenty 1975), so the code isn't only checked against itself."""
    f, big = m.FLATTENING, m.EQUATOR_M
    small = big * (1 - f)
    u1, u2 = (math.atan((1 - f) * math.tan(math.radians(p[0]))) for p in (a, b))
    L = lam = math.radians(b[1] - a[1])
    for _ in range(100):
        s = math.hypot(math.cos(u2) * math.sin(lam),
                       math.cos(u1) * math.sin(u2) - math.sin(u1) * math.cos(u2) * math.cos(lam))
        c = math.sin(u1) * math.sin(u2) + math.cos(u1) * math.cos(u2) * math.cos(lam)
        sig = math.atan2(s, c)
        sa = math.cos(u1) * math.cos(u2) * math.sin(lam) / s
        ca2 = 1 - sa * sa
        cm = c - 2 * math.sin(u1) * math.sin(u2) / ca2 if ca2 else 0
        C = f / 16 * ca2 * (4 + f * (4 - 3 * ca2))
        old, lam = lam, L + (1 - C) * f * sa * (sig + C * s * (cm + C * c * (2 * cm * cm - 1)))
        if abs(lam - old) < 1e-13:
            break
    k = ca2 * (big ** 2 - small ** 2) / small ** 2
    A = 1 + k / 16384 * (4096 + k * (-768 + k * (320 - 175 * k)))
    B = k / 1024 * (256 + k * (-128 + k * (74 - 47 * k)))
    d = B * s * (cm + B / 4 * (c * (2 * cm * cm - 1) - B / 6 * cm * (4 * s * s - 3) * (4 * cm * cm - 3)))
    return small * A * (sig - d)


@pytest.mark.parametrize("half,allowed", [(100, 0.001), (5000, 0.01)])     # 200 m and 10 km wide
def test_gps_to_metres_and_back(half, allowed):
    f = m.LocalFrame(LAT, LON)
    corners = [(half, -half), (half, half), (-half, half), (-half, -half)]
    places = [f.to_latlon(*c) for c in corners]
    for corner, place in zip(corners, places):
        assert math.dist(f.to_metres(*place), corner) < 1e-6
    for i, place in enumerate(places):                  # each side, and a diagonal
        assert vincenty(place, places[(i + 1) % 4]) == pytest.approx(2 * half, abs=allowed)
    assert vincenty(places[0], places[2]) == pytest.approx(2 * half * math.sqrt(2), abs=allowed)
    assert places[0][0] > LAT and places[0][1] < LON    # north is up, west is left


def test_the_simple_formula_really_is_too_rough_for_a_big_site():
    from control.site import latlon_to_offset
    north, _ = latlon_to_offset((LAT, LON), *m.LocalFrame(LAT, LON).to_latlon(10000, 0))
    assert 50 < abs(north - 10000) < 60


def square(w, h=None):
    return [(0, 0), (h or w, 0), (h or w, w), (0, w)]


def check(loops, fence, gap):
    """Walk every route a step at a time and measure to the fence."""
    for loop in loops:
        assert geometry.is_simple_polygon(loop)
        for a, b in zip(loop, loop[1:] + loop[:1]):
            k = max(1, int(math.dist(a, b) / max(gap / 5, 0.5)))
            for i in range(k + 1):
                p = (a[0] + (b[0] - a[0]) * i / k, a[1] + (b[1] - a[1]) * i / k)
                assert geometry.point_in_polygon(p, fence)
                assert geometry.distance_to_boundary(p, fence) >= gap - 0.01


def test_square_route_is_a_smaller_square():
    for fence in (square(100), square(100)[::-1]):      # pins may go round either way
        (loop,) = m.inset(fence, 15)
        assert sorted((round(n, 6), round(e, 6)) for n, e in loop) == [(15, 15), (15, 85), (85, 15), (85, 85)]


def test_l_shape_goes_round_the_inside_corner_and_keeps_the_gap():
    fence = [(0, 0), (200, 0), (200, 100), (100, 100), (100, 200), (0, 200)]
    loops = m.inset(fence, 15)
    assert len(loops) == 1 and len(loops[0]) == 6
    check(loops, fence, 15)


def test_narrow_neck_cuts_the_route_in_two():
    fence = [(0, 0), (100, 0), (100, 100), (60, 100), (60, 150), (100, 150), (100, 250), (0, 250),
             (0, 150), (40, 150), (40, 100), (0, 100)]
    assert len(m.inset(fence, 5)) == 1                  # 20 m neck, 5 m each side: fits
    loops = m.inset(fence, 15)
    assert len(loops) == 2
    check(loops, fence, 15)


def test_extra_pin_on_a_straight_side_adds_no_stop():
    (loop,) = m.inset([(0, 0), (50, 0), (100, 0), (100, 100), (0, 100)], 15)
    assert len(loop) == 4


def test_small_notch_in_the_fence_is_passed_safely():
    fence = [(0, 0), (200, 0), (200, 98), (190, 100), (200, 102), (200, 200), (0, 200)]
    loops = m.inset(fence, 15)
    assert len(loops) == 1
    check(loops, fence, 15)


def test_no_room_or_crossing_lines_give_no_route():
    assert m.inset(square(29), 15) == [] and m.inset(square(30), 15) == []
    assert m.inset([(0, 0), (100, 100), (100, 0), (0, 100)], 15) == []
    assert m.inset([(0, 0), (100, 0)], 15) == [] and m.inset([(0, 0), (50, 0), (100, 0)], 15) == []


def test_hundreds_of_odd_shaped_sites_never_break_the_gap():
    rnd, found = random.Random(7), 0
    for _ in range(300):
        n = rnd.randint(3, 14)
        angles = sorted(rnd.uniform(0, 2 * math.pi) for _ in range(n))
        fence = [(r * math.cos(a), r * math.sin(a)) for a in angles for r in [rnd.uniform(40, 400)]]
        if not geometry.is_simple_polygon(fence):
            continue
        gap = rnd.choice([5, 15, 40])
        loops = m.inset(fence, gap)
        check(loops, fence, gap)
        # If somewhere well inside has room for the drone, there must be a route.
        spots = [(rnd.uniform(-400, 400), rnd.uniform(-400, 400)) for _ in range(60)]
        room = [p for p in spots if geometry.point_in_polygon(p, fence)
                and geometry.distance_to_boundary(p, fence) > gap * 1.5 + 1]
        assert all(any(geometry.point_in_polygon(p, loop) for loop in loops) for p in room), (fence, gap)
        found += bool(loops)
    assert found > 100

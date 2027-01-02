"""
Turn a confirmed site (GPS pins) into what this flight needs: the fence and
the route in the drone's own metres. Or refuse, and say why.

This runs just before every flight, with the drone's real position, even
though Kestrel Control already checked the pins: the file may have changed
since, and only now do we know where the drone is.
"""
from __future__ import annotations

import copy
import math

from . import gps_maths, gps_site
from .config import Config, check

MAX_MISMATCH_M = 2.0        # the drone's GPS and its own metres must agree this well


class SiteRefused(RuntimeError):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("this site can't be flown from here:\n" + "\n".join(f"  - {p}" for p in problems))


def prepare(cfg: Config, site: gps_site.GpsSite, tel) -> tuple[Config, gps_maths.DroneFrame, list[str]]:
    """tel: where the drone is standing now. Returns the settings to fly with,
    the frame they are in, and things worth telling the operator."""
    problems = [] if site.confirmed else [
        "its fence isn't confirmed. Look at it on the SITE page in Kestrel Control and press CONFIRM."]
    stops, notes = gps_site.check(site, cfg.battery_return_pct, cfg.scan_speed_dps)
    if problems or stops:
        raise SiteRefused(problems + stops)

    frame = gps_maths.DroneFrame.from_fix(tel.lat, tel.lon, tel.north, tel.east)
    fence = [frame.to_metres(p.lat, p.lon) for p in site.pins]
    here = (tel.north, tel.east)
    inside = gps_maths.room(here, fence)
    if not inside:
        away = gps_maths.geometry.distance_to_boundary(here, fence)
        raise SiteRefused([f"the drone is outside this fence, {_far(away)} from it. "
                           "Take off from inside the site, or check this is the right site."])
    routes = gps_maths.inset(fence, site.gap_m)
    if len(routes) != 1:
        raise SiteRefused(["there is no single flight path inside this fence"])
    route = routes[0]
    clear = gps_site.clear_of_fence(site.gap_m)
    if inside < clear:
        raise SiteRefused([f"the drone is only {inside:.0f} m from the fence. Take off at least {clear:.0f} m inside it."])

    # Start at the nearest corner.
    first = min(range(len(route)), key=lambda i: math.dist(here, route[i]))
    route = route[first:] + route[:first]
    ways = gps_maths.Ways(fence, route, clear)
    home = [ways.find(here, p) for p in route]
    if any(way is None for way in home):
        raise SiteRefused(["there is no safe way from the take-off point to every corner. Take off somewhere more open."])
    trips = [gps_maths.way_length(here, way) for way in home]

    # The way home from the furthest corner must fit in what's left in the
    # battery when Kestrel turns back, with a fifth of that to spare.
    full_s = site.battery_min * 60
    spare_s = full_s * cfg.battery_return_pct / 100 * 0.8
    if max(trips) / gps_site.SPEED_MPS > spare_s:
        raise SiteRefused([
            f"the furthest corner is {_far(max(trips))} from take-off, too far to get home on the last "
            f"{cfg.battery_return_pct:g}% of the battery. Split the site into sectors, or take off nearer the middle."])
    lap_s = gps_site.patrol_seconds(route, cfg.scan_speed_dps) + 2 * trips[0] / gps_site.SPEED_MPS
    notes = [n for n in notes if "one battery" not in n]        # said again below, with the trip there and back
    if lap_s > full_s * (1 - cfg.battery_return_pct / 100):
        notes.append(gps_site.too_long(lap_s, site.battery_min, cfg.battery_return_pct))

    new = copy.deepcopy(cfg)
    new.perimeter, new.fence, new.fence_gap_m = route, fence, site.gap_m
    if cfg.zones or cfg.behaviour["fences"] or cfg.behaviour["gates"]:
        notes.append("the zones, gates and fences in the settings file are in metres from an old take-off "
                     "point, so they're left out of this flight.")
    new.zones = []
    new.behaviour["gates"] = []
    # The same pins are the fence for "staying near" and "crossing".
    new.behaviour["fences"] = [{"name": f"{site.name} fence", "points": [list(p) for p in fence + fence[:1]]}]
    # The pins themselves may be a few metres out, so ask for more than a step over the line.
    new.behaviour["crossing"]["clear_m"] = max(4.0, new.behaviour["crossing"]["clear_m"])
    return check(new), frame, notes


def agrees(frame: gps_maths.DroneFrame, tel) -> bool:
    """Do the drone's GPS and its metres still describe the same place?"""
    return math.dist(frame.to_metres(tel.lat, tel.lon), (tel.north, tel.east)) <= MAX_MISMATCH_M


def _far(m: float) -> str:
    return f"{m:.0f} m" if m < 1000 else f"{m / 1000:,.1f} km"

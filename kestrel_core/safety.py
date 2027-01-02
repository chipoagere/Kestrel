"""
The safety gate: every position target passes through here before it can
reach the autopilot.

Putting the hard rules in one small, pure module (no MAVLink, no clocks)
means they can be tested exhaustively, and no other module can "forget" them:
flight.goto() refuses any target this gate rejects.
"""
from __future__ import annotations

import math

from . import geometry, gps_maths, gps_site
from .config import Config, MIN_INVESTIGATE_ALT_FLOOR_M

MAX_ALTITUDE_M = 120.0
# GPS/EKF position wobbles by a metre or two; without slack the drone could
# "breach" the fence while hovering on the edge and abort every patrol.
POSITION_DRIFT_TOLERANCE_M = 3.0


class SafetyGate:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        # With a GPS fence the drone must stay inside the line, so the limits
        # are measured inwards from it instead of outwards.
        self.ways = gps_maths.Ways(cfg.fence, cfg.perimeter, gps_site.clear_of_fence(cfg.fence_gap_m)) \
            if cfg.fence else None

    def check_target(self, north: float, east: float, alt: float, *,
                     investigating: bool, people=()) -> list[str]:
        """Return reasons the target is unsafe (empty list = allowed).

        people: (north, east) of every person currently being tracked. A
        target within the standoff distance of any of them is refused.
        """
        problems = []
        if not all(math.isfinite(v) for v in (north, east, alt)):
            return ["target is not a finite number"]
        if self.ways:
            if gps_maths.room((north, east), self.cfg.fence) < self.ways.clear - 1e-6:
                problems.append(f"({north:.1f}, {east:.1f}) is outside the fence or less than "
                                f"{self.ways.clear:g} m from it")
        elif not geometry.inside_with_margin((north, east), self.cfg.perimeter,
                                             self.cfg.geofence_margin_m):
            problems.append(f"({north:.1f}, {east:.1f}) is outside the geofence")
        floor = self.cfg.min_investigate_alt_m if investigating else MIN_INVESTIGATE_ALT_FLOOR_M
        if alt < floor - 1e-6:
            problems.append(f"altitude {alt:.1f} m is below the {floor:g} m minimum")
        if alt > MAX_ALTITUDE_M:
            problems.append(f"altitude {alt:.1f} m is above {MAX_ALTITUDE_M:g} m")
        for p in people:
            d = math.dist((north, east), p)
            if d < self.cfg.standoff_m - 1e-6:
                problems.append(f"target is {d:.1f} m from a person (standoff {self.cfg.standoff_m:g} m)")
        return problems

    def position_ok(self, north: float, east: float) -> bool:
        """Is the drone's actual position still inside the geofence?
        With a GPS fence: still at least half the safety gap from the line, so
        it turns back while there's room to."""
        if self.ways:
            return gps_maths.room((north, east), self.cfg.fence) >= self.cfg.fence_gap_m / 2
        return geometry.inside_with_margin(
            (north, east), self.cfg.perimeter,
            self.cfg.geofence_margin_m + POSITION_DRIFT_TOLERANCE_M)

    def check_path(self, start, end) -> list[str]:
        """The straight line there, not just the far end: on an L-shaped site
        it could cut across the outside."""
        if self.ways and not self.ways.open(start, end):
            return ["the straight line there goes too near the fence"]
        return []

"""
The safety gate: every position target passes through here before it can
reach the autopilot.

Putting the hard rules in one small, pure module (no MAVLink, no clocks)
means they can be tested exhaustively, and no other module can "forget" them:
flight.goto() refuses any target this gate rejects.
"""
from __future__ import annotations

import math

from . import geometry
from .config import Config, MIN_INVESTIGATE_ALT_FLOOR_M

MAX_ALTITUDE_M = 120.0
# GPS/EKF position wobbles by a metre or two; without slack the drone could
# "breach" the fence while hovering on the edge and abort every patrol.
POSITION_DRIFT_TOLERANCE_M = 3.0


class SafetyGate:
    def __init__(self, cfg: Config):
        self.cfg = cfg

    def check_target(self, north: float, east: float, alt: float, *,
                     investigating: bool, people=()) -> list[str]:
        """Return reasons the target is unsafe (empty list = allowed).

        people: (north, east) of every person currently being tracked. A
        target within the standoff distance of any of them is refused.
        """
        problems = []
        if not all(math.isfinite(v) for v in (north, east, alt)):
            return ["target is not a finite number"]
        if not geometry.inside_with_margin((north, east), self.cfg.perimeter,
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
        """Is the drone's actual position still inside the geofence?"""
        return geometry.inside_with_margin(
            (north, east), self.cfg.perimeter,
            self.cfg.geofence_margin_m + POSITION_DRIFT_TOLERANCE_M)

"""
Suspicion scoring: explainable rules, not a black box.

Each rule that applies adds its configured weight and a plain-English reason,
so a guard reading an alert can see exactly why the drone flagged someone and
disagree with it. Deliberately limited to behaviour and context (where,
when, how they move), never clothing or looks. No face recognition and no
attempt to identify anyone: a track ID only means "the same shape in the
video a moment ago". The output informs a human; it decides nothing.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

from . import geometry
from .config import Config, within_hours

Point = tuple[float, float]

# Keep about a loiter period's worth of positions; older ones aren't needed.
HISTORY_SECONDS = 180


@dataclass
class Sighting:
    t: float                  # seconds (monotonic clock)
    ground: Point | None      # estimated (north, east), None if unknown


class TrackHistory:
    """Everything remembered about one tracked person."""

    def __init__(self, track_id: int):
        self.track_id = track_id
        self.positions: deque[tuple[float, float, float]] = deque()  # (t, n, e)
        self.first_seen: float | None = None
        self.last_seen: float | None = None
        self.frames = 0

    def add(self, s: Sighting) -> None:
        if self.first_seen is None:
            self.first_seen = s.t
        self.last_seen = s.t
        self.frames += 1
        if s.ground is not None:
            self.positions.append((s.t, s.ground[0], s.ground[1]))
        while self.positions and s.t - self.positions[0][0] > HISTORY_SECONDS:
            self.positions.popleft()

    @property
    def position(self) -> Point | None:
        if not self.positions:
            return None
        _, n, e = self.positions[-1]
        return n, e

    def speed(self, window_s: float) -> float | None:
        """Average ground speed over the last window. Single-frame speeds are
        useless: position estimates jitter by a metre or more as the drone
        moves, which would look like sprinting."""
        if len(self.positions) < 2:
            return None
        t_end, n1, e1 = self.positions[-1]
        start = None
        for t, n, e in reversed(self.positions):
            if t_end - t > window_s:
                break
            start = (t, n, e)
        if start is None or t_end - start[0] < 0.75 * window_s:
            return None  # not enough history yet to judge
        t0, n0, e0 = start
        return math.dist((n0, e0), (n1, e1)) / (t_end - t0)

    def loiter_seconds(self, radius_m: float) -> float:
        """How long they've stayed within radius_m of where they are now."""
        if not self.positions:
            return 0.0
        t_end, n1, e1 = self.positions[-1]
        since = t_end
        for t, n, e in reversed(self.positions):
            if math.dist((n, e), (n1, e1)) > radius_m:
                break
            since = t
        return t_end - since

    def fence_approach(self, perimeter, window_s: float) -> float | None:
        """Metres closer to the fence over the window, if currently outside."""
        if len(self.positions) < 2:
            return None
        t_end, n1, e1 = self.positions[-1]
        if geometry.point_in_polygon((n1, e1), perimeter):
            return None
        old = None
        for t, n, e in reversed(self.positions):
            if t_end - t > window_s:
                break
            old = (n, e)
        if old is None:
            return None
        return (geometry.distance_to_boundary(old, perimeter)
                - geometry.distance_to_boundary((n1, e1), perimeter))


@dataclass
class Assessment:
    level: str                 # LOW / MEDIUM / HIGH
    score: float
    reasons: list[str]

    def explain(self) -> str:
        return f"{self.level} (score {self.score:g}): " + "; ".join(self.reasons)


class Assessor:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.rules = cfg.assessment

    def assess(self, h: TrackHistory, minute_of_day: int) -> Assessment:
        w = self.rules["weights"]
        score = 0.0
        reasons: list[str] = []

        def apply(rule: str, why: str):
            nonlocal score
            score += w[rule]
            reasons.append(f"{w[rule]:+g} {why}")

        pos = h.position
        if pos is None:
            reasons.append("+0 ground position unknown (zone rules skipped)")
        else:
            kinds = {}
            for z in self.cfg.zones:
                if geometry.point_in_polygon(pos, z.points):
                    kinds.setdefault(z.kind, z.name)
            if "work_area" in kinds:
                apply("in_work_zone", f"inside work area '{kinds['work_area']}'")
            if "restricted" in kinds:
                apply("in_restricted_zone", f"inside restricted zone '{kinds['restricted']}'")
            if "fence_buffer" in kinds:
                apply("in_fence_buffer", f"inside fence buffer '{kinds['fence_buffer']}'")

        if within_hours(self.cfg.working_hours, minute_of_day):
            apply("during_working_hours", f"during working hours ({self.cfg.working_hours})")
        else:
            apply("outside_working_hours", f"outside working hours ({self.cfg.working_hours})")

        # --- Behaviour signals ---
        if within_hours(self.rules["night_hours"], minute_of_day):
            apply("at_night", f"present at night ({self.rules['night_hours']})")

        loiter = h.loiter_seconds(self.rules["loiter_radius_m"])
        if loiter >= self.rules["loiter_seconds"]:
            apply("loitering", f"stayed within {self.rules['loiter_radius_m']:g} m for {loiter:.0f} s")

        speed = h.speed(self.rules["speed_window_s"])
        if speed is not None and speed >= self.rules["running_speed_mps"]:
            apply("running", f"moving fast (~{speed:.1f} m/s)")

        closer = h.fence_approach(self.cfg.fence or self.cfg.perimeter, self.rules["approach_window_s"])
        if closer is not None and closer >= self.rules["approach_min_m"]:
            apply("approaching_fence",
                  f"outside the {'fence' if self.cfg.fence else 'perimeter'} and {closer:.1f} m closer to the fence in "
                  f"{self.rules['approach_window_s']:g} s")

        t = self.rules["thresholds"]
        level = "HIGH" if score >= t["high"] else "MEDIUM" if score >= t["medium"] else "LOW"
        return Assessment(level, score, reasons)

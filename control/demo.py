"""
Demo mode: a pretend drone and pretend alerts, so the app can be shown and
tested with no simulator running. Everything it produces is marked simulated,
and its alerts are never written to intrusions.log.
"""
from __future__ import annotations

import math
import random
import time

from kestrel_core.flight import Telemetry

from .alerts_log import Alert

SPEED_MPS = 3.0
DEMO_REASONS = [
    "+2 outside working hours (06:00-18:00)",
    "+2 present at night (19:00-05:00)",
    "+4 inside restricted zone",
    "+2 inside fence buffer 'north fence strip'",
    "+2 loitering (~70 s)",
    "+2 moving fast (~4.1 m/s)",
    "+4 approaching the fence",
    "-2 inside work area",
]


# What the behaviour reader's alerts look like (kestrel_core/behaviour).
DEMO_BEHAVIOURS = [
    ("CHECK", "staying near the fence", "medium", ["not in view the whole time"],
     "One person was seen within 5 m of the north fence for 3 minutes in total, over 4 minutes, "
     "outside working hours.", ["+2 near the fence for 181 s", "+1 outside working hours"]),
    ("ALERT", "running", "high", [],
     "One person ran towards the north fence at about 4 m/s for 3 seconds, outside working hours.",
     ["+2 running at about 4 m/s for 3 s", "+1 towards the north fence", "+1 outside working hours"]),
    ("WATCH", "staying near the fence", "high", [],
     "One person has stayed within 5 m of the north fence for 3 minutes, during working hours.",
     ["+2 near the fence for 180 s"]),
]


def _route_length(route) -> list[float]:
    """Cumulative distance at each corner, closing the loop back to the start."""
    acc = [0.0]
    for i in range(len(route)):
        a, b = route[i], route[(i + 1) % len(route)]
        acc.append(acc[-1] + math.dist(a, b))
    return acc


class DemoDrone:
    def __init__(self, perimeter, alt: float = 10.0, battery_start: float = 95.0):
        if len(perimeter) < 2:
            raise ValueError("demo needs a perimeter of at least 2 points")
        self.route = [tuple(map(float, p)) for p in perimeter]
        self.alt = alt
        self.battery_start = battery_start
        self._cum = _route_length(self.route)

    def at(self, t: float) -> Telemetry:
        """Telemetry t seconds after start: lapping the perimeter at walking pace."""
        total = self._cum[-1]
        d = (t * SPEED_MPS) % total if total > 0 else 0.0
        i = max(k for k in range(len(self.route)) if self._cum[k] <= d)
        a, b = self.route[i], self.route[(i + 1) % len(self.route)]
        seg = self._cum[i + 1] - self._cum[i]
        f = (d - self._cum[i]) / seg if seg else 0.0
        north, east = a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1])
        heading = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 360
        now = time.monotonic()
        return Telemetry(north=north, east=east, alt=self.alt, heading_deg=heading,
                         battery_pct=max(0.0, round(self.battery_start - t / 30, 1)),
                         armed=True, mode="GUIDED (SIM)", t_position=now,
                         t_battery=now, t_heartbeat=now)


class DemoAlerts:
    """Makes a pretend alert every `every_s` seconds near the perimeter."""

    def __init__(self, perimeter, every_s: float = 20.0, seed: int | None = None):
        self.perimeter = [tuple(map(float, p)) for p in perimeter]
        self.every_s = every_s
        self.rng = random.Random(seed)
        self._next_t = 3.0
        self._person = 0

    def due(self, t: float) -> list[Alert]:
        out = []
        while t >= self._next_t:
            out.append(self._make(self._next_t))
            self._next_t += self.every_s
        return out

    def _make(self, t: float) -> Alert:
        self._person += 1
        a = self.rng.choice(self.perimeter)
        north = a[0] + self.rng.uniform(-8, 8)
        east = a[1] + self.rng.uniform(-8, 8)
        if self._person % 2 == 0:               # every second one is a behaviour alert
            level, name, sure, doubts, text, why = DEMO_BEHAVIOURS[(self._person // 2 - 1) % len(DEMO_BEHAVIOURS)]
            return Alert(stamp=time.strftime("%Y-%m-%d %H:%M:%S"), level=level, person=self._person,
                         where=f"approx {north:.0f} m N, {east:.0f} m E of home", reasons=why,
                         north_east=(north, east), simulated=True, alert_id=f"demo-{self._person}",
                         behaviour=name, sentence=text, confidence=sure, doubts=doubts)
        reasons = self.rng.sample(DEMO_REASONS, k=self.rng.randint(1, 3))
        score = sum(int(r.split()[0]) for r in reasons)
        level = "HIGH" if score >= 6 else "MEDIUM" if score >= 3 else "LOW"
        return Alert(stamp=time.strftime("%Y-%m-%d %H:%M:%S"), level=level,
                     person=self._person,
                     where=f"approx {north:.0f} m N, {east:.0f} m E of home",
                     reasons=["SIMULATED"] + reasons, north_east=(north, east),
                     simulated=True)

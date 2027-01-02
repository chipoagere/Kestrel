"""
Made-up walks for testing the behaviour rules without a camera or simulator.

Each says where somebody is at every moment, and what Kestrel should say.
Used by tests/test_behaviour.py and by `python3 read_behaviour.py demo`.
The site: a fence along north = 40, with a gate and a work area beside it.
"""
from __future__ import annotations

import os
import random
import sys
from dataclasses import dataclass
from typing import Callable

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kestrel_core.behaviour.reader import BehaviourReader  # noqa: E402
from kestrel_core.behaviour.tracks import Observation  # noqa: E402
from kestrel_core.config import Config, Zone, check, default_behaviour  # noqa: E402

NIGHT, NOON, SHIFT = 23 * 60, 12 * 60, 18 * 60 + 5
FPS = 5


def site() -> Config:
    b = default_behaviour()
    b["fences"] = [{"name": "north fence", "points": [[40, -200], [40, 200]]}]
    b["gates"] = [{"name": "main gate", "position": [40, 100], "radius_m": 8}]
    b["shift_changes"] = ["05:45-06:15", "17:45-18:15"]
    return check(Config(behaviour=b, zones=[
        Zone("trench", "work_area", [(30, -60), (45, -60), (45, -30), (30, -30)]),
        Zone("fuel store", "restricted", [(30, 50), (40, 50), (40, 70), (30, 70)])]))


def back_and_forth(t: float, length: float, speed: float) -> float:
    d = t * speed % (2 * length)
    return d if d <= length else 2 * length - d


@dataclass
class Walk:
    about: str
    where: Callable[[float], tuple[float, float] | None]    # None = out of the picture
    minutes: float
    clock: int
    expect: str | None          # highest level it should reach; None = must stay quiet
    error_m: float = 1.5


WALKS = {
    # Should be reported
    "stands at night": Walk("stands 2 m from the fence for 4 min at night",
                            lambda t: (38, 0), 4, NIGHT, "CHECK"),
    "paces at night": Walk("paces 10 m up and down beside the fence, 4 min at night",
                           lambda t: (38, back_and_forth(t, 10, 1)), 4, NIGHT, "CHECK"),
    "outside at night": Walk("stands just outside the fence for 4 min at night",
                             lambda t: (42, 0), 4, NIGHT, "CHECK"),
    "very long": Walk("stands by the fence for 8 min at night", lambda t: (38, 0), 8, NIGHT, "ALERT"),
    "daytime": Walk("stands by the fence for 4 min at noon", lambda t: (38, 0), 4, NOON, "WATCH"),
    "restricted": Walk("stands by the fence inside the fuel store, 4 min at night",
                       lambda t: (38, 60), 4, NIGHT, "ALERT"),
    "gate at night": Walk("stands at the gate for 4 min at night", lambda t: (38, 100), 4, NIGHT, "CHECK"),
    "runs at fence": Walk("runs 24 m straight at the fence at night",
                          lambda t: (14 + min(t * 4, 24), 0), 0.25, NIGHT, "ALERT"),
    "runs along": Walk("runs along the fence at night", lambda t: (20, t * 4), 0.25, NIGHT, "CHECK"),
    "climbs over": Walk("walks over the fence and in, at night", lambda t: (50 - t * 0.7, 0), 0.5, NIGHT, "ALERT"),
    "runs at noon": Walk("runs across open ground at noon", lambda t: (5, t * 4), 0.25, NOON, "WATCH"),
    # Normal: must stay quiet
    "shift run": Walk("runs for the gate at shift change", lambda t: (10 + min(t * 4, 28), 100), 0.25, SHIFT, None),
    "brisk walk": Walk("walks briskly at 2 m/s at night", lambda t: (5, t * 2), 2, NIGHT, None),
    "short dash": Walk("dashes 6 m out of the rain at night, then walks",
                       lambda t: (5, t * 4 if t < 1.5 else 6 + (t - 1.5)), 0.5, NIGHT, None),
    "runs in work area": Walk("runs inside the work area at noon",
                              lambda t: (33, -58 + min(t * 4, 26)), 0.15, NOON, None),
    "number swap": Walk("stands still, but the tracker jumps between two people 15 m apart",
                        lambda t: (5, 15 * (int(t / 3) % 2)), 2, NIGHT, None),
    "guard": Walk("guard walks 300 m of fence and back, 8 min at night",
                  lambda t: (38, -150 + back_and_forth(t, 300, 1.3)), 8, NIGHT, None),
    "guard pauses": Walk("guard walks the fence, stopping 20 s every 50 m, at night",
                         lambda t: (38, -150 + 50 * (t // 58.5) + min(t % 58.5, 38.5) * 1.3), 5, NIGHT, None),
    "worker": Walk("works in the marked work area by the fence for 10 min at noon",
                   lambda t: (38, -45 + back_and_forth(t, 5, 0.5)), 10, NOON, None),
    "shift change": Walk("waits at the gate for 5 min in working hours", lambda t: (38, 100), 5, NOON, None),
    "walks past": Walk("walks up to the fence, waits 30 s and leaves, at night",
                       lambda t: (min(38, 10 + t), 0) if t < 58 else (38 - (t - 58), 0), 1.5, NIGHT, None),
    "further in": Walk("stands 12 m inside the fence for 8 min at night", lambda t: (28, 0), 8, NIGHT, None),
    # Not enough to go on: must not guess
    "glimpses": Walk("there 10 min at night, but seen for 2 s once every 25 s",
                     lambda t: (38, 0) if t % 25 < 2 else None, 10, NIGHT, None),
    "too far to place": Walk("stands by the fence 4 min at night, position only good to 9 m",
                             lambda t: (38, 0), 4, NIGHT, None, error_m=9),
}


def play(walk: Walk, seed: int = 0, cfg: Config | None = None, say=lambda text: None) -> list[str]:
    """Walk it past the reader, with position mistakes like the real ones: one
    that stays the same all visit, plus a new one each frame."""
    rng = random.Random(seed)
    off = (rng.gauss(0, 0.7), rng.gauss(0, 0.7))
    reader = BehaviourReader(cfg or site(), say=say, minute_of_day=lambda: walk.clock)
    alerts = []
    for i in range(int(walk.minutes * 60 * FPS)):
        t = i / FPS
        p = walk.where(t)
        seen = [] if p is None else [Observation(
            t, 1, (p[0] + off[0] + rng.gauss(0, 0.8), p[1] + off[1] + rng.gauss(0, 0.8)), walk.error_m)]
        alerts += reader.observe(t, seen)
    return alerts

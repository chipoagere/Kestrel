"""
Step 4, Score: behaviour + place + time of day = WATCH, CHECK, ALERT or nothing.

Just adding up points from the settings file, so any result can be worked out
by hand. Clothing, looks and identity aren't here and can't be added by a
setting.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from .. import geometry
from ..config import within_hours
from .recognise import CANT_TELL, CROSSING, NEAR_FENCE, RUNNING, Behaviour

LEVELS = ("WATCH", "CHECK", "ALERT")
EDGE_M = 2.0        # positions wobble: this close to a work area counts as in it


@dataclass
class Score:
    level: str | None           # None = normal, nothing to report
    points: int
    why: list[str]
    working_hours: bool
    restricted: str = ""        # name of the restricted zone they're in, if any


def normal_here(b: Behaviour, cfg, minute_of_day: int) -> str:
    """Why this is ordinary here and now, or "" if it isn't."""
    if any(z.kind == "restricted" and geometry.point_in_polygon(b.position, z.points) for z in cfg.zones):
        return ""
    s = cfg.behaviour
    if b.name == RUNNING and any(within_hours(h, minute_of_day) for h in s["shift_changes"]):
        return "shift change"
    if within_hours(cfg.working_hours, minute_of_day):
        for z in cfg.zones:
            if z.kind == "work_area" and geometry.inside_with_margin(b.position, z.points, EDGE_M):
                return f"inside work area '{z.name}'"
        for g in s["gates"]:
            if math.dist(b.position, g["position"]) <= g["radius_m"]:
                return f"at {g['name']}"
    return ""


def score(b: Behaviour, cfg, minute_of_day: int) -> Score:
    s, pts = cfg.behaviour, cfg.behaviour["points"]
    working = within_hours(cfg.working_hours, minute_of_day)
    if b.name == CANT_TELL:
        return Score(None, 0, [b.name], working)
    normal = normal_here(b, cfg, minute_of_day)
    if normal:
        return Score(None, 0, [f"normal: {normal}"], working)

    total, why = 0, []

    def add(rule: str, reason: str) -> None:
        nonlocal total
        total += pts[rule]
        why.append(f"+{pts[rule]} {reason}")

    if b.name == NEAR_FENCE:
        r = s["near_fence"]
        add("very_long" if b.watched_s >= r["very_long_s"] else
            "long" if b.watched_s >= r["long_s"] else "first", f"near the fence for {b.watched_s:.0f} s")
    elif b.name == RUNNING:
        add("running", f"running at about {b.speed_mps:.0f} m/s for {b.watched_s:.0f} s")
        if b.towards:
            add("towards_fence", f"towards the {b.towards}")
    elif b.name == CROSSING:
        add("crossing", f"crossed the {b.place}")
    if not working:
        add("outside_working_hours", "outside working hours")
    restricted = next((z.name for z in cfg.zones if z.kind == "restricted"
                       and geometry.point_in_polygon(b.position, z.points)), "")
    if restricted:
        add("restricted_zone", f"inside restricted zone '{restricted}'")
    level = None
    for name in LEVELS:
        if total >= s["levels"][name.lower()]:
            level = name
    return Score(level, total, why, working, restricted)

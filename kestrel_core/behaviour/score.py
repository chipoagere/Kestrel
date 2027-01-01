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
from .recognise import NEAR_FENCE, Behaviour

LEVELS = ("WATCH", "CHECK", "ALERT")


@dataclass
class Score:
    level: str | None           # None = normal, nothing to report
    points: int
    why: list[str]
    working_hours: bool
    restricted: str = ""        # name of the restricted zone they're in, if any


def score(b: Behaviour, cfg, minute_of_day: int) -> Score:
    s, pts = cfg.behaviour, cfg.behaviour["points"]
    working = within_hours(cfg.working_hours, minute_of_day)
    if b.name != NEAR_FENCE:
        return Score(None, 0, [b.name], working)

    inside = {z.kind: z.name for z in cfg.zones if geometry.point_in_polygon(b.position, z.points)}
    restricted = inside.get("restricted", "")
    # Things that make staying by the fence ordinary, in working hours only.
    if working and not restricted:
        if "work_area" in inside:
            return Score(None, 0, [f"normal: inside work area '{inside['work_area']}'"], working)
        for g in s["gates"]:
            if math.dist(b.position, g["position"]) <= g["radius_m"]:
                return Score(None, 0, [f"normal: at {g['name']}"], working)

    r = s["near_fence"]
    step = ("very_long" if b.watched_s >= r["very_long_s"] else
            "long" if b.watched_s >= r["long_s"] else "first")
    total, why = pts[step], [f"+{pts[step]} near the fence for {b.watched_s:.0f} s"]
    if not working:
        total += pts["outside_working_hours"]
        why.append(f"+{pts['outside_working_hours']} outside working hours")
    if restricted:
        total += pts["restricted_zone"]
        why.append(f"+{pts['restricted_zone']} inside restricted zone '{restricted}'")
    level = None
    for name in LEVELS:
        if total >= s["levels"][name.lower()]:
            level = name
    return Score(level, total, why, working, restricted)

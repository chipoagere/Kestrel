"""
Step 2, Measure: turn points into metres and seconds, and say how far to
trust them. Nothing here decides whether anything is suspicious.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import median

from .. import geometry
from .tracks import Point

GPS_ERROR_M = 1.0                   # the drone's own position wobbles about this much
ANGLE_ERROR_RAD = math.radians(2)   # camera tilt, box edge and uneven ground together
VIDEO_LAG_S = 0.2                   # the picture is a little older than the drone's heading


def ground_error(distance_m: float, height_m: float, turn_rate_dps: float = 0.0) -> float:
    """Roughly how many metres out a ground position could be.

    Looking almost straight down, a small angle mistake moves the spot a few
    centimetres. Looking far away at a shallow angle, the same mistake moves
    it many metres. Turning adds more, because the picture lags the compass.
    """
    if height_m <= 0:
        return math.inf
    tilt = (height_m ** 2 + distance_m ** 2) / height_m * ANGLE_ERROR_RAD
    turning = distance_m * math.radians(abs(turn_rate_dps)) * VIDEO_LAG_S
    return math.sqrt(GPS_ERROR_M ** 2 + tilt ** 2 + turning ** 2)


def on_fence(p, line) -> tuple[float, float]:
    """(metres from the fence, metres along it) for the nearest spot on it."""
    best, walked = (math.inf, 0.0), 0.0
    for a, b in zip(line, line[1:]):
        dn, de = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dn, de)
        # How far along this piece the nearest spot is, kept within its ends.
        along = max(0.0, min(length, ((p[0] - a[0]) * dn + (p[1] - a[1]) * de) / length))
        d = math.dist(p, (a[0] + dn * along / length, a[1] + de * along / length))
        best = min(best, (d, walked + along))
        walked += length
    return best


@dataclass
class Stay:
    """A stretch of time somebody spent near one part of a fence."""
    watched_s: float        # time we really saw them there
    span_s: float           # first to last sighting, including gaps
    position: tuple[float, float]
    error_m: float
    detector: float


def stay_near(points: list[Point], line, r: dict) -> Stay | None:
    """How long the person has now been staying near this fence.

    Walks back in time from the newest point and stops when they:
      * were away from this stretch for more than leave_s, or
      * weren't seen at all for more than lost_s.
    The stretch matters: a guard walking the fence is always near it, but
    never stays on the same stretch_m of it.
    """
    here: list[Point] = []
    lo = hi = newer = away_since = None
    away = 0
    for p in reversed(points):
        if newer is not None and newer - p.t > r["lost_s"]:
            break
        newer = p.t
        if p.north is None:
            continue                            # couldn't tell: not evidence either way
        d, along = on_fence((p.north, p.east), line)
        # Too vague to say which side of the limit they're on: same as not seen.
        if p.error_m > r["distance_m"] and d - p.error_m <= r["distance_m"]:
            continue
        new_lo, new_hi = min(along, along if lo is None else lo), max(along, along if hi is None else hi)
        if d > r["distance_m"] or new_hi - new_lo > r["stretch_m"]:
            away += 1
            away_since = p.t if away_since is None else away_since
            if away_since - p.t > r["leave_s"]:
                break
            continue
        lo, hi, away_since = new_lo, new_hi, None
        here.append(p)
    # Popping in and out, or only skirting the limit, isn't staying.
    if len(here) < 2 or len(here) < 2 * away:
        return None
    # Only count time between sightings that are close together. Whatever
    # happened in a longer gap, we didn't see it.
    steps = [b.t - a.t for a, b in zip(here[::-1], here[-2::-1])]
    return Stay(watched_s=sum(s for s in steps if s <= r["max_gap_s"]),
                span_s=here[0].t - here[-1].t,
                position=(median(p.north for p in here), median(p.east for p in here)),
                error_m=median(p.error_m for p in here),
                detector=median(p.detector for p in here))


def unreadable_s(points: list[Point], fences, r: dict) -> float:
    """Seconds, up to now, we could see somebody but not say whether they
    were near a fence."""
    total, newer = 0.0, None
    for p in reversed(points):
        if newer is not None and newer - p.t > r["lost_s"]:
            break
        if p.north is None or (p.error_m > r["distance_m"] and any(
                on_fence((p.north, p.east), f["points"])[0] - p.error_m <= r["distance_m"] for f in fences)):
            if newer is not None and newer - p.t <= r["max_gap_s"]:
                total += newer - p.t
        else:
            break                               # a clear sighting: we could tell
        newer = p.t
    return total


@dataclass
class Crossing:
    took_s: float
    start: tuple[float, float]
    end: tuple[float, float]
    error_m: float
    detector: float


def crossing(points: list[Point], line, r: dict) -> Crossing | None:
    """Has the person just gone from one side of this fence to the other?

    Both spots must be clearly off the line, by more than clear_m plus how
    vague the position is, so somebody walking beside it never counts."""
    def clear(p: Point) -> bool:
        return p.north is not None and on_fence((p.north, p.east), line)[0] > r["clear_m"] + p.error_m

    now = points[-1]
    if not clear(now):
        return None
    for p in reversed(points[:-1]):
        if now.t - p.t > r["within_s"]:
            return None
        if clear(p):
            # An odd number of crossings ends on the other side; an even one doesn't.
            times = sum(geometry.segments_intersect((p.north, p.east), (now.north, now.east), tuple(a), tuple(b))
                        for a, b in zip(line, line[1:]))
            if times % 2:
                return Crossing(now.t - p.t, (p.north, p.east), (now.north, now.east),
                                max(p.error_m, now.error_m), median((p.detector, now.detector)))
            return None             # they were already on this side
    return None


SPEED_WINDOW_S = 2.0        # speed is judged over this long; less is mostly noise
FASTEST_HUMAN_MPS = 11.0    # quicker than this is the tracker swapping two people
COMPASS = ("north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west")


def compass(frm, to) -> str:
    deg = math.degrees(math.atan2(to[1] - frm[1], to[0] - frm[0])) % 360
    return COMPASS[int((deg + 22.5) // 45) % 8]


@dataclass
class Run:
    lasted_s: float
    speed_mps: float
    start: tuple[float, float]
    end: tuple[float, float]
    error_m: float
    detector: float


def running(points: list[Point], r: dict) -> Run | None:
    """The run still going on at the newest point, if there is one.

    Every 2-second stretch of it has to be fast, so a single jump in the
    position estimate never counts as running."""
    clear: list[Point] = []
    for p in reversed(points):
        if p.north is None or p.error_m > r["max_error_m"]:
            break
        if clear:
            dt = clear[-1].t - p.t
            if dt > 1.5 or math.dist((p.north, p.east), (clear[-1].north, clear[-1].east)) > FASTEST_HUMAN_MPS * dt:
                break
        clear.append(p)
    clear.reverse()                 # oldest first
    first = None
    for i in range(len(clear) - 1, -1, -1):
        j = next((j for j in range(i - 1, -1, -1) if clear[i].t - clear[j].t >= SPEED_WINDOW_S), None)
        if j is None:
            break
        a, b = clear[j], clear[i]
        if math.dist((a.north, a.east), (b.north, b.east)) / (b.t - a.t) < r["speed_mps"]:
            break
        first = j
    if first is None:
        return None
    run = clear[first:]
    a, b = run[0], run[-1]
    seconds = b.t - a.t
    return Run(seconds, math.dist((a.north, a.east), (b.north, b.east)) / seconds,
               (a.north, a.east), (b.north, b.east),
               median(p.error_m for p in run), median(p.detector for p in run))

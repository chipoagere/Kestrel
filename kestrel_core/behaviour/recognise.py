"""
Step 3, Recognise: name the behaviour. One written rule for each.

A rule says what somebody is doing and how sure we are. Whether it matters
here and now is step 4's job.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import measure

NEAR_FENCE = "staying near the fence"
RUNNING = "running"
CROSSING = "crossing the fence"
CANT_TELL = "can't tell"
ENOUGH_TO_LOOK_S = 5       # by the fence this long: worth hovering to see more
CONFIDENCE = ("low", "medium", "high")


@dataclass
class Behaviour:
    name: str
    place: str = ""                 # which fence
    watched_s: float = 0.0
    span_s: float = 0.0
    position: tuple[float, float] | None = None
    confidence: str = "high"
    doubts: list[str] = field(default_factory=list)     # why confidence isn't higher
    speed_mps: float = 0.0          # running only
    heading: str = ""               # running only: "north-east"
    towards: str = ""               # running only: the fence they're running at, if any


def near_fence(points, settings: dict) -> Behaviour | None:
    """Somebody has been on one stretch of fence for at least first_s."""
    r, fences = settings["near_fence"], settings["fences"]
    stays = [(s, f) for f in fences if (s := measure.stay_near(points, f["points"], r))]
    if stays:
        stay, fence = max(stays, key=lambda x: x[0].watched_s)
        if stay.watched_s >= r["first_s"]:
            confidence, doubts = _how_sure(stay, settings["position"])
            return Behaviour(NEAR_FENCE, fence["name"], stay.watched_s, stay.span_s,
                             stay.position, confidence, doubts)
    if fences and measure.unreadable_s(points, fences, r) >= r["first_s"]:
        return Behaviour(CANT_TELL)
    return None


def may_be_staying(points, settings: dict) -> Behaviour | None:
    """Near the fence for a few seconds: too short to report, long enough to
    be worth the drone stopping for a proper look."""
    r = settings["near_fence"]
    for f in settings["fences"]:
        stay = measure.stay_near(points, f["points"], r)
        if stay and stay.watched_s >= ENOUGH_TO_LOOK_S:
            return Behaviour(NEAR_FENCE, f["name"], stay.watched_s, stay.span_s, stay.position)
    return None


def running(points, settings: dict) -> Behaviour | None:
    """Somebody has kept up a run for at least lasts_s."""
    r = settings["running"]
    run = measure.running(points, r)
    if run is None or run.lasted_s < r["lasts_s"]:
        return None
    towards, moved = "", run.speed_mps * run.lasted_s
    for f in settings["fences"]:
        before, after = (measure.on_fence(p, f["points"])[0] for p in (run.start, run.end))
        # Mostly closing in on it, not just passing at an angle.
        if after <= r["fence_within_m"] and before - after >= 0.7 * moved:
            towards = f["name"]
    confidence, doubts = _how_sure(run, settings["position"])
    return Behaviour(RUNNING, watched_s=run.lasted_s, span_s=run.lasted_s, position=run.end,
                     confidence=confidence, doubts=doubts, speed_mps=run.speed_mps,
                     heading=measure.compass(run.start, run.end), towards=towards)


def crossing(points, settings: dict) -> Behaviour | None:
    """Somebody was clearly on one side of a fence and is now on the other."""
    for f in settings["fences"]:
        c = measure.crossing(points, f["points"], settings["crossing"])
        if c:
            confidence, doubts = _how_sure(c, settings["position"])
            return Behaviour(CROSSING, f["name"], c.took_s, c.took_s, c.end, confidence, doubts,
                             heading=measure.compass(c.start, c.end))
    return None


RULES = (near_fence, running, crossing)


def _how_sure(seen: "measure.Stay | measure.Run | measure.Crossing", limits: dict) -> tuple[str, list[str]]:
    """Start at high and drop one step for each reason to doubt it."""
    doubts = []
    if seen.error_m > limits["good_error_m"]:
        doubts.append(f"position only known to about {seen.error_m:.0f} m")
    if isinstance(seen, measure.Stay) and seen.watched_s < 0.8 * seen.span_s:
        doubts.append("not in view the whole time")
    if seen.detector < 0.5:
        doubts.append("the picture of them is unclear")
    return CONFIDENCE[max(0, 2 - len(doubts))], doubts

"""
Step 3, Recognise: name the behaviour. One written rule for each.

A rule says what somebody is doing and how sure we are. Whether it matters
here and now is step 4's job.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import measure

NEAR_FENCE = "staying near the fence"
CANT_TELL = "can't tell"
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


def _how_sure(stay: measure.Stay, limits: dict) -> tuple[str, list[str]]:
    """Start at high and drop one step for each reason to doubt it."""
    doubts = []
    if stay.error_m > limits["good_error_m"]:
        doubts.append(f"position only known to about {stay.error_m:.0f} m")
    if stay.watched_s < 0.8 * stay.span_s:
        doubts.append("not in view the whole time")
    if stay.detector < 0.5:
        doubts.append("the picture of them is unclear")
    return CONFIDENCE[max(0, 2 - len(doubts))], doubts

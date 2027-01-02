"""
Step 5, Explain: one plain sentence a guard can act on.

It says what was seen, never what somebody is or why they might be there.
"""
from __future__ import annotations

from .recognise import CROSSING, RUNNING, Behaviour
from .score import Score


def duration(seconds: float) -> str:
    """Rounded down, so we never claim more time than we watched."""
    if seconds < 120:
        return f"{int(seconds)} seconds"
    return f"{int(seconds // 60)} minutes"


def sentence(b: Behaviour, s: Score, settings: dict) -> str:
    if b.name == CROSSING:
        what = f"one person crossed the {b.place}, heading {b.heading}"
    else:
        what = _running(b) if b.name == RUNNING else _near_fence(b, settings)
    if s.restricted:
        what += f", inside the restricted zone '{s.restricted}'"
    what += ", during working hours" if s.working_hours else ", outside working hours"
    doubts = f" ({'; '.join(b.doubts)})" if b.doubts else ""
    return f"{s.level}: {what}. Confidence: {b.confidence}{doubts}."


def _near_fence(b: Behaviour, settings: dict) -> str:
    near = f"within {settings['near_fence']['distance_m']:g} m of the {b.place}"
    if b.watched_s < 0.8 * b.span_s:
        return f"one person was seen {near} for {duration(b.watched_s)} in total, over {duration(b.span_s)}"
    return f"one person has stayed {near} for {duration(b.watched_s)}"


def _running(b: Behaviour) -> str:
    where = f"towards the {b.towards}" if b.towards else b.heading
    return f"one person ran {where} at about {b.speed_mps:.0f} m/s for {duration(b.watched_s)}"

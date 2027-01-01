"""
Read the behaviour reader's alerts (behaviour/alerts.jsonl, one JSON object a
line) as ordinary alerts, so the list, map and review buttons treat them like
any other. Only ever reads. A damaged line is skipped, never fatal.
"""
from __future__ import annotations

import json
import re

from .alerts_log import Alert, LogTail

LEVELS = ("WATCH", "CHECK", "ALERT")
# The sentence as written: "CHECK: one person ... hours. Confidence: medium (why)."
_TEXT_RE = re.compile(r"^(?:[A-Z]+: )?(.*?)(?: Confidence: .*)?$", re.S)


def parse(line: str) -> Alert | None:
    try:
        r = json.loads(line)
        level, sentence = r["level"], str(r["text"])
        if level not in LEVELS or not r["id"]:
            return None
        north, east = float(r["north"]), float(r["east"])
        what = _TEXT_RE.match(sentence).group(1)
        return Alert(stamp=str(r["time"]), level=level, person=int(r["person"]),
                     where=f"approx {north:.0f} m N, {east:.0f} m E of home",
                     reasons=[str(x) for x in r.get("why", [])], snapshot=r.get("photo") or None,
                     north_east=(north, east), alert_id=str(r["id"]), behaviour=str(r["behaviour"]),
                     sentence=what[:1].upper() + what[1:], confidence=str(r.get("confidence", "")),
                     doubts=[str(x) for x in r.get("doubts", [])])
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


class BehaviourTail(LogTail):
    def read_new_alerts(self) -> list[Alert]:
        return [a for a in map(parse, self._new_lines()) if a]

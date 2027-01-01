"""
The operator's verdict on each alert: "real" (real threat) or "false" (false
alarm), and who gave it.

Saved as one JSON object per line, appended, so an answer is never lost to a
half-written file and the history of changed minds is kept. The latest line
for an alert wins. Answers to the behaviour reader's alerts go in its own
reviews file, the one `read_behaviour.py` uses, so both show the same.
"""
from __future__ import annotations

import json
import os
import time

from kestrel_core.behaviour import records

VERDICTS = ("real", "false")


class Reviews:
    def __init__(self, path: str | None, behaviour: records.Records | None = None):
        """path=None keeps answers in memory only (used by demo mode)."""
        self.path = path
        self.behaviour = behaviour
        self._latest: dict[str, tuple[str, str]] = {}       # alert -> (verdict, who)
        for p in (path, behaviour.reviews_path if behaviour else None):
            if p and os.path.exists(p):
                for rec in records.read(p):
                    if rec.get("verdict") in VERDICTS and "alert" in rec:
                        self._latest[rec["alert"]] = (rec["verdict"], str(rec.get("by") or ""))

    def get(self, alert_key: str) -> str | None:
        return self._latest.get(alert_key, (None, ""))[0]

    def by(self, alert_key: str) -> str:
        """Who gave the answer; "" for answers from before names were kept."""
        return self._latest.get(alert_key, (None, ""))[1]

    def set(self, alert, verdict: str, by: str = "") -> None:
        if verdict not in VERDICTS:
            raise ValueError(f"verdict must be one of {VERDICTS}")
        if self.behaviour and alert.alert_id:
            self.behaviour.review(alert.alert_id, by, verdict)      # raises if it can't be saved
            self._latest[alert.key] = (verdict, by)
            return
        self._latest[alert.key] = (verdict, by)
        if not self.path:
            return
        rec = {"alert": alert.key, "verdict": verdict, "by": by,
               "reviewed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
               "level": alert.level, "person": alert.person,
               "snapshot": alert.snapshot}
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")

    def counts(self) -> dict[str, int]:
        out = {v: 0 for v in VERDICTS}
        for v, _ in self._latest.values():
            out[v] += 1
        return out

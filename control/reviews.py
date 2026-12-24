"""
The operator's verdict on each alert: "real" (real threat) or "false" (false alarm).

Saved as one JSON object per line, appended, so an answer is never lost to a
half-written file and the history of changed minds is kept. The latest line
for an alert wins.
"""
from __future__ import annotations

import json
import os
import time

VERDICTS = ("real", "false")


class Reviews:
    def __init__(self, path: str | None):
        """path=None keeps answers in memory only (used by demo mode)."""
        self.path = path
        self._latest: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        if not self.path or not os.path.exists(self.path):
            return
        with open(self.path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue  # skip a damaged line, keep the rest
                if isinstance(rec, dict) and rec.get("verdict") in VERDICTS and "alert" in rec:
                    self._latest[rec["alert"]] = rec["verdict"]

    def get(self, alert_key: str) -> str | None:
        return self._latest.get(alert_key)

    def set(self, alert, verdict: str) -> None:
        if verdict not in VERDICTS:
            raise ValueError(f"verdict must be one of {VERDICTS}")
        self._latest[alert.key] = verdict
        if not self.path:
            return
        rec = {"alert": alert.key, "verdict": verdict,
               "reviewed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
               "level": alert.level, "person": alert.person,
               "snapshot": alert.snapshot}
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")

    def counts(self) -> dict[str, int]:
        out = {v: 0 for v in VERDICTS}
        for v in self._latest.values():
            out[v] += 1
        return out

"""
What the behaviour reader writes down, all in the behaviour/ folder:

    alerts.jsonl           every alert, one per line, never edited
    reviews.jsonl          which person answered which alert, and what they said
    tracks/DATE.jsonl      where tracked people were; deleted after keep_days
"""
from __future__ import annotations

import json
import os
import time
from datetime import date, timedelta

DIRNAME = "behaviour"
VERDICTS = ("real", "false")


def _append(path: str, record: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def read(path: str) -> list[dict]:
    """Every readable line; a damaged one is skipped, not fatal."""
    out = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict):
                    out.append(rec)
    except FileNotFoundError:
        pass
    return out


class Records:
    def __init__(self, folder: str, keep_days: int, now=time.time):
        self.folder, self.keep_days, self.now = folder, keep_days, now
        self.alerts_path = os.path.join(folder, "alerts.jsonl")
        self.reviews_path = os.path.join(folder, "reviews.jsonl")
        self.tracks_dir = os.path.join(folder, "tracks")
        self._cleaned: date | None = None

    def track(self, person: int, p) -> None:
        today = date.fromtimestamp(self.now())
        if self._cleaned != today:          # at start-up, then once a day
            self.delete_old()
            self._cleaned = today
        _append(os.path.join(self.tracks_dir, f"{today}.jsonl"), {
            "time": round(self.now(), 2), "t": round(p.t, 2), "person": person,
            "north": None if p.north is None else round(p.north, 2),
            "east": None if p.east is None else round(p.east, 2),
            "error_m": round(p.error_m, 1), "detector": round(p.detector, 2)})

    def delete_old(self) -> list[str]:
        """Delete tracking files older than keep_days. Only files named as a
        date in our own folder; alerts and reviews are never touched."""
        oldest = date.fromtimestamp(self.now()) - timedelta(days=self.keep_days)
        gone = []
        for name in sorted(os.listdir(self.tracks_dir)) if os.path.isdir(self.tracks_dir) else []:
            try:
                old = name.endswith(".jsonl") and date.fromisoformat(name[:-6]) < oldest
            except ValueError:
                continue
            if old:
                os.remove(os.path.join(self.tracks_dir, name))
                gone.append(name)
        return gone

    def alert(self, record: dict) -> str:
        now = self.now()
        alert_id = (time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
                    + f"{int(now * 1000) % 1000:03d}-{record['person']}")
        _append(self.alerts_path, {"id": alert_id, "time": time.strftime(
            "%Y-%m-%d %H:%M:%S", time.localtime(now)), **record})
        return alert_id

    def review(self, alert_id: str, by: str, verdict: str, note: str = "") -> None:
        if not by.strip():
            raise ValueError("a review needs the reviewer's name")
        if verdict not in VERDICTS:
            raise ValueError(f"verdict must be one of {', '.join(VERDICTS)}")
        if alert_id not in {a.get("id") for a in read(self.alerts_path)}:
            raise ValueError(f"no alert {alert_id}")
        _append(self.reviews_path, {"alert": alert_id, "by": by.strip(), "verdict": verdict, "note": note,
                                    "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.now()))})

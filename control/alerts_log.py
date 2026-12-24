"""
Read the alerts that kestrel_core.alerts writes to intrusions.log.

A line looks like:
  2026-12-15 20:19:41 | ALERT HIGH | person #1 | approx 0 m N, 5 m E of home (lat .., lon ..)
  | +2 outside working hours; +2 moving fast | snapshot snapshots/x.jpg | For human review: ...

Only ALERT lines become alerts; WARNING lines are kept separately as plain
text. A malformed line is skipped, never fatal: the log is written by a
program that may have crashed halfway through a line.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

HUMAN_NOTE_PREFIX = "For human review"
_LEVEL_RE = re.compile(r"^ALERT (LOW|MEDIUM|HIGH)$")
_PERSON_RE = re.compile(r"^person #(\d+)$")
_POS_RE = re.compile(r"approx (-?\d+(?:\.\d+)?) m N, (-?\d+(?:\.\d+)?) m E")
_LATLON_RE = re.compile(r"lat (-?\d+(?:\.\d+)?), lon (-?\d+(?:\.\d+)?)")


@dataclass
class Alert:
    stamp: str                 # "YYYY-MM-DD HH:MM:SS" as written by Kestrel
    level: str                 # LOW / MEDIUM / HIGH
    person: int
    where: str
    reasons: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    snapshot: str | None = None            # path as written in the log
    north_east: tuple[float, float] | None = None
    lat_lon: tuple[float, float] | None = None
    simulated: bool = False

    @property
    def key(self) -> str:
        """Stable id for saving a review. The same person can trigger several
        alerts, so the time and level are part of it."""
        return f"{self.stamp}|{self.person}|{self.level}"


@dataclass
class Warning_:
    stamp: str
    text: str


def parse_line(line: str) -> Alert | Warning_ | None:
    parts = [p.strip() for p in line.rstrip("\n").split(" | ")]
    if len(parts) < 2:
        return None
    stamp, kind = parts[0], parts[1]
    if kind == "WARNING":
        return Warning_(stamp, " | ".join(parts[2:]))
    m = _LEVEL_RE.match(kind)
    if not m or len(parts) < 5:
        return None
    p = _PERSON_RE.match(parts[2])
    if not p:
        return None
    reasons = [r.strip() for r in parts[4].split(";") if r.strip()]
    alert = Alert(stamp=stamp, level=m.group(1), person=int(p.group(1)),
                  where=parts[3], reasons=reasons)
    for extra in parts[5:]:
        if extra.startswith("snapshot "):
            alert.snapshot = extra[len("snapshot "):].strip()
        elif not extra.startswith(HUMAN_NOTE_PREFIX):
            alert.notes.append(extra)
    pos = _POS_RE.search(alert.where)
    if pos:
        alert.north_east = (float(pos.group(1)), float(pos.group(2)))
    ll = _LATLON_RE.search(alert.where)
    if ll:
        alert.lat_lon = (float(ll.group(1)), float(ll.group(2)))
    return alert


def parse_lines(lines) -> tuple[list[Alert], list[Warning_]]:
    alerts, warnings = [], []
    for line in lines:
        item = parse_line(line)
        if isinstance(item, Alert):
            alerts.append(item)
        elif isinstance(item, Warning_):
            warnings.append(item)
    return alerts, warnings


def resolve_snapshot(alert: Alert, base_dir: str, snapshot_dir: str) -> str | None:
    """Find the photo on disk. Kestrel writes paths relative to the folder it
    ran in; fall back to looking the file name up in snapshot_dir."""
    if not alert.snapshot:
        return None
    candidates = [alert.snapshot] if os.path.isabs(alert.snapshot) else [
        os.path.join(base_dir, alert.snapshot)]
    candidates.append(os.path.join(snapshot_dir, os.path.basename(alert.snapshot)))
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None


class LogTail:
    """Re-reads only what was appended since last time. Starts again from the
    top if the file shrinks (rotated or cleared)."""

    def __init__(self, path: str):
        self.path = path
        self._offset = 0
        self._partial = ""

    def read_new(self) -> tuple[list[Alert], list[Warning_]]:
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return [], []
        if size < self._offset:
            self._offset, self._partial = 0, ""
        if size == self._offset:
            return [], []
        with open(self.path, encoding="utf-8", errors="replace") as f:
            f.seek(self._offset)
            chunk = f.read()
            self._offset = f.tell()
        text = self._partial + chunk
        lines = text.split("\n")
        self._partial = lines.pop()  # an unfinished last line waits for the rest
        return parse_lines(lines)

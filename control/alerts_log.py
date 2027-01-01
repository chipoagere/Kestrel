"""
Read the alerts that kestrel_core.alerts writes to intrusions.log.

A line looks like:
  2026-12-15 20:19:41 | ALERT HIGH | person #1 | approx 0 m N, 5 m E of home (lat .., lon ..)
  | +2 outside working hours; +2 moving fast | snapshot snapshots/x.jpg | For human review: ...

Only ALERT lines become alerts; WARNING lines are kept separately as plain
text. Reports also read SESSION lines (a Kestrel run started) and SEEN lines
(a later position of someone already alerted on); see parse_all. A malformed line is skipped, never fatal: the log is written by a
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
_FRAME_RE = re.compile(r"^frame (\d+)$")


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
    frame_no: int | None = None            # camera frame, logged since reports were added
    # Only for alerts from the behaviour reader (see behaviour_log.py):
    alert_id: str = ""
    behaviour: str = ""                    # "staying near the fence", "running"
    sentence: str = ""
    confidence: str = ""
    doubts: list[str] = field(default_factory=list)     # why confidence isn't higher

    @property
    def key(self) -> str:
        """Stable id for saving a review. The same person can trigger several
        alerts, so the time and level are part of it."""
        return self.alert_id or f"{self.stamp}|{self.person}|{self.level}"


@dataclass
class Warning_:
    stamp: str
    text: str


@dataclass
class SessionMark:
    """A Kestrel run started. text is the rest of the line (config, source, link)."""
    stamp: str
    text: str

    @property
    def source(self) -> str:
        m = re.search(r"\bsource (\w+)", self.text)
        return m.group(1) if m else "unknown"


@dataclass
class Sighting:
    """A later position of someone already alerted on."""
    stamp: str
    person: int
    where: str
    north_east: tuple[float, float] | None = None
    lat_lon: tuple[float, float] | None = None


@dataclass
class LogData:
    """Everything in the log that reports use, in file order."""
    alerts: list[Alert] = field(default_factory=list)
    warnings: list[Warning_] = field(default_factory=list)
    sessions: list[SessionMark] = field(default_factory=list)
    sightings: list[Sighting] = field(default_factory=list)
    order: list[object] = field(default_factory=list)    # all of the above, as written

    def add(self, item) -> None:
        bucket = {Alert: self.alerts, Warning_: self.warnings, SessionMark: self.sessions,
                  Sighting: self.sightings}.get(type(item))
        if bucket is not None:
            bucket.append(item)
            self.order.append(item)


def _positions(where: str):
    pos, ll = _POS_RE.search(where), _LATLON_RE.search(where)
    return ((float(pos.group(1)), float(pos.group(2))) if pos else None,
            (float(ll.group(1)), float(ll.group(2))) if ll else None)


def parse_line(line: str) -> Alert | Warning_ | SessionMark | Sighting | None:
    parts = [p.strip() for p in line.rstrip("\n").split(" | ")]
    if len(parts) < 2:
        return None
    stamp, kind = parts[0], parts[1]
    if kind == "WARNING":
        return Warning_(stamp, " | ".join(parts[2:]))
    if kind == "SESSION":
        return SessionMark(stamp, " | ".join(parts[3:] if parts[2:3] == ["started"] else parts[2:]))
    if kind == "SEEN":
        p = _PERSON_RE.match(parts[2]) if len(parts) >= 4 else None
        if not p:
            return None
        ne, ll = _positions(parts[3])
        return Sighting(stamp, int(p.group(1)), parts[3], ne, ll)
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
        fm = _FRAME_RE.match(extra)
        if extra.startswith("snapshot "):
            alert.snapshot = extra[len("snapshot "):].strip()
        elif fm:
            alert.frame_no = int(fm.group(1))
        elif not extra.startswith(HUMAN_NOTE_PREFIX):
            alert.notes.append(extra)
    alert.north_east, alert.lat_lon = _positions(alert.where)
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


def parse_all(lines) -> LogData:
    data = LogData()
    for line in lines:
        item = parse_line(line)
        if item is not None:
            data.add(item)
    return data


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
    top if the file shrinks (rotated or cleared). Only ever reads the log."""

    def __init__(self, path: str):
        self.path = path
        self._offset = 0
        self._partial = ""
        self.restarted = False      # True after a read that started again from the top

    def read_new(self) -> tuple[list[Alert], list[Warning_]]:
        return parse_lines(self._new_lines())

    def read_new_all(self) -> LogData:
        """Like read_new, with sessions and sightings too (for reports)."""
        return parse_all(self._new_lines())

    def _new_lines(self) -> list[str]:
        self.restarted = False
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return []
        if size < self._offset:
            self._offset, self._partial = 0, ""
            self.restarted = True
        if size == self._offset:
            return []
        with open(self.path, encoding="utf-8", errors="replace") as f:
            f.seek(self._offset)
            chunk = f.read()
            self._offset = f.tell()
        text = self._partial + chunk
        lines = text.split("\n")
        self._partial = lines.pop()  # an unfinished last line waits for the rest
        return lines

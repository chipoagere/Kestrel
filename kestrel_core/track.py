"""
Where the drone was, second by second.

Kestrel appends one line a second to tracks/YYYY-MM-DD.csv (next to
intrusions.log, one file per local day) while it runs. Kestrel Control reads
them to show the drone's position at any past moment.

Line: unix time, north m, east m, altitude m, heading deg, battery % (or
empty), armed 0/1, mode.
"""
from __future__ import annotations

import bisect
import os
import time
from datetime import date, datetime
from typing import NamedTuple

DIRNAME = "tracks"
EVERY_S = 1.0
STALE_S = 2.0        # a position older than this isn't where the drone is now
MAX_GAP_S = 3.0      # further than this from any sample: position unknown


class Sample(NamedTuple):
    t: float
    north: float
    east: float
    alt: float
    heading: float
    battery: float | None
    armed: bool
    mode: str


def day_of(t: float) -> date:
    return datetime.fromtimestamp(t).date()


def format_line(s: Sample) -> str:
    batt = "" if s.battery is None else f"{s.battery:.0f}"
    mode = s.mode.replace(",", " ").replace("\n", " ")
    return (f"{s.t:.1f},{s.north:.2f},{s.east:.2f},{s.alt:.1f},{s.heading:.0f},"
            f"{batt},{int(s.armed)},{mode}\n")


def parse_line(line: str) -> Sample | None:
    parts = line.strip().split(",")
    if len(parts) != 8:
        return None
    try:
        t, n, e, alt, hdg = (float(v) for v in parts[:5])
        return Sample(t, n, e, alt, hdg, float(parts[5]) if parts[5] else None,
                      parts[6] == "1", parts[7])
    except ValueError:
        return None


def sample_from(tel, t: float) -> Sample:
    return Sample(t, tel.north, tel.east, tel.alt, tel.heading_deg, tel.battery_pct, tel.armed, tel.mode)


class Recorder:
    """Writes the track. Record keeping only: a failure is reported once and
    never reaches the flight code."""

    def __init__(self, folder: str, warn=print):
        self.folder = folder
        self.warn = warn
        self._last = 0.0
        self._failed = False

    def record(self, tel) -> None:
        now = time.monotonic()
        if now - self._last < EVERY_S or tel.t_position <= 0 or now - tel.t_position > STALE_S:
            return
        self._last = now
        try:
            s = sample_from(tel, time.time())
            os.makedirs(self.folder, exist_ok=True)
            with open(os.path.join(self.folder, f"{day_of(s.t)}.csv"), "a", encoding="utf-8") as f:
                f.write(format_line(s))
            self._failed = False
        except Exception as e:
            if not self._failed:
                self._failed = True
                self.warn(f"could not record the drone's position: {e}")


class TrackStore:
    """Reads tracks a day at a time, picking up new lines as they are written.
    With no folder it holds only what add() is given (the demo)."""

    def __init__(self, folder: str | None):
        self.folder = folder
        self._days: dict[date, list[Sample]] = {}
        self._offsets: dict[date, int] = {}

    def add(self, s: Sample) -> None:
        self._insert(self._days.setdefault(day_of(s.t), []), s)

    @staticmethod
    def _insert(samples: list[Sample], s: Sample) -> None:
        if samples and s.t < samples[-1].t:      # the computer's clock was set back
            bisect.insort(samples, s, key=lambda x: x.t)
        else:
            samples.append(s)

    def days(self) -> list[date]:
        found = set(d for d, s in self._days.items() if s)
        try:
            names = os.listdir(self.folder) if self.folder else []
        except OSError:
            names = []
        for name in names:
            try:
                if name.endswith(".csv"):
                    found.add(date.fromisoformat(name[:-4]))
            except ValueError:
                pass
        return sorted(found)

    def day(self, d: date) -> list[Sample]:
        samples = self._days.setdefault(d, [])
        if not self.folder:
            return samples
        path = os.path.join(self.folder, f"{d}.csv")
        try:
            size = os.path.getsize(path)
            offset = self._offsets.get(d, 0)
            if size < offset:                    # replaced by a shorter file
                samples.clear()
                offset = 0
            if size > offset:
                with open(path, "rb") as f:
                    f.seek(offset)
                    data = f.read()
                end = data.rfind(b"\n") + 1      # leave a half-written line for next time
                for line in data[:end].decode("utf-8", "replace").splitlines():
                    s = parse_line(line)
                    if s:
                        self._insert(samples, s)
                self._offsets[d] = offset + end
        except OSError:
            pass                                 # no file, or the share is busy: keep what we have
        return samples

    def nearest(self, t: float) -> Sample | None:
        """The recorded sample closest to t on that day, however far off."""
        samples = self.day(day_of(t))
        i = bisect.bisect_left(samples, t, key=lambda s: s.t)
        near = samples[max(0, i - 1):i + 1]
        return min(near, key=lambda s: abs(s.t - t)) if near else None

    def at(self, t: float) -> Sample | None:
        """Where the drone was at t, or None if that wasn't recorded."""
        s = self.nearest(t)
        return s if s and abs(s.t - t) <= MAX_GAP_S else None

    def path(self, t: float, seconds: float) -> list[list[tuple[float, float]]]:
        """The way it came: the last `seconds` up to t, split where recording stopped."""
        samples = self.day(day_of(t))
        i = bisect.bisect_left(samples, t - seconds, key=lambda s: s.t)
        j = bisect.bisect_right(samples, t + 0.5, key=lambda s: s.t)
        runs: list[list[tuple[float, float]]] = []
        last = None
        for s in samples[i:j]:
            if last is None or s.t - last > MAX_GAP_S:
                runs.append([])
            runs[-1].append((s.north, s.east))
            last = s.t
        return runs

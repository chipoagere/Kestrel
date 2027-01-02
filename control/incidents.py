"""
Incidents and reports, built only from what Kestrel wrote in intrusions.log.

Nothing here identifies anyone, guesses why someone was there, or invents an
activity. "person #12" is the tracker's number for a box on screen, not an
identity. Kestrel only sees people while the drone is looking, so movement
between drone passes is unknown and is reported as a gap, never drawn.

Read only: this module never writes to intrusions.log or the photos.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from kestrel_core.geometry import point_in_polygon

from .alerts_log import Alert, LogData, SessionMark, Sighting, Warning_

# ---------- thresholds (shown in the app and the PDF) ----------

GROUP_DISTANCE_M = 10.0      # alerts this close...
GROUP_WINDOW_S = 120.0       # ...and this close in time are one incident
SESSION_GAP_S = 30 * 60      # older logs: a gap this long starts a new session
GAP_S = 30.0                 # sightings further apart than this: not observed in between
MIN_POINTS = 2               # fewer positions than this: not enough data
MIN_OBSERVED_S = 10.0        # observed for less than this: not enough data
STATIONARY_M = 5.0           # every position within this of each other: stationary
LOITER_S = 60.0              # observed at least this long...
LOITER_M = 15.0              # ...staying within this of the centre: loitering
HOTSPOT_CELL_M = 10.0        # hotspot grid
SIM_HOME = (-35.363261, 149.165293)   # ArduPilot SITL's default start point
SIM_HOME_RADIUS_M = 500.0

THRESHOLDS = [
    ("One incident", f"alerts within {GROUP_DISTANCE_M:g} m and {GROUP_WINDOW_S / 60:g} min of each "
                     "other, or the same tracker number within "
                     f"{GROUP_WINDOW_S / 60:g} min; never two people seen in the same frame"),
    ("Same frame", "the same logged frame number; for older lines without one, "
                   "two different tracker numbers alerted in the same second"),
    ("Not enough data", f"fewer than {MIN_POINTS} positions, or observed for under {MIN_OBSERVED_S:g} s"),
    ("Stationary", f"every position within {STATIONARY_M:g} m of each other"),
    ("Loitering", f"observed for at least {LOITER_S:g} s, staying within {LOITER_M:g} m of the centre"),
    ("Moving", "observed long enough, and neither stationary nor loitering"),
    ("Entering a restricted zone", "any position inside a restricted zone, or a scoring reason "
                                   "naming one"),
    ("Not observed", f"a gap of more than {GAP_S:g} s between positions: movement unknown"),
    ("Session", "from one SESSION line (written when Kestrel starts) to the next, or to Kestrel's own "
                f"'exiting' line; for older logs without SESSION lines, also a gap of {SESSION_GAP_S // 60} min"),
    ("Hotspot", f"{HOTSPOT_CELL_M:g} m grid cells, counted by where each incident was first seen"),
]

LEVELS = ("LOW", "MEDIUM", "HIGH")
RANK = {"LOW": 0, "MEDIUM": 1, "HIGH": 2}
NO_ZONE = "no zone"
REVIEW_REAL, REVIEW_FALSE, REVIEW_NONE = "real", "false", "not reviewed"
REVIEW_TEXT = {REVIEW_REAL: "Real threat", REVIEW_FALSE: "False alarm", REVIEW_NONE: "Not reviewed"}
_REASON_RE = re.compile(r"^([+-]\d+)\s+(.*)$")
_RESTRICTED_REASON_RE = re.compile(r"restricted zone '([^']+)'")
# The three ways kestrel_core.assessment says somebody was in a zone.
_ZONE_REASON_RE = re.compile(r"inside (?:work area|restricted zone|fence buffer) '([^']+)'")
_NUM_RE = re.compile(r"(?<![\d:.])\d+(?:\.\d+)?(?![\d:])")   # measurements, not clock times


def parse_stamp(stamp: str) -> datetime | None:
    try:
        return datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


def _dist(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _near_sim_home(lat_lon) -> bool:
    if not lat_lon:
        return False
    dn = math.radians(lat_lon[0] - SIM_HOME[0]) * 6378137
    de = math.radians(lat_lon[1] - SIM_HOME[1]) * 6378137 * math.cos(math.radians(SIM_HOME[0]))
    return math.hypot(dn, de) <= SIM_HOME_RADIUS_M


# ---------- sessions ----------

@dataclass
class Session:
    number: int
    start: datetime
    end: datetime
    source: str = "unknown"          # simulator / drone / demo / unknown
    note: str = ""
    inferred: bool = True            # no SESSION line: worked out from gaps
    simulated: bool = False
    sim_reason: str = ""

    @property
    def short(self) -> str:
        return f"{self.number} \u00b7 {self.start:%d %b %H:%M}" + (" \u00b7 SIM" if self.simulated else "")

    @property
    def label(self) -> str:
        same_day = self.start.date() == self.end.date()
        end = self.end.strftime("%H:%M") if same_day else self.end.strftime("%d %b %H:%M")
        sim = " \u00b7 SIMULATED" if self.simulated else ""
        return f"Session {self.number} \u00b7 {self.start:%d %b %H:%M}\u2013{end}{sim}"


def build_sessions(order: list) -> tuple[list[Session], dict[int, int]]:
    """Split the log into Kestrel runs. Returns the sessions and, for each
    item in `order` (by id()), its session number."""
    sessions: list[Session] = []
    of_item: dict[int, int] = {}
    cur: Session | None = None
    ended = False
    for item in order:
        t = parse_stamp(item.stamp)
        if t is None:
            continue
        # The gap rule is only for older logs: a run that logged its own
        # SESSION line keeps going through quiet spells until the next one.
        starts = (cur is None or isinstance(item, SessionMark) or ended
                  or (cur.inferred and (t - cur.end).total_seconds() > SESSION_GAP_S))
        if starts:
            cur = Session(len(sessions) + 1, t, t)
            if isinstance(item, SessionMark):
                cur.source, cur.note, cur.inferred = item.source, item.text, False
            sessions.append(cur)
            ended = False
        cur.end = max(cur.end, t)
        of_item[id(item)] = cur.number
        if isinstance(item, Warning_) and item.text.startswith("exiting"):
            ended = True
    return sessions, of_item


def mark_simulated(sessions: list[Session], alerts_by_session: dict[int, list[Alert]]) -> None:
    for s in sessions:
        alerts = alerts_by_session.get(s.number, [])
        if s.source == "simulator":
            s.simulated, s.sim_reason = True, "Kestrel logged that it ran with the simulator"
        elif any(a.simulated for a in alerts):
            s.simulated, s.sim_reason = True, "demo data"
        elif s.source == "unknown" and any(_near_sim_home(a.lat_lon) for a in alerts):
            s.simulated, s.sim_reason = True, ("positions at ArduPilot's simulator start point "
                                               f"({SIM_HOME[0]:.4f}, {SIM_HOME[1]:.4f})")


# ---------- zones ----------

def zones_at(ne, zones) -> list:
    if ne is None:
        return []
    return [z for z in zones if len(z.points) >= 3 and point_in_polygon(ne, z.points)]


def zones_names_at(ne, zones) -> list[str]:
    return [z.name for z in zones_at(ne, zones)]


def alert_zones(a: Alert, zones) -> list[str]:
    """Zones an alert was in: the ones its logged position falls in, plus the
    ones Kestrel named in its reasons. The position alone isn't enough: the
    log rounds it to whole metres, so 39.8 is logged as 40, which is off the
    edge of a strip that ends at 40."""
    names = zones_names_at(a.north_east, zones)
    for r in a.reasons:
        m = _ZONE_REASON_RE.search(r)
        if m and m.group(1) not in names:
            names.append(m.group(1))
    return names


# ---------- incidents ----------

@dataclass
class Point:
    t: datetime
    ne: tuple[float, float]
    source: str                      # "alert" or "seen"


@dataclass
class Movement:
    first_seen: datetime
    last_seen: datetime
    observed_s: float                # time actually observed (gaps excluded)
    span_s: float                    # first to last seen
    path: list[list[Point]]          # segments; a new segment after each gap
    distance_m: float | None         # along the path, gaps excluded; None if unknown
    spread_m: float | None           # largest distance between any two positions
    zones_entered: list[str]
    label: str
    why: str
    gaps: int

    @property
    def points(self) -> list[Point]:
        return [p for seg in self.path for p in seg]


@dataclass
class Incident:
    alerts: list[Alert]
    session: int
    sightings: list[Sighting] = field(default_factory=list)
    number: int = 0
    zones: list[str] = field(default_factory=list)          # names, in the order entered
    restricted: list[str] = field(default_factory=list)
    movement: Movement | None = None
    review: str = REVIEW_NONE
    simulated: bool = False
    photos: list[tuple[Alert, str | None]] = field(default_factory=list)   # (alert, file on disk)

    @property
    def id(self) -> str:
        """Stable while the log grows: the first alert never changes."""
        return self.alerts[0].key

    @property
    def level(self) -> str:
        return max((a.level for a in self.alerts), key=lambda lv: RANK.get(lv, 0))

    @property
    def persons(self) -> list[int]:
        return sorted({a.person for a in self.alerts})

    @property
    def first(self) -> datetime:
        return self.movement.first_seen

    @property
    def last(self) -> datetime:
        return self.movement.last_seen

    @property
    def missing_photos(self) -> int:
        return sum(1 for a, path in self.photos if path is None)

    @property
    def zone_label(self) -> str:
        return ", ".join(self.zones) if self.zones else NO_ZONE

    @property
    def reasons(self) -> list[str]:
        """Every distinct scoring reason, highest score first."""
        seen = {}
        for a in self.alerts:
            for r in a.reasons:
                if r != "SIMULATED":
                    seen.setdefault(r, None)

        def score(r):
            m = _REASON_RE.match(r)
            return -int(m.group(1)) if m else 0
        return sorted(seen, key=score)


def same_frame(a: Alert, b: Alert) -> bool:
    """Two different people in one camera frame."""
    if a.person == b.person:
        return False
    if a.frame_no is not None and b.frame_no is not None:
        return a.frame_no == b.frame_no
    return a.stamp == b.stamp


def _together(alerts: list[Alert]) -> set[frozenset]:
    """Pairs of tracker numbers seen in the same frame: certainly two people."""
    pairs = set()
    by_stamp = defaultdict(list)
    for a in alerts:
        by_stamp[a.stamp].append(a)
    for group in by_stamp.values():
        for i, a in enumerate(group):
            for b in group[i + 1:]:
                if same_frame(a, b):
                    pairs.add(frozenset((a.person, b.person)))
    frames = defaultdict(list)
    for a in alerts:
        if a.frame_no is not None:
            frames[a.frame_no].append(a)
    for group in frames.values():
        for i, a in enumerate(group):
            for b in group[i + 1:]:
                if a.person != b.person:
                    pairs.add(frozenset((a.person, b.person)))
    return pairs


def group_incidents(alerts: list[Alert], session_of: dict[int, int]) -> list[Incident]:
    """Alerts within GROUP_DISTANCE_M and GROUP_WINDOW_S of an incident's
    recent alerts join it (chained), as do alerts with the same tracker
    number within GROUP_WINDOW_S. Two people seen in the same frame never
    end up in one incident."""
    timed = [(parse_stamp(a.stamp), a) for a in alerts]
    timed = sorted([x for x in timed if x[0] is not None], key=lambda x: x[0])
    apart = _together([a for _, a in timed])
    incidents: list[Incident] = []
    times: dict[int, list[tuple[datetime, Alert]]] = {}
    for t, a in timed:
        s = session_of.get(id(a), 0)
        best, best_score = None, None
        for inc in incidents:
            if inc.session != s:
                continue
            recent = [(ti, ai) for ti, ai in times[id(inc)] if (t - ti).total_seconds() <= GROUP_WINDOW_S]
            if not recent:
                continue
            if any(frozenset((a.person, p)) in apart for p in inc.persons if p != a.person):
                continue
            same_track = any(ai.person == a.person for _, ai in recent)
            close = [_dist(a.north_east, ai.north_east) for _, ai in recent
                     if a.north_east is not None and ai.north_east is not None]
            near = bool(close) and min(close) <= GROUP_DISTANCE_M
            if not (same_track or near):
                continue
            score = (0 if same_track else 1, min(close) if close else 0.0,
                     min((t - ti).total_seconds() for ti, _ in recent))
            if best_score is None or score < best_score:
                best, best_score = inc, score
        if best is None:
            best = Incident(alerts=[], session=s)
            incidents.append(best)
            times[id(best)] = []
        best.alerts.append(a)
        times[id(best)].append((t, a))
    return incidents


def attach_sightings(incidents: list[Incident], sightings: list[Sighting],
                     session_of: dict[int, int]) -> None:
    """A SEEN line joins the incident with that tracker number in the same
    session whose last record is no more than GROUP_WINDOW_S before it."""
    for s in sorted(sightings, key=lambda x: x.stamp):
        t = parse_stamp(s.stamp)
        if t is None:
            continue
        best = None
        for inc in incidents:
            if inc.session != session_of.get(id(s), 0) or s.person not in inc.persons:
                continue
            stamps = [parse_stamp(a.stamp) for a in inc.alerts] + [parse_stamp(x.stamp) for x in inc.sightings]
            first, last = min(stamps), max(stamps)
            if first - timedelta(seconds=1) <= t <= last + timedelta(seconds=GROUP_WINDOW_S):
                if best is None or last > best[1]:
                    best = (inc, last)
        if best:
            best[0].sightings.append(s)


def analyse_movement(inc: Incident, zones) -> Movement:
    stamps = [parse_stamp(a.stamp) for a in inc.alerts] + [parse_stamp(s.stamp) for s in inc.sightings]
    stamps = [t for t in stamps if t]
    first, last = min(stamps), max(stamps)
    pts = {}
    for a in inc.alerts:
        if a.north_east is not None:
            pts.setdefault((a.stamp, a.north_east), Point(parse_stamp(a.stamp), a.north_east, "alert"))
    for s in inc.sightings:
        if s.north_east is not None:
            pts.setdefault((s.stamp, s.north_east), Point(parse_stamp(s.stamp), s.north_east, "seen"))
    points = sorted(pts.values(), key=lambda p: p.t)

    segments: list[list[Point]] = []
    for p in points:
        if segments and (p.t - segments[-1][-1].t).total_seconds() <= GAP_S:
            segments[-1].append(p)
        else:
            segments.append([p])
    gaps = max(0, len(segments) - 1)
    observed = sum((seg[-1].t - seg[0].t).total_seconds() for seg in segments)
    distance = sum(_dist(a.ne, b.ne) for seg in segments for a, b in zip(seg, seg[1:])) if points else None
    spread = max((_dist(a.ne, b.ne) for i, a in enumerate(points) for b in points[i + 1:]), default=0.0) \
        if points else None

    entered, restricted = [], []
    for p in points:
        for z in zones_at(p.ne, zones):
            if z.name not in entered:
                entered.append(z.name)
            if z.kind == "restricted" and z.name not in restricted:
                restricted.append(z.name)
    for a in inc.alerts:
        entered += [name for name in alert_zones(a, zones) if name not in entered]
        for r in a.reasons:
            m = _RESTRICTED_REASON_RE.search(r)
            if m and m.group(1) not in restricted:
                restricted.append(m.group(1))
    inc.zones, inc.restricted = entered, restricted

    if restricted:
        where = ", ".join(f"'{n}'" for n in restricted)
        label, why = "entering a restricted zone", f"seen inside restricted zone {where}"
        if points and len(points) >= 1 and zones_at(points[0].ne, [z for z in zones if z.name in restricted]):
            why += "; already inside when first seen, so the way in was not observed"
    elif len(points) < MIN_POINTS or observed < MIN_OBSERVED_S:
        label = "not enough data"
        why = (f"{len(points)} position{'s' if len(points) != 1 else ''}, observed {observed:.0f} s "
               f"(needs {MIN_POINTS}+ positions and {MIN_OBSERVED_S:g}+ s)")
    elif spread <= STATIONARY_M:
        label, why = "stationary", f"all {len(points)} positions within {spread:.1f} m (\u2264 {STATIONARY_M:g} m)"
    else:
        cn = sum(p.ne[0] for p in points) / len(points)
        ce = sum(p.ne[1] for p in points) / len(points)
        radius = max(_dist(p.ne, (cn, ce)) for p in points)
        if observed >= LOITER_S and radius <= LOITER_M:
            label, why = "loitering", (f"observed {observed:.0f} s (\u2265 {LOITER_S:g} s) within "
                                       f"{radius:.1f} m of the centre (\u2264 {LOITER_M:g} m)")
        else:
            label, why = "moving", f"{distance:.0f} m along the observed path in {observed:.0f} s"
    if gaps:
        why += f"; {gaps} gap{'s' if gaps > 1 else ''} not observed (between drone passes)"
    return Movement(first, last, observed, (last - first).total_seconds(), segments,
                    distance, spread, entered, label, why, gaps)


def review_of(inc: Incident, reviews) -> str:
    """Real if any alert was marked real; false alarm if every alert that was
    reviewed was a false alarm; otherwise not reviewed."""
    verdicts = [reviews.get(a.key) for a in inc.alerts] if reviews else []
    if "real" in verdicts:
        return REVIEW_REAL
    if "false" in verdicts:
        return REVIEW_FALSE
    return REVIEW_NONE


@dataclass
class Dataset:
    incidents: list[Incident]
    sessions: list[Session]
    warnings: list[tuple[Warning_, int]]
    zone_names: list[str]
    alerts: int
    sightings: int
    zones: list = field(default_factory=list)


def build(data: LogData, zones, reviews=None, find_photo=None) -> Dataset:
    """Everything the report needs, from the parsed log. find_photo(alert)
    returns the photo's path on disk, or None."""
    sessions, session_of = build_sessions(data.order)
    by_session = defaultdict(list)
    for a in data.alerts:
        by_session[session_of.get(id(a), 0)].append(a)
    mark_simulated(sessions, by_session)
    sim = {s.number: s.simulated for s in sessions}

    incidents = group_incidents(data.alerts, session_of)
    attach_sightings(incidents, data.sightings, session_of)
    for inc in incidents:
        inc.movement = analyse_movement(inc, zones)
        inc.review = review_of(inc, reviews)
        inc.simulated = sim.get(inc.session, False) or any(a.simulated for a in inc.alerts)
        inc.photos = [(a, find_photo(a) if (find_photo and a.snapshot) else None) for a in inc.alerts]
    incidents.sort(key=lambda i: i.first)
    for n, inc in enumerate(incidents, 1):
        inc.number = n
    return Dataset(incidents, sessions,
                   [(w, session_of.get(id(w), 0)) for w in data.warnings],
                   [z.name for z in zones], len(data.alerts), len(data.sightings), list(zones))


# ---------- filters ----------

@dataclass
class Filters:
    start: datetime | None = None
    end: datetime | None = None
    levels: set = field(default_factory=lambda: set(LEVELS))
    zones: set | None = None             # None = all; NO_ZONE matches incidents in no zone
    reviews: set = field(default_factory=lambda: {REVIEW_REAL, REVIEW_FALSE, REVIEW_NONE})
    sessions: set | None = None          # None = all

    def matches(self, inc: Incident) -> bool:
        if self.start and inc.last < self.start:
            return False
        if self.end and inc.first > self.end:
            return False
        if inc.level not in self.levels or inc.review not in self.reviews:
            return False
        if self.sessions is not None and inc.session not in self.sessions:
            return False
        if self.zones is not None:
            names = set(inc.zones) or {NO_ZONE}
            if not names & self.zones:
                return False
        return True

    def describe(self, sessions: list[Session] | None = None) -> list[tuple[str, str]]:
        fmt = "%d %b %Y %H:%M"
        by_no = {s.number: s for s in sessions or []}
        rows = [("Time", f"{self.start.strftime(fmt) if self.start else 'start of log'} \u2013 "
                         f"{self.end.strftime(fmt) if self.end else 'now'}"),
                ("Level", ", ".join(lv for lv in LEVELS if lv in self.levels) or "none"),
                ("Zone", "all" if self.zones is None else ", ".join(sorted(self.zones)) or "none"),
                ("Review", ", ".join(REVIEW_TEXT[r] for r in (REVIEW_REAL, REVIEW_FALSE, REVIEW_NONE)
                                     if r in self.reviews) or "none"),
                ("Session", "all" if self.sessions is None else
                 ", ".join(by_no[n].label if n in by_no else str(n) for n in sorted(self.sessions)) or "none")]
        return rows


# ---------- analysis ----------

@dataclass
class Report:
    dataset: Dataset
    filters: Filters
    incidents: list[Incident]

    @property
    def simulated(self) -> bool:
        return any(i.simulated for i in self.incidents)

    @property
    def all_simulated(self) -> bool:
        return bool(self.incidents) and all(i.simulated for i in self.incidents)

    @property
    def sessions(self) -> list[Session]:
        used = {i.session for i in self.incidents}
        return [s for s in self.dataset.sessions if s.number in used]

    def by_level(self) -> dict[str, int]:
        c = Counter(i.level for i in self.incidents)
        return {lv: c.get(lv, 0) for lv in LEVELS}

    def by_zone(self) -> dict[str, int]:
        c = Counter()
        for i in self.incidents:
            for z in (i.zones or [NO_ZONE]):
                c[z] += 1
        order = [z for z in self.dataset.zone_names if z in c] + sorted(z for z in c if z not in self.dataset.zone_names)
        return {z: c[z] for z in order}

    def by_hour(self, levels=LEVELS) -> list[int]:
        out = [0] * 24
        for i in self.incidents:
            if i.level in levels:
                out[i.first.hour] += 1
        return out

    def serious_by_zone_hour(self) -> dict[str, dict[int, int]]:
        table: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
        for i in self.incidents:
            if i.level in ("MEDIUM", "HIGH"):
                for z in (i.zones or [NO_ZONE]):
                    table[z][i.first.hour] += 1
        return {z: dict(h) for z, h in table.items()}

    def serious_reasons(self) -> list[tuple[str, int, int]]:
        """(reason, its score, how many MEDIUM/HIGH incidents gave it).
        Reasons that differ only in a measured number ("moving fast (~3.9
        m/s)") are counted together, showing the range of the first number."""
        groups: dict[tuple[str, int], dict] = {}
        for i in self.incidents:
            if i.level not in ("MEDIUM", "HIGH"):
                continue
            done = set()
            for r in i.reasons:
                m = _REASON_RE.match(r)
                text, s = (m.group(2), int(m.group(1))) if m else (r, 0)
                key = (_NUM_RE.sub("#", text), s)
                g = groups.setdefault(key, {"incidents": set(), "first": []})
                g["incidents"].add(i.number)
                nums = _NUM_RE.findall(text)
                if nums:
                    g["first"].append(float(nums[0]))
                done.add(key)
        out = []
        for (shape, s), g in groups.items():
            if g["first"]:
                lo, hi = min(g["first"]), max(g["first"])
                rng = f"{lo:g}" if lo == hi else f"{lo:g}\u2013{hi:g}"
                text = shape.replace("#", rng, 1).replace("#", "\u2026")
            else:
                text = shape
            out.append((text, s, len(g["incidents"])))
        return sorted(out, key=lambda x: (-x[2], -x[1]))

    def hotspots(self) -> list[dict]:
        cells: dict[tuple[int, int], list[Incident]] = defaultdict(list)
        for i in self.incidents:
            pts = i.movement.points
            if pts:
                ne = pts[0].ne
                cells[(math.floor(ne[0] / HOTSPOT_CELL_M), math.floor(ne[1] / HOTSPOT_CELL_M))].append(i)
        out = []
        for (cn, ce), incs in cells.items():
            out.append({"cell": (cn, ce),
                        "centre": ((cn + 0.5) * HOTSPOT_CELL_M, (ce + 0.5) * HOTSPOT_CELL_M),
                        "count": len(incs), "serious": sum(1 for i in incs if i.level != "LOW"),
                        "sessions": sorted({i.session for i in incs}),
                        "zones": sorted({z for i in incs for z in i.zones}),
                        "incidents": [i.number for i in incs]})
        return sorted(out, key=lambda c: (-c["count"], -c["serious"]))

    def repeat_locations(self) -> list[dict]:
        return [c for c in self.hotspots() if len(c["sessions"]) >= 2]

    def session_changes(self) -> list[dict]:
        rows, prev = [], None
        for s in self.sessions:
            incs = [i for i in self.incidents if i.session == s.number]
            row = {"session": s, "incidents": len(incs),
                   "levels": {lv: sum(1 for i in incs if i.level == lv) for lv in LEVELS},
                   "restricted": sum(1 for i in incs if i.restricted),
                   "hours": max(1e-9, (s.end - s.start).total_seconds() / 3600)}
            if prev:
                row["change"] = row["incidents"] - prev["incidents"]
                row["text"] = _change_text(prev, row)
            else:
                row["change"], row["text"] = None, "first session in this report"
            rows.append(row)
            prev = row
        return rows

    def attention(self, limit: int = 10) -> list[dict]:
        """Ranked items. Each score is the sum of the listed evidence weights,
        so the ranking can be checked by hand."""
        repeat_cells = {tuple(c["cell"]) for c in self.repeat_locations()}
        items = []
        for i in self.incidents:
            if i.review == REVIEW_FALSE:
                continue
            ev = []
            ev.append(({"HIGH": 30, "MEDIUM": 15, "LOW": 0}[i.level], f"{i.level} threat level"))
            if i.review == REVIEW_NONE:
                ev.append((10, "not reviewed yet"))
            else:
                ev.append((5, "marked as a real threat"))
            if i.restricted:
                ev.append((10, "in restricted zone " + ", ".join(f"'{z}'" for z in i.restricted)))
            pts = i.movement.points
            if pts and (math.floor(pts[0].ne[0] / HOTSPOT_CELL_M),
                        math.floor(pts[0].ne[1] / HOTSPOT_CELL_M)) in repeat_cells:
                ev.append((5, "a place with incidents in more than one session"))
            if i.missing_photos:
                ev.append((3, f"{i.missing_photos} photo{'s' if i.missing_photos > 1 else ''} missing"))
            score = sum(w for w, _ in ev)
            if score >= 15:
                items.append({"incident": i, "score": score, "evidence": [e for w, e in ev if w]})
        items.sort(key=lambda x: (-x["score"], -x["incident"].first.timestamp()))
        return items[:limit]

    def summary(self) -> list[str]:
        """Plain sentences, each one a count or fact from the log."""
        incs = self.incidents
        if not incs:
            return ["No incidents match these filters."]
        first, last = min(i.first for i in incs), max(i.last for i in incs)
        n_alerts = sum(len(i.alerts) for i in incs)
        sessions = self.sessions
        out = [f"Between {first:%d %b %Y %H:%M} and {last:%d %b %Y %H:%M}, Kestrel recorded "
               f"{_n(len(incs), 'incident')} from {_n(n_alerts, 'alert')} across "
               f"{_n(len(sessions), 'patrol session')}."]
        lv = self.by_level()
        parts = [f"{lv[k]} {k}" for k in ("HIGH", "MEDIUM", "LOW") if lv[k]]
        out.append(f"By threat level: {_join(parts)}.")
        zones = self.by_zone()
        named = {z: n for z, n in zones.items() if z != NO_ZONE}
        if named:
            top = max(named, key=named.get)
            out.append(f"The zone with the most incidents was '{top}' ({named[top]})"
                       + (f"; {zones[NO_ZONE]} were outside any mapped zone." if zones.get(NO_ZONE) else "."))
        else:
            out.append("None of these incidents were inside a mapped zone.")
        restricted = [i for i in incs if i.restricted]
        if restricted:
            names = sorted({z for i in restricted for z in i.restricted})
            out.append(f"{_n(len(restricted), 'incident')} involved a restricted zone ({_join(names)}).")
        hours = self.by_hour()
        peak = max(range(24), key=lambda h: hours[h])
        out.append(f"The busiest hour was {peak:02d}:00\u2013{(peak + 1) % 24:02d}:00, "
                   f"with {_n(hours[peak], 'incident')}.")
        r = Counter(i.review for i in incs)
        out.append(f"Reviews: {r[REVIEW_REAL]} marked real, {r[REVIEW_FALSE]} marked false alarm, "
                   f"{r[REVIEW_NONE]} not reviewed.")
        labels = Counter(i.movement.label for i in incs)
        out.append("Movement: " + _join([f"{n} {lab}" for lab, n in labels.most_common()]) + ".")
        missing = sum(i.missing_photos for i in incs)
        if missing:
            out.append(f"{_n(missing, 'photo')} named in the log could not be found.")
        if self.all_simulated:
            out.append("All of this data is SIMULATED.")
        elif self.simulated:
            out.append(f"{sum(1 for i in incs if i.simulated)} of these incidents are SIMULATED.")
        return out


def _n(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _join(items: list[str]) -> str:
    items = list(items)
    if len(items) <= 1:
        return "".join(items) or "none"
    return ", ".join(items[:-1]) + " and " + items[-1]


def _change_text(prev: dict, row: dict) -> str:
    d = row["incidents"] - prev["incidents"]
    s = (f"{_n(row['incidents'], 'incident')}, "
         + ("the same as" if d == 0 else f"{'up' if d > 0 else 'down'} {abs(d)} from")
         + f" {prev['incidents']} in session {prev['session'].number}")
    for lv in ("HIGH", "MEDIUM"):
        if row["levels"][lv] != prev["levels"][lv]:
            s += f"; {lv} {row['levels'][lv]} (was {prev['levels'][lv]})"
    if row["restricted"] != prev["restricted"]:
        s += f"; restricted zone {row['restricted']} (was {prev['restricted']})"
    return s


def make_report(dataset: Dataset, filters: Filters) -> Report:
    return Report(dataset, filters, [i for i in dataset.incidents if filters.matches(i)])


def fmt_duration(seconds: float | None) -> str:
    if seconds is None:
        return "\u2013"
    s = int(round(seconds))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min {s % 60:02d} s"
    return f"{s // 3600} h {(s % 3600) // 60:02d} min"

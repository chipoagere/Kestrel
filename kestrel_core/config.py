"""
Kestrel settings: what they are, which values are safe, and how they're saved.

This module asks no questions and flies nothing. Keeping the rules here means
the same checks protect every way a setting can get in: the wizard, someone
hand-editing config.yaml, and the tests.
"""
from __future__ import annotations

import copy
import math
import os
import re
from dataclasses import asdict, dataclass, field, fields

import yaml

from . import geometry

ZONE_KINDS = ("work_area", "restricted", "fence_buffer")

# Hard safety floors. These come from the safety rules, not from preference,
# so nothing (wizard or yaml) may go below them.
MIN_STANDOFF_M = 10.0
MIN_INVESTIGATE_ALT_FLOOR_M = 5.0

# (low, high, unit) for every plain number. One table so the wizard and the
# validator can never disagree about what's allowed.
RANGES = {
    "patrol_altitude_m": (5, 120, "m"),      # 120 m: common legal ceiling for drones
    "battery_return_pct": (15, 80, "%"),     # under 15% may not be enough to get home
    "scan_speed_dps": (5, 90, "deg/s"),      # faster than 90 blurs the camera
    "standoff_m": (MIN_STANDOFF_M, 200, "m"),
    "min_investigate_alt_m": (MIN_INVESTIGATE_ALT_FLOOR_M, 120, "m"),
    "geofence_margin_m": (2, 100, "m"),
    "observe_seconds": (5, 300, "s"),
    "lost_timeout_s": (2, 120, "s"),
}

_HOURS_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)$")
# Fewer than this many square metres means the points are basically a line.
_MIN_AREA_M2 = 1.0


def default_assessment() -> dict:
    """Suspicion rules. Phase 4 uses these; they live in config now so
    the file format is settled and site managers can tune them without code.
    Positive weights raise suspicion, negative weights lower it."""
    return {
        "weights": {
            "no_ppe": 2,
            "has_ppe": -2,
            "in_work_zone": -2,
            "in_restricted_zone": 3,
            "in_fence_buffer": 2,
            "outside_working_hours": 2,
            "at_night": 2,
            "loitering": 2,
            "running": 2,
            "approaching_fence": 3,
        },
        "thresholds": {"medium": 3, "high": 6},
        "loiter_seconds": 60,
        "loiter_radius_m": 5,
        "running_speed_mps": 3.0,
        "night_hours": "19:00-05:00",
    }


@dataclass
class Zone:
    name: str
    kind: str                         # one of ZONE_KINDS
    points: list[tuple[float, float]]  # (north, east) metres from home


@dataclass
class Config:
    patrol_altitude_m: float = 10.0
    # The old patrol.py route, so existing behaviour is the default.
    perimeter: list[tuple[float, float]] = field(
        default_factory=lambda: [(30.0, 0.0), (40.0, 25.0), (15.0, 45.0), (0.0, 0.0)])
    battery_return_pct: float = 30.0
    scan_speed_dps: float = 30.0
    standoff_m: float = 15.0
    min_investigate_alt_m: float = 8.0
    geofence_margin_m: float = 10.0
    working_hours: str = "06:00-18:00"
    zones: list[Zone] = field(default_factory=list)
    observe_seconds: float = 20.0
    lost_timeout_s: float = 10.0
    assessment: dict = field(default_factory=default_assessment)


class ConfigError(ValueError):
    """Carries every problem at once, so the user fixes them in one pass
    instead of one per run."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("Invalid config:\n" + "\n".join(f"  - {p}" for p in problems))


# ---------- small checks, also used by the wizard for instant feedback ----------

def check_number(name: str, value) -> list[str]:
    low, high, unit = RANGES[name]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return [f"{name} must be a number"]
    if not low <= value <= high:
        return [f"{name} must be between {low} and {high} {unit} (got {value})"]
    return []


def parse_hours(text: str) -> tuple[int, int]:
    """'06:00-18:00' -> (360, 1080) minutes after midnight. Raises ValueError."""
    m = _HOURS_RE.match(str(text).strip())
    if not m:
        raise ValueError(f"'{text}' is not in HH:MM-HH:MM form (24-hour clock)")
    start = int(m[1]) * 60 + int(m[2])
    end = int(m[3]) * 60 + int(m[4])
    if start == end:
        # Could mean "never" or "always"; refuse rather than guess.
        raise ValueError(f"'{text}' starts and ends at the same time")
    return start, end


def within_hours(text: str, minute_of_day: int) -> bool:
    """True if the time falls inside the window. Handles overnight windows
    like 19:00-05:00, which wrap past midnight."""
    start, end = parse_hours(text)
    if start < end:
        return start <= minute_of_day < end
    return minute_of_day >= start or minute_of_day < end


def check_hours(name: str, text) -> list[str]:
    try:
        parse_hours(text)
        return []
    except ValueError as e:
        return [f"{name}: {e}"]


def check_polygon(label: str, points) -> list[str]:
    if not isinstance(points, list) or len(points) < 3:
        return [f"{label} needs at least 3 points"]
    for p in points:
        if (not isinstance(p, (tuple, list)) or len(p) != 2
                or not all(isinstance(v, (int, float)) and not isinstance(v, bool)
                           and math.isfinite(v) for v in p)):
            return [f"{label}: every point must be a (north, east) pair of numbers"]
    pts = [tuple(p) for p in points]
    for i, p in enumerate(pts):
        if p == pts[(i + 1) % len(pts)]:
            return [f"{label}: point {p} is repeated back-to-back"]
    # Crossing check first: a symmetric figure-of-eight has zero net area and
    # would otherwise be misreported as "points in a line".
    if not geometry.is_simple_polygon(pts):
        return [f"{label}: the outline crosses itself; list the points in order around the edge"]
    if geometry.polygon_area(pts) < _MIN_AREA_M2:
        return [f"{label}: the points are in a line and enclose no area"]
    return []


def _check_assessment(a) -> list[str]:
    if not isinstance(a, dict):
        return ["assessment must be a mapping"]
    problems = []
    weights = a.get("weights")
    if not isinstance(weights, dict) or not weights:
        problems.append("assessment.weights must be a non-empty mapping")
    else:
        for k, v in weights.items():
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                problems.append(f"assessment.weights.{k} must be a number")
    t = a.get("thresholds")
    if (not isinstance(t, dict)
            or not all(isinstance(t.get(k), (int, float)) for k in ("medium", "high"))):
        problems.append("assessment.thresholds needs numeric 'medium' and 'high'")
    elif t["medium"] >= t["high"]:
        problems.append("assessment.thresholds: 'medium' must be below 'high'")
    for k in ("loiter_seconds", "loiter_radius_m", "running_speed_mps"):
        v = a.get(k)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
            problems.append(f"assessment.{k} must be a positive number")
    problems += check_hours("assessment.night_hours", a.get("night_hours"))
    return problems


# ---------- whole-config validation ----------

def validate(cfg: Config) -> list[str]:
    """Return every problem found (empty list = good to fly)."""
    problems = []
    for name in RANGES:
        problems += check_number(name, getattr(cfg, name))

    perimeter_problems = check_polygon("perimeter", cfg.perimeter)
    problems += perimeter_problems
    if not perimeter_problems and not problems_with(cfg, "geofence_margin_m"):
        # Take-off happens at home (0, 0). If home were outside the geofence,
        # the drone would break its own fence the moment it left the ground.
        if not geometry.inside_with_margin((0.0, 0.0), cfg.perimeter, cfg.geofence_margin_m):
            problems.append("home (0, 0) must be inside the perimeter or within the geofence margin")

    problems += check_hours("working_hours", cfg.working_hours)

    names = set()
    for i, z in enumerate(cfg.zones):
        label = f"zone '{z.name}'" if z.name else f"zone #{i + 1}"
        if not str(z.name).strip():
            problems.append(f"{label} needs a name")
        elif z.name in names:
            problems.append(f"{label}: zone names must be unique")
        names.add(z.name)
        if z.kind not in ZONE_KINDS:
            problems.append(f"{label}: kind must be one of {', '.join(ZONE_KINDS)}")
        problems += check_polygon(label, z.points)

    problems += _check_assessment(cfg.assessment)
    return problems


def problems_with(cfg: Config, name: str) -> list[str]:
    return check_number(name, getattr(cfg, name))


def check(cfg: Config) -> Config:
    problems = validate(cfg)
    if problems:
        raise ConfigError(problems)
    return cfg


# ---------- YAML in and out ----------

def to_dict(cfg: Config) -> dict:
    d = asdict(cfg)
    # YAML has no tuples; plain lists keep the file readable and hand-editable.
    d["perimeter"] = [list(p) for p in cfg.perimeter]
    for z in d["zones"]:
        z["points"] = [list(p) for p in z["points"]]
    return d


def _points(raw) -> list:
    if not isinstance(raw, list):
        return raw  # let check_polygon report it
    return [tuple(p) if isinstance(p, (list, tuple)) else p for p in raw]


def from_dict(data: dict) -> Config:
    """Build and validate a Config. Missing keys take defaults so older files
    keep working; unknown keys are rejected because they're usually typos
    (a misspelt 'standof_m' silently ignored would be a safety bug)."""
    if not isinstance(data, dict):
        raise ConfigError(["config file must contain a mapping of settings"])
    known = {f.name for f in fields(Config)}
    unknown = sorted(set(data) - known)
    if unknown:
        raise ConfigError([f"unknown setting '{k}'" for k in unknown])

    d = copy.deepcopy(data)
    cfg = Config()
    problems = []
    for name in RANGES:
        if name in d:
            v = d[name]
            # YAML gives ints for "10"; store floats so maths later is uniform.
            setattr(cfg, name, float(v) if isinstance(v, int) and not isinstance(v, bool) else v)
    if "perimeter" in d:
        cfg.perimeter = _points(d["perimeter"])
    if "working_hours" in d:
        cfg.working_hours = d["working_hours"]
    if "zones" in d:
        if not isinstance(d["zones"], list):
            problems.append("zones must be a list")
        else:
            cfg.zones = []
            for i, z in enumerate(d["zones"]):
                if not isinstance(z, dict):
                    problems.append(f"zone #{i + 1} must be a mapping with name, kind, points")
                    continue
                cfg.zones.append(Zone(name=str(z.get("name", "")), kind=z.get("kind"),
                                      points=_points(z.get("points"))))
    if "assessment" in d:
        # Fill in rules missing from older files, but keep the site's own values.
        merged = default_assessment()
        if isinstance(d["assessment"], dict):
            for k, v in d["assessment"].items():
                if isinstance(v, dict) and isinstance(merged.get(k), dict):
                    merged[k].update(v)
                else:
                    merged[k] = v
            cfg.assessment = merged
        else:
            cfg.assessment = d["assessment"]

    problems += validate(cfg)
    if problems:
        raise ConfigError(problems)
    return cfg


def load(path: str) -> Config:
    with open(path) as f:
        data = yaml.safe_load(f)  # safe_load: a config file must never run code
    return from_dict(data if data is not None else {})


def save(cfg: Config, path: str) -> None:
    check(cfg)  # never write a file we'd refuse to load
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write("# Kestrel settings. Written by the setup wizard; safe to edit by hand.\n"
                "# Positions are (north, east) metres from the take-off point.\n")
        yaml.safe_dump(to_dict(cfg), f, sort_keys=False, default_flow_style=None)
    # Write-then-rename so a crash mid-save can't leave a half-written config.
    os.replace(tmp, path)

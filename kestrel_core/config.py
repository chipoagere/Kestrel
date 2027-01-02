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
LEVELS = ("LOW", "MEDIUM", "HIGH")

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
    "reinvestigate_after_s": (0, 3600, "s"),
    # Camera tilt while patrolling: 0 = horizon, -90 = straight down. Must
    # look at least a little down, or ground positions can't be estimated.
    "gimbal_pitch_deg": (-90, -5, "deg"),
}

_HOURS_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)$")
# Fewer than this many square metres means the points are basically a line.
_MIN_AREA_M2 = 1.0


REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def resolve_path(path: str) -> str:
    """Relative model paths work from any folder: try the current folder,
    then the Kestrel folder. (Otherwise ultralytics quietly downloads a fresh
    copy of yolo11n.pt into whatever folder you started from.)"""
    if not path or os.path.isabs(path) or os.path.exists(path):
        return path
    alt = os.path.join(REPO_DIR, path)
    return alt if os.path.exists(alt) else path


def default_assessment() -> dict:
    """Suspicion rules, tunable by site managers without touching code.
    Positive weights raise suspicion, negative weights lower it."""
    return {
        "weights": {
            "in_work_zone": -2,
            # 4 on its own reaches MEDIUM even during working hours (-1):
            # being in a restricted zone at all is worth a closer look.
            "in_restricted_zone": 4,
            "in_fence_buffer": 2,
            "during_working_hours": -1,
            "outside_working_hours": 2,
            "at_night": 2,
            "loitering": 2,
            "running": 2,
            "approaching_fence": 4,     # same reasoning as restricted
        },
        "thresholds": {"medium": 3, "high": 6},
        "loiter_seconds": 60,
        "loiter_radius_m": 5,
        "running_speed_mps": 3.0,
        "speed_window_s": 2.0,
        # "Approaching" = got at least approach_min_m closer to the fence
        # over approach_window_s while outside the perimeter.
        "approach_window_s": 5.0,
        "approach_min_m": 2.0,
        "night_hours": "19:00-05:00",
    }


def default_camera() -> dict:
    # Values from ardupilot_gazebo's gimbal_small_3d model (2.0 rad FOV).
    # hfov_deg must match the real lens: ground positions are worked out from it.
    # The zoom camera is a second, fixed lens on the same gimbal, used while
    # investigating. Port 0 = the drone hasn't got one.
    return {"udp_port": 5600, "hfov_deg": 114.6, "zoom_udp_port": 0, "zoom_hfov_deg": 30.0}


def default_detection() -> dict:
    # 0.35 catches small, distant people that 0.5 missed; confirm_frames
    # still filters one-frame false detections before anything is alerted.
    # The Kestrel tracker keeps IDs through short gaps, so a person who
    # flickers out of detection isn't re-counted from zero.
    return {"model": "yolo11n.pt", "confidence": 0.35, "confirm_frames": 3,
            "tracker": "kestrel_bytetrack.yaml"}


def default_behaviour() -> dict:
    """Limits for the behaviour reader (kestrel_core/behaviour). Without a
    fence it has nothing to measure from, so it stays off."""
    return {
        # Where the real fence is: {name: north fence, points: [[40, -5], [40, 40]]}.
        # Not the same as `perimeter`, which is the drone's route.
        "fences": [],
        # Standing at a gate in working hours is normal:
        # {name: main gate, position: [40, 10], radius_m: 6}
        "gates": [],
        # Running at these times is normal: ["05:45-06:15", "17:45-18:15"]
        "shift_changes": [],
        # Longest time to hover watching one person, on the drone's clock.
        "watch_max_s": 240,
        "keep_days": 30,            # then tracking data is deleted; can't be switched off
        "position": {
            "good_error_m": 2.0,    # worse than this lowers the confidence
            "min_person_px": 24,    # smaller than this in the picture: "can't tell"
        },
        "near_fence": {
            "distance_m": 5.0,      # this close counts as near
            "stretch_m": 20.0,      # "staying" = not moving further than this along it
            "first_s": 60,          # seconds actually watched there
            "long_s": 180,
            "very_long_s": 420,
            "max_gap_s": 3.0,       # a longer gap between sightings isn't counted as watched
            "lost_s": 30.0,         # unseen for longer than this: start again
            "leave_s": 5.0,         # away for longer than this: they left
        },
        "running": {
            "speed_mps": 3.0,       # a brisk walk is about 2
            "lasts_s": 3.0,         # this fast for at least this long
            "max_error_m": 4.0,     # vaguer than this: speed can't be told
            "fence_within_m": 30.0,  # "towards the fence" only counts this close
        },
        "crossing": {
            "clear_m": 2.0,         # this far past the line on both sides, or it doesn't count
            "within_s": 60.0,       # from clearly one side to clearly the other
        },
        "points": {"first": 1, "long": 2, "very_long": 3, "crossing": 3,
                   "running": 2, "towards_fence": 1,
                   "outside_working_hours": 1, "restricted_zone": 1},
        "levels": {"watch": 2, "check": 3, "alert": 4},
    }


# Nested settings sections and the function giving their defaults.
SECTIONS = {
    "assessment": default_assessment,
    "behaviour": default_behaviour,
    "camera": default_camera,
    "detection": default_detection,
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
    # Below here: not asked by the wizard; edit config.yaml to change.
    investigate_at: str = "MEDIUM"          # lowest suspicion level worth a closer look
    reinvestigate_after_s: float = 300.0    # don't re-check the same spot within this
    # Camera tilt for patrol and scans. With the stock ~98 deg vertical lens,
    # -45 sees from straight below the drone out to the horizon; a near-level
    # camera never sees people under the drone.
    gimbal_pitch_deg: float = -45.0
    connection: str = "tcp:127.0.0.1:5762"
    # A site made of GPS pins (sites/*.yaml). If set, it is flown instead of
    # `perimeter`. See gps_flight.py.
    site_file: str = ""
    # Worked out from that site at take-off, in metres; don't set by hand.
    # With a fence, `perimeter` is only the route, and the drone must stay
    # inside the fence. Without one, `perimeter` is both, as it always was.
    fence: list[tuple[float, float]] = field(default_factory=list)
    fence_gap_m: float = 0.0
    camera: dict = field(default_factory=default_camera)
    detection: dict = field(default_factory=default_detection)
    assessment: dict = field(default_factory=default_assessment)
    behaviour: dict = field(default_factory=default_behaviour)


class ConfigError(ValueError):
    """Carries every problem at once, so the user fixes them in one pass
    instead of one per run."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("Invalid config:\n" + "\n".join(f"  - {p}" for p in problems))


# ---------- small checks, also used by the wizard for instant feedback ----------

def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def check_number(name: str, value) -> list[str]:
    low, high, unit = RANGES[name]
    if not _is_num(value):
        return [f"{name} must be a number"]
    if not low <= value <= high:
        return [f"{name} must be between {low} and {high} {unit} (got {value})"]
    return []


def _check_range(label: str, value, low, high) -> list[str]:
    if not _is_num(value):
        return [f"{label} must be a number"]
    if not low <= value <= high:
        return [f"{label} must be between {low} and {high} (got {value})"]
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
        if not isinstance(p, (tuple, list)) or len(p) != 2 or not all(_is_num(v) for v in p):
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


def _check_assessment(a: dict) -> list[str]:
    problems = []
    for k, v in a["weights"].items():
        if not _is_num(v):
            problems.append(f"assessment.weights.{k} must be a number")
    t = a["thresholds"]
    if not (_is_num(t.get("medium")) and _is_num(t.get("high"))):
        problems.append("assessment.thresholds needs numeric 'medium' and 'high'")
    elif t["medium"] >= t["high"]:
        problems.append("assessment.thresholds: 'medium' must be below 'high'")
    for k in ("loiter_seconds", "loiter_radius_m", "running_speed_mps",
              "speed_window_s", "approach_window_s", "approach_min_m"):
        v = a.get(k)
        if not _is_num(v) or v <= 0:
            problems.append(f"assessment.{k} must be a positive number")
    problems += check_hours("assessment.night_hours", a.get("night_hours"))
    return problems


def _check_camera(cam: dict) -> list[str]:
    p = _check_range("camera.udp_port", cam["udp_port"], 1, 65535)
    p += _check_range("camera.hfov_deg", cam["hfov_deg"], 10, 170)
    if cam["zoom_udp_port"] != 0:
        p += _check_range("camera.zoom_udp_port", cam["zoom_udp_port"], 1, 65535)
        if cam["zoom_udp_port"] == cam["udp_port"]:
            p.append("camera.zoom_udp_port must differ from camera.udp_port")
    p += _check_range("camera.zoom_hfov_deg", cam["zoom_hfov_deg"], 2, 170)
    if not p and cam["zoom_udp_port"] and cam["zoom_hfov_deg"] >= cam["hfov_deg"]:
        p.append("camera.zoom_hfov_deg must be narrower than camera.hfov_deg")
    return p


def _check_detection(d: dict) -> list[str]:
    p = []
    if not isinstance(d["model"], str) or not d["model"].strip():
        p.append("detection.model must be a model file name")
    p += _check_range("detection.confidence", d["confidence"], 0.05, 0.95)
    if not isinstance(d["confirm_frames"], int) or isinstance(d["confirm_frames"], bool) \
            or not 1 <= d["confirm_frames"] <= 30:
        p.append("detection.confirm_frames must be a whole number from 1 to 30")
    if not isinstance(d["tracker"], str) or not d["tracker"].endswith(".yaml"):
        p.append("detection.tracker must be a tracker .yaml such as bytetrack.yaml")
    return p


def _is_point(p) -> bool:
    return isinstance(p, (list, tuple)) and len(p) == 2 and all(_is_num(v) for v in p)


def _check_behaviour(b: dict) -> list[str]:
    p = []
    for kind in ("fences", "gates"):
        if not isinstance(b[kind], list) or not all(isinstance(x, dict) for x in b[kind]):
            return [f"behaviour.{kind} must be a list"]
        names = [x.get("name") for x in b[kind]]
        if not all(isinstance(n, str) and n.strip() for n in names) or len(set(names)) < len(names):
            p.append(f"behaviour.{kind}: each needs its own name")
    for f in b["fences"]:
        label, pts = f"behaviour fence '{f.get('name')}'", f.get("points")
        if set(f) - {"name", "points"}:
            p.append(f"{label}: only name and points are allowed")
        if not isinstance(pts, list) or len(pts) < 2 or not all(_is_point(x) for x in pts):
            p.append(f"{label} needs at least 2 (north, east) points")
        elif any(list(x) == list(y) for x, y in zip(pts, pts[1:])):
            p.append(f"{label}: a point is repeated back-to-back")
    for g in b["gates"]:
        label = f"behaviour gate '{g.get('name')}'"
        if set(g) - {"name", "position", "radius_m"}:
            p.append(f"{label}: only name, position and radius_m are allowed")
        if not _is_point(g.get("position")):
            p.append(f"{label} needs a (north, east) position")
        p += _check_range(f"{label} radius_m", g.get("radius_m"), 1, 50)
    if not isinstance(b["shift_changes"], list):
        return p + ["behaviour.shift_changes must be a list of HH:MM-HH:MM times"]
    for hours in b["shift_changes"]:
        p += check_hours("behaviour.shift_changes", hours)
    p += _check_range("behaviour.watch_max_s", b["watch_max_s"], 20, 900)
    k = b["keep_days"]
    if not isinstance(k, int) or isinstance(k, bool) or not 1 <= k <= 365:
        p.append("behaviour.keep_days must be a whole number from 1 to 365")
    for section, name, low, high in (
            ("position", "good_error_m", 0.5, 20), ("position", "min_person_px", 10, 500),
            ("near_fence", "distance_m", 1, 50), ("near_fence", "stretch_m", 5, 200),
            # At least 10 s, so no setting can turn a glimpse into an alert.
            ("near_fence", "first_s", 10, 3600), ("near_fence", "long_s", 10, 3600),
            ("near_fence", "very_long_s", 10, 3600), ("near_fence", "max_gap_s", 1, 5),
            ("near_fence", "lost_s", 5, 300), ("near_fence", "leave_s", 1, 60),
            ("running", "speed_mps", 2, 10), ("running", "lasts_s", 2, 60),
            ("crossing", "clear_m", 0.5, 20), ("crossing", "within_s", 5, 600),
            ("running", "max_error_m", 0.5, 20), ("running", "fence_within_m", 1, 200),
            *(("points", k, 0, 10) for k in default_behaviour()["points"]),
            *(("levels", k, 1, 30) for k in default_behaviour()["levels"])):
        p += _check_range(f"behaviour.{section}.{name}", b[section][name], low, high)
    if not p:
        n, v = b["near_fence"], b["levels"]
        if not n["first_s"] < n["long_s"] < n["very_long_s"]:
            p.append("behaviour.near_fence: first_s, long_s and very_long_s must go up")
        if not v["watch"] < v["check"] < v["alert"]:
            p.append("behaviour.levels: watch, check and alert must go up")
    return p


# ---------- whole-config validation ----------

def validate(cfg: Config) -> list[str]:
    """Return every problem found (empty list = good to fly)."""
    problems = []
    for name in RANGES:
        problems += check_number(name, getattr(cfg, name))

    perimeter_problems = check_polygon("perimeter", cfg.perimeter)
    problems += perimeter_problems
    if not perimeter_problems and not check_number("geofence_margin_m", cfg.geofence_margin_m):
        # Take-off happens at home (0, 0). If home were outside the geofence,
        # the drone would break its own fence the moment it left the ground.
        if not cfg.fence and not geometry.inside_with_margin((0.0, 0.0), cfg.perimeter, cfg.geofence_margin_m):
            problems.append("home (0, 0) must be inside the perimeter or within the geofence margin")

    if cfg.fence:
        fence_problems = check_polygon("fence", cfg.fence) + _check_range("fence_gap_m", cfg.fence_gap_m, 5, 100)
        problems += fence_problems
        if not fence_problems and not perimeter_problems and not all(
                geometry.point_in_polygon(p, cfg.fence) for p in cfg.perimeter):
            problems.append("the route must be inside the fence")
    if not isinstance(cfg.site_file, str):
        problems.append("site_file must be a file name")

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

    # LOW would mean "investigate everyone", which isn't what the drone is for.
    if cfg.investigate_at not in ("MEDIUM", "HIGH"):
        problems.append("investigate_at must be MEDIUM or HIGH")
    if not isinstance(cfg.connection, str) or ":" not in cfg.connection:
        problems.append("connection must look like tcp:127.0.0.1:5762")

    for name, checker in (("assessment", _check_assessment), ("behaviour", _check_behaviour), ("camera", _check_camera),
                          ("detection", _check_detection)):
        problems += _section_shape(name, getattr(cfg, name)) or checker(getattr(cfg, name))
    return problems


def _section_shape(name: str, value) -> list[str]:
    """Same keys as the defaults, nothing missing, nothing extra (typos)."""
    default = SECTIONS[name]()
    if not isinstance(value, dict):
        return [f"{name} must be a mapping"]
    problems = []
    for k, dv in default.items():
        if k not in value:
            problems.append(f"{name}.{k} is missing")
        elif isinstance(dv, dict):
            if not isinstance(value[k], dict):
                problems.append(f"{name}.{k} must be a mapping")
                continue
            problems += [f"unknown setting '{name}.{k}.{x}'" for x in sorted(set(value[k]) - set(dv))]
    problems += [f"unknown setting '{name}.{x}'" for x in sorted(set(value) - set(default))]
    return problems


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
    d["fence"] = [list(p) for p in cfg.fence]
    for k in ("site_file", "fence", "fence_gap_m"):
        if not d[k]:
            del d[k]            # most sites don't use them: keep the file short
    for z in d["zones"]:
        z["points"] = [list(p) for p in z["points"]]
    return d


def _points(raw) -> list:
    if not isinstance(raw, list):
        return raw  # let check_polygon report it
    return [tuple(p) if isinstance(p, (list, tuple)) else p for p in raw]


def _merge(default: dict, given) -> dict:
    """Fill in keys missing from an older file, keep the site's own values,
    and keep unknown keys so validation can report them as typos."""
    if not isinstance(given, dict):
        return given
    merged = default
    for k, v in given.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = {**merged[k], **v}
        else:
            merged[k] = v
    return merged


def from_dict(data: dict) -> Config:
    """Build and validate a Config. Missing keys take defaults so older files
    keep working; unknown keys are rejected because they're usually typos
    (a misspelt 'standof_m' silently ignored would be a safety bug)."""
    if not isinstance(data, dict):
        raise ConfigError(["config file must contain a mapping of settings"])
    known = {f.name for f in fields(Config)}
    unknown = sorted(set(data) - known - {"ppe"})
    if unknown:
        raise ConfigError([f"unknown setting '{k}'" for k in unknown])

    d = copy.deepcopy(data)
    # Older files kept the patrol tilt as camera.patrol_pitch_deg; carry a
    # hand-set value over rather than rejecting the file as a typo.
    cam = d.get("camera")
    if isinstance(cam, dict) and "patrol_pitch_deg" in cam:
        old = cam.pop("patrol_pitch_deg")
        d.setdefault("gimbal_pitch_deg", old)
    # Clothing used to count towards the score. It no longer does, so drop
    # those settings from older files instead of refusing to load them.
    d.pop("ppe", None)
    weights = d["assessment"].get("weights") if isinstance(d.get("assessment"), dict) else None
    if isinstance(weights, dict):
        weights.pop("no_ppe", None)
        weights.pop("has_ppe", None)
    cfg = Config()
    problems = []
    for name in RANGES:
        if name in d:
            v = d[name]
            # YAML gives ints for "10"; store floats so maths later is uniform.
            setattr(cfg, name, float(v) if isinstance(v, int) and not isinstance(v, bool) else v)
    for name in ("working_hours", "investigate_at", "connection", "site_file", "fence_gap_m"):
        if name in d:
            setattr(cfg, name, d[name])
    if "perimeter" in d:
        cfg.perimeter = _points(d["perimeter"])
    if "fence" in d:
        cfg.fence = _points(d["fence"])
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
    for name, default in SECTIONS.items():
        if name in d:
            setattr(cfg, name, _merge(default(), d[name]))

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

"""
A site's fence as GPS pins: reading a location somebody typed or pasted, and
keeping the pins in a private file on this computer.

Nothing here flies anything; gps_flight.py gets a site ready to fly. A site is
"confirmed" only after somebody has looked at the finished shape on the map,
and any change to the shape takes that away again.

The rule throughout is never to guess. A pin in the wrong place is a drone in
the wrong place, so anything unclear is refused with a message saying what to
type instead.
"""
from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, unquote_plus, urlsplit

import yaml

from . import geometry, gps_maths

DIRNAME = "sites"       # kept out of git by .gitignore: a mine's boundary is private
GAP_M = 15.0            # how far inside the fence the drone flies, unless changed
GAP_RANGE_M = (5.0, 100.0)
BATTERY_MIN = 20.0      # minutes of flying on one battery, unless changed
BATTERY_RANGE_MIN = (3.0, 240.0)
RESERVE_PCT = 30.0      # Kestrel's usual "go home" battery level
SAME_SITE_M = 50_000    # pins further apart than this can't be one site
MAX_PINS = 100          # the drone looks round at every corner, and the autopilot's memory is small
HEIGHT_WARNING = ("Height is measured from the take-off point, not from the ground below. Over a pit the drone "
                  "is higher than it says; over a rock dump it is lower, and could hit it. Set a patrol height "
                  "that clears the highest ground, dump, mast and cable on the site.")
SPEED_MPS = 5.0         # for the time estimate only: on the slow side, so it isn't hopeful
EXAMPLES = "Try -20.1234, 30.5678 or 20\u00b07'24\"S 30\u00b034'4\"E, or a full Google Maps link."


# ---------- reading one location ----------

@dataclass
class Location:
    lat: float
    lon: float
    note: str = ""      # something the person should know, though it was accepted


# The different marks phones and keyboards use, turned into plain ones.
_PLAIN = str.maketrans({"\u2212": "-", "\u2013": "-", "\u00ba": "\u00b0", "\u02da": "\u00b0",
                        "\u2032": "'", "\u2019": "'", "\u2018": "'", "\u00b4": "'",
                        "\u2033": '"', "\u201d": '"', "\u201c": '"', "\u00a0": " ", "\u202f": " "})
_NUM = r"\d+(?:\.\d+)?"


def _half_pattern(n: str) -> str:
    """One half of a location: a letter before or after, degrees, then maybe
    minutes, then maybe seconds.  20.1234   -20.1234   20°7'24"S   S 20 7 24
    The parts must have a mark or a space between them, so one number is never
    cut in two."""
    return (rf"(?P<before{n}>[NSEW])?\s*(?P<sign{n}>[+-])?\s*(?P<deg{n}>{_NUM})\s*°?"
            rf"(?:(?<=[°\s])\s*(?P<min{n}>{_NUM})\s*'?"
            rf"(?:(?<=['\s])\s*(?P<sec{n}>{_NUM})\s*(?:\"|'')?)?)?"
            rf"\s*(?P<after{n}>[NSEW])?")


_WITH_COMMA = re.compile(rf"\s*{_half_pattern('1')}\s*[,;]\s*{_half_pattern('2')}\s*", re.I)
_DECIMAL_PAIR = re.compile(rf"\s*([+-]?{_NUM})\s+([+-]?{_NUM})\s*")
_PAIR = re.compile(r"\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*")


def parse_location(text: str) -> Location:
    """Typed or pasted text -> a Location. Raises ValueError with a message
    that can be shown to the person as it is."""
    text = text.strip().translate(_PLAIN)
    if not text:
        raise ValueError(f"Type or paste a location first. {EXAMPLES}")
    if re.match(r"(https?://|www\.|maps\.|goo\.gl|google\.)", text, re.I):
        return _from_link(text)
    return _from_text(text)


def _from_text(text: str) -> Location:
    halves = _split(text)
    if halves is None:
        raise ValueError(f"I can't read that as a location. {EXAMPLES}")
    (a, a_letter, a_places), (b, b_letter, b_places) = halves
    if bool(a_letter) != bool(b_letter):
        raise ValueError("Only one half has a letter (N, S, E or W). Put one on both halves, or on neither.")
    if a_letter:
        # Letters say which half is which, so either order is fine.
        if (a_letter in "NS") == (b_letter in "NS"):
            raise ValueError("A location needs one N or S and one E or W.")
        if a_letter in "EW":
            a, b = b, a
    loc = _checked(a, b)
    if min(a_places, b_places) < 4:
        loc.note = ("That location has few decimal places, so it could be tens or hundreds of metres out. "
                    "Use at least 5 if you can.")
    return loc


def _split(text: str):
    """Text -> two (degrees, letter, decimal places) halves, or None."""
    m = _DECIMAL_PAIR.fullmatch(text)           # "-20.1234 30.5678", no comma
    if m:
        # Two whole numbers could be one half in degrees and minutes.
        if "." not in m[1] or "." not in m[2]:
            return None
        return [(float(v), "", len(v.partition(".")[2])) for v in m.groups()]
    if "," not in text and ";" not in text:
        # No comma: split after the first N/S/E/W letter, or before the second.
        letters = [x.start() for x in re.finditer("[NSEW]", text, re.I)]
        if len(letters) != 2:
            return None
        starts_with_letter = text[:letters[0]].strip() == ""
        cut = letters[1] if starts_with_letter else letters[0] + 1
        text = text[:cut] + "," + text[cut:]
    m = _WITH_COMMA.fullmatch(text)
    return [_half(m, "1"), _half(m, "2")] if m else None


def _half(m: re.Match, which: str) -> tuple[float, str, int]:
    """Degrees, minutes and seconds -> degrees. A minute is 1/60 of a degree
    and a second is 1/60 of a minute."""
    g = {k: m[k + which] for k in ("before", "sign", "deg", "min", "sec", "after")}
    if g["before"] and g["after"]:
        raise ValueError("There are too many letters (N, S, E, W) in that location.")
    letter = (g["before"] or g["after"] or "").upper()
    if letter and g["sign"]:
        raise ValueError("Use a minus sign or a letter (S or W), not both.")
    if (g["min"] and "." in g["deg"]) or (g["sec"] and "." in g["min"]):
        raise ValueError(f"I can't tell degrees, minutes and seconds apart there. {EXAMPLES}")
    minutes, seconds = float(g["min"] or 0), float(g["sec"] or 0)
    if minutes >= 60 or seconds >= 60:
        raise ValueError("Minutes and seconds must be less than 60.")
    value = float(g["deg"]) + minutes / 60 + seconds / 3600
    if g["sign"] == "-" or letter in ("S", "W"):
        value = -value
    # How finely it was given, as decimal places of a degree. A whole second
    # is about 30 m, close to 4 places; a whole minute is nearly 2 km.
    places = len((g["sec"] or g["min"] or g["deg"]).partition(".")[2])
    places += 4 if g["sec"] else 2 if g["min"] else 0
    return value, letter, places


def _checked(lat: float, lon: float) -> Location:
    if abs(lat) > 90 and abs(lat) <= 180 and abs(lon) <= 90:
        raise ValueError("Latitude can't be more than 90. The two numbers look swapped: latitude goes first.")
    if abs(lat) > 90 or abs(lon) > 180:
        raise ValueError("That isn't a place on Earth: latitude goes up to 90 and longitude up to 180.")
    if lat == 0 and lon == 0:
        raise ValueError("0, 0 is what a phone shows before it has a GPS fix. Wait for a fix and try again.")
    return Location(lat, lon)


def _from_link(text: str) -> Location:
    """Coordinates written inside a Google Maps link. Never opens the link."""
    url = urlsplit(text if "://" in text else "https://" + text)
    host = (url.hostname or "").lower()
    if host == "goo.gl" or host.endswith(".goo.gl"):
        raise ValueError("That's a short link, with no coordinates in it. Open it in a browser, wait for the "
                         "map, then copy the full link from the address bar.")
    if not re.fullmatch(r"(www\.|maps\.)?google\.[a-z]{2,3}(\.[a-z]{2})?", host):
        raise ValueError("That isn't a Google Maps link. Paste a full Google Maps link, or the coordinates.")
    path, query = unquote_plus(url.path), parse_qs(url.query)

    # 1. !3d..!4d.. is the place's own pin: the best answer when it's there.
    pins = set(re.findall(r"!3d(-?\d+(?:\.\d+)?)!4d(-?\d+(?:\.\d+)?)", path))
    if len(pins) > 1:
        raise ValueError("That link has more than one place in it. Open just the one corner and copy its link.")
    if pins:
        return _checked(*map(float, pins.pop()))
    # 2. A location somebody searched for or dropped a pin on.
    parts = [query[k][0] for k in ("q", "query", "ll") if k in query]
    parts += re.findall(r"/(?:place|search)/([^/@]+)", path)
    for part in parts:
        part = part.removeprefix("loc:").strip().translate(_PLAIN)
        if _PAIR.fullmatch(part) or "\u00b0" in part:
            return _from_text(part)
    # 3. @lat,lon is only the middle of the screen.
    m = re.search(r"/@(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)", path)
    if m and "/dir/" not in path:
        loc = _checked(float(m[1]), float(m[2]))
        loc.note = ("That link only says where the middle of the map was, not where a pin was. "
                    "Check it, or drop a pin on the corner and copy that link.")
        return loc
    raise ValueError("There are no coordinates in that link. In Google Maps, press and hold on the corner to "
                     "drop a pin, then copy the numbers it shows.")


# ---------- the pins ----------

@dataclass
class Pin:
    lat: float
    lon: float
    name: str = ""


@dataclass
class GpsSite:
    """The fence, as pins in order round the edge."""
    name: str
    pins: list[Pin] = field(default_factory=list)
    gap_m: float = GAP_M
    confirmed: bool = False
    battery_min: float = BATTERY_MIN
    source: str = ""        # where imported pins came from, and how exact that is

    def add(self, loc: Location, name: str = "") -> Pin:
        for i, p in enumerate(self.pins):
            # 6 decimal places is about 10 cm: the same location pasted twice.
            if round(p.lat, 6) == round(loc.lat, 6) and round(p.lon, 6) == round(loc.lon, 6):
                raise ValueError(f"That's exactly where pin {i + 1} already is.")
        pin = Pin(loc.lat, loc.lon, name.strip())
        self.pins.append(pin)
        self.confirmed = False
        return pin

    def place(self, index: int, lat: float, lon: float) -> None:
        """Put a pin somewhere else (dragged on the map)."""
        loc = _checked(lat, lon)
        self.pins[index].lat, self.pins[index].lon = loc.lat, loc.lon
        self.confirmed = False

    def remove(self, index: int) -> Pin:
        self.confirmed = False
        return self.pins.pop(index)

    def set_gap(self, metres: float) -> None:
        low, high = GAP_RANGE_M
        if not low <= metres <= high:
            raise ValueError(f"The safety gap must be between {low:g} and {high:g} m.")
        if metres != self.gap_m:
            self.gap_m, self.confirmed = float(metres), False

    def set_battery(self, minutes: float) -> None:
        low, high = BATTERY_RANGE_MIN
        if not low <= minutes <= high:
            raise ValueError(f"Battery time must be between {low:g} and {high:g} minutes.")
        self.battery_min = float(minutes)       # not part of the shape: stays confirmed

    def confirm(self) -> None:
        stops, _ = check(self)
        if stops:
            raise ValueError(stops[0])
        self.confirmed = True

    def move(self, index: int, by: int) -> int:
        """Move a pin up (-1) or down (+1) the list. Returns where it is now."""
        to = index + by
        if 0 <= index < len(self.pins) and 0 <= to < len(self.pins):
            self.pins.insert(to, self.pins.pop(index))
            self.confirmed = False
            return to
        return index


# ---------- the finished shape ----------

@dataclass
class Shape:
    """What the pins add up to."""
    problem: str = ""                   # why it can't be used yet, or ""
    length_m: float = 0.0               # all the way round the fence
    area_m2: float = 0.0
    routes: list[list[tuple[float, float]]] = field(default_factory=list)   # flight path, (lat, lon)
    route_m: float = 0.0
    patrol_s: float = 0.0               # about how long one lap takes


def measure(site: GpsSite, scan_dps: float = 30.0) -> Shape:
    """scan_dps: how fast the drone turns when it stops to look round."""
    if len(site.pins) < 3:
        return Shape("A fence needs at least 3 pins.")
    frame = gps_maths.LocalFrame(sum(p.lat for p in site.pins) / len(site.pins),
                                 sum(p.lon for p in site.pins) / len(site.pins))
    fence = [frame.to_metres(p.lat, p.lon) for p in site.pins]
    shape = Shape(length_m=gps_maths.loop_length(fence))
    if not geometry.is_simple_polygon(fence):
        shape.problem = "The fence lines cross each other. Put the pins in order round the edge."
        return shape                    # a crossed shape has no real inside, so no area either
    shape.area_m2 = geometry.polygon_area(fence)
    loops = gps_maths.inset(fence, site.gap_m)
    shape.routes = [[frame.to_latlon(*p) for p in loop] for loop in loops]
    if not loops:
        shape.problem = (f"There's no room to fly {site.gap_m:g} m inside this fence. "
                         "Check the pins, or make the safety gap smaller.")
    elif len(loops) > 1:
        shape.problem = (f"Part of the site is too narrow to fly through with a {site.gap_m:g} m gap each side, so the "
                         f"flight path is in {len(loops)} pieces. Make each piece its own site, or make the gap smaller.")
    shape.route_m = sum(map(gps_maths.loop_length, loops))
    shape.patrol_s = sum(patrol_seconds(loop, scan_dps) for loop in loops)
    return shape


def patrol_seconds(route, scan_dps: float) -> float:
    """One lap. At every corner the drone stops and turns all the way round,
    in four quarter turns with a short pause after each (see mission.py)."""
    return gps_maths.loop_length(route) / SPEED_MPS + len(route) * 4 * (90 / scan_dps + 0.5)


def clear_of_fence(gap: float) -> float:
    """How close to the fence a target may be. A little less than the gap,
    because a hovering drone drifts a metre or two."""
    return gap - min(3.0, 0.2 * gap)


# ---------- the checks ----------

def check(site: GpsSite, reserve_pct: float = RESERVE_PCT, scan_dps: float = 30.0,
          drone: tuple[float, float] | None = None) -> tuple[list[str], list[str]]:
    """(things that must be fixed first, things to know about).
    drone: its last known take-off point, if there is one."""
    stops, warns = _misplaced(site.pins)
    if len(site.pins) > MAX_PINS:
        stops.append(f"There are {len(site.pins)} pins; the most is {MAX_PINS}. Leave out pins on straight stretches.")
    if not stops:                       # a misplaced pin spoils every other answer
        shape = measure(site, scan_dps)
        if shape.problem:
            stops.append(shape.problem)
        elif shape.patrol_s > site.battery_min * 60 * (1 - reserve_pct / 100):
            warns.append(too_long(shape.patrol_s, site.battery_min, reserve_pct))
        warns += _lone_pin(site.pins)
        if drone and site.pins:
            away = _apart(Pin(*drone), site.pins[0])
            if away > SAME_SITE_M:
                meant = _meant(site.pins[0], Pin(*drone))
                warns.append(f"This fence is {away / 1000:,.0f} km from the drone's last known take-off point. "
                             + (f"The pins look {meant[0]}. Check them." if meant else "Check it's the right site."))
    if site.gap_m < 10:
        warns.append(f"A {site.gap_m:g} m safety gap is small: phone GPS alone can be several metres out.")
    if site.source:
        warns.append(site.source)
    warns.append(HEIGHT_WARNING)
    return stops, warns


def too_long(lap_s: float, battery_min: float, reserve_pct: float) -> str:
    usable = battery_min * (1 - reserve_pct / 100)
    sectors = math.ceil(lap_s / 60 / usable)
    return (f"One patrol takes about {lap_s / 60:.0f} min, more than one battery can do ({battery_min:g} min, keeping "
            f"{reserve_pct:g}% to get home). Split the site into about {max(2, sectors)} sectors, each its own site.")


def _apart(a: Pin, b: Pin) -> float:
    """Rough metres between two places anywhere on Earth (the Earth as a ball)."""
    la, lb = math.radians(a.lat), math.radians(b.lat)
    h = math.sin((la - lb) / 2) ** 2 + math.cos(la) * math.cos(lb) * math.sin(math.radians(a.lon - b.lon) / 2) ** 2
    return 2 * 6371000 * math.asin(min(1.0, math.sqrt(h)))


def _meant(pin: Pin, near: Pin) -> tuple[str, Pin] | None:
    """If a common slip explains why a pin is far from `near`: what the slip
    was, and where the pin should have been."""
    slips = [("like a minus sign is missing or extra", -pin.lat, pin.lon),
             ("like a minus sign is missing or extra", pin.lat, -pin.lon),
             ("like a minus sign is missing or extra", -pin.lat, -pin.lon)]
    slips += [("swapped (latitude goes first)", a * pin.lon, b * pin.lat) for a in (1, -1) for b in (1, -1)]
    for what, lat, lon in slips:
        if abs(lat) <= 90 and _apart(Pin(lat, lon), near) <= SAME_SITE_M:
            return what, Pin(lat, lon)
    return None


def _misplaced(pins: list[Pin]) -> tuple[list[str], list[str]]:
    """Pins that can't belong to the same site as the rest."""
    if len(pins) < 2:
        return [], []
    # Trust the pin that has the most others around it.
    near = [sum(_apart(p, q) <= SAME_SITE_M for q in pins) for p in pins]
    main = pins[near.index(max(near))]
    stops = []
    for i, p in enumerate(pins):
        away = _apart(p, main)
        if away <= SAME_SITE_M:
            continue
        label = f"Pin {i + 1}" + (f" ({p.name})" if p.name else "")
        meant = _meant(p, main)
        if meant:
            stops.append(f"{label} looks {meant[0]}: {p.lat:.6f}, {p.lon:.6f} is {away / 1000:,.0f} km from the others. "
                         f"Did you mean {meant[1].lat:.6f}, {meant[1].lon:.6f}?")
        else:
            stops.append(f"{label} is {away / 1000:,.0f} km from the others. Check its numbers.")
    return stops, []


def _lone_pin(pins: list[Pin]) -> list[str]:
    """A pin much further from its nearest neighbour than the others are."""
    if len(pins) < 3:
        return []
    nearest = [min(_apart(p, q) for q in pins if q is not p) for p in pins]
    found = []
    for i, d in enumerate(nearest):
        rest = sorted(nearest[:i] + nearest[i + 1:])
        if d > 1000 and d > 10 * rest[len(rest) // 2]:
            found.append(f"Pin {i + 1} is {d / 1000:.1f} km from its nearest neighbour, much further than the others. "
                         "Is it right?")
    return found


# ---------- saving: one private file per site ----------

def site_path(folder: str, name: str) -> str:
    """Only letters, digits, - and _ reach the file name, so a site's name can
    never point outside the folder."""
    safe = re.sub(r"[^\w-]+", "_", name.strip()).strip("_")
    if not safe:
        raise ValueError("Give the site a name with letters or numbers in it.")
    return os.path.join(folder, safe[:80] + ".yaml")


def saved_sites(folder: str) -> list[str]:
    """Paths of the saved sites, in name order."""
    try:
        return sorted(os.path.join(folder, f) for f in os.listdir(folder) if f.endswith(".yaml"))
    except OSError:
        return []


def save(site: GpsSite, path: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    data = {"name": site.name, "map_system": "WGS84", "confirmed": site.confirmed,
            "safety_gap_m": site.gap_m, "battery_min": site.battery_min, "source": site.source,
            "pins": [{"name": p.name, "lat": round(p.lat, 7), "lon": round(p.lon, 7)} for p in site.pins]}
    tmp = path + ".tmp"
    # 0o600: only this computer user can read it.
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write("# A site's fence, as GPS pins. PRIVATE: don't share it or put it on GitHub.\n")
        yaml.safe_dump(data, f, sort_keys=False, allow_unicode=True)
    os.replace(tmp, path)       # a crash can't leave half a file


def load(path: str) -> GpsSite:
    """Raises ValueError if the file can't be used, and never half-loads it: a
    fence with a corner missing is a different fence."""
    try:
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f)
        pins = [Pin(float(p["lat"]), float(p["lon"]), str(p.get("name") or "")) for p in data["pins"]]
        for p in pins:
            if not (math.isfinite(p.lat) and math.isfinite(p.lon)):
                raise ValueError("a pin isn't a number")
            _checked(p.lat, p.lon)
        if data.get("map_system") != "WGS84":
            raise ValueError("it isn't in WGS84, the system GPS uses")
        gap = float(data.get("safety_gap_m", GAP_M))
        if not GAP_RANGE_M[0] <= gap <= GAP_RANGE_M[1]:
            raise ValueError("its safety gap isn't a usable number")
        battery = float(data.get("battery_min", BATTERY_MIN))
        if not BATTERY_RANGE_MIN[0] <= battery <= BATTERY_RANGE_MIN[1]:
            raise ValueError("its battery time isn't a usable number")
        return GpsSite(str(data["name"]), pins, gap, data.get("confirmed") is True, battery,
                       str(data.get("source") or ""))
    except (OSError, yaml.YAMLError, KeyError, TypeError, AttributeError, ValueError) as e:
        raise ValueError(f"Could not read {os.path.basename(path)}: {e}") from None

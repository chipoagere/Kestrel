"""
Read a site's fence from a file: KML, GPX, GeoJSON or CSV.

The same numbers mean different places in different map systems. An old survey
in Arc 1950 read as if it were phone GPS lands a few hundred metres away, and
still looks sensible. So: if the file doesn't say which system it uses, we ask.
If there are several ways to convert it, we ask. Nothing is guessed, and a
person has to look at the result on the map before it can be confirmed.
"""
from __future__ import annotations

import csv
import io
import json
import math
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from . import gps_maths, gps_site

MAX_BYTES = 10_000_000
MAX_POINTS = 20_000
SIMPLIFY_M = 1.0            # leaving out points may move the line by at most this
WGS84 = "EPSG:4326"

# What to offer when the file doesn't say. None needs a second answer.
SYSTEMS = {
    "WGS84 latitude / longitude (phones, Google Maps, most GPS)": WGS84,
    "UTM on WGS84 (eastings / northings in metres)": None,
    "Arc 1950 latitude / longitude": "EPSG:4209",
    "Arc 1950 UTM (eastings / northings in metres)": None,
    "Another system, by its EPSG number": None,
}


@dataclass
class Outline:
    """One shape in the file. Points are (x, y): longitude or easting first."""
    name: str
    points: list[tuple[float, float]]
    names: list[str] = field(default_factory=list)      # a name for each point, if it had them
    note: str = ""


@dataclass
class Boundary:
    file: str
    outlines: list[Outline]
    system: str | None      # like "EPSG:4326"; None: the file doesn't say, so ask


@dataclass
class Method:
    """One way to convert from the file's system to GPS."""
    name: str
    accuracy_m: float | None    # None: not published
    area: str
    transformer: object

    def __str__(self) -> str:
        good = f"good to about {self.accuracy_m:g} m" if self.accuracy_m is not None else "accuracy unknown"
        return f"{self.name} ({good}; made for {self.area})"


# ---------- reading ----------

def read(path: str) -> Boundary:
    """Raises ValueError, in plain words, if there's no usable outline."""
    file = os.path.basename(path)
    kind = os.path.splitext(path)[1].lower()
    readers = {".kml": _kml, ".gpx": _gpx, ".geojson": _geojson, ".json": _geojson, ".csv": _csv}
    if kind == ".kmz":
        raise ValueError("A KMZ is a zipped KML. Unzip it (or save it as KML in Google Earth) and upload the .kml inside.")
    if kind not in readers:
        raise ValueError("That kind of file can't be read. Use KML, GPX, GeoJSON or CSV.")
    try:
        if os.path.getsize(path) > MAX_BYTES:
            raise ValueError(f"{file} is too big to be one fence.")
        with open(path, "rb") as f:
            raw = f.read()
        text = raw.decode("utf-8-sig")
    except OSError as e:
        raise ValueError(f"Could not open {file}: {e.strerror}") from e
    except UnicodeDecodeError as e:
        raise ValueError(f"{file} isn't plain text. Export it again as UTF-8.") from e
    try:
        outlines, system = readers[kind](text)
    except (ET.ParseError, json.JSONDecodeError, csv.Error, KeyError, TypeError, IndexError,
            AttributeError, RecursionError) as e:
        raise ValueError(f"{file} is damaged or not really a {kind[1:].upper()} file.") from e
    good = []
    for o in outlines:
        if not all(math.isfinite(v) for p in o.points for v in p):
            raise ValueError(f"{file} has a point that isn't a number.")
        if len(o.points) > MAX_POINTS:
            raise ValueError(f"{file} has {len(o.points)} points in one shape; that's too many for a fence.")
        _open_up(o)
        if len(o.points) >= 3:
            good.append(o)
    if not good:
        raise ValueError(f"{file} has no outline with at least 3 points.")
    # Numbers this big can't be degrees, whatever the file says.
    if system == WGS84 and any(abs(x) > 180 or abs(y) > 90 for o in good for x, y in o.points):
        system = None
    return Boundary(file, good, system)


def _open_up(o: Outline) -> None:
    """Drop points that repeat the one before, and a last point that repeats
    the first: our lines close themselves."""
    keep = [i for i, p in enumerate(o.points) if i == 0 or p != o.points[i - 1]]
    if len(keep) > 1 and o.points[keep[-1]] == o.points[keep[0]]:
        keep.pop()
    o.names = [o.names[i] for i in keep] if o.names else []
    o.points = [o.points[i] for i in keep]


def _xml(text: str):
    # A boundary never needs these, and they can make a small file swallow all
    # the memory or read other files on this computer.
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise ValueError("This file has parts a boundary file shouldn't have, so it wasn't read.")
    root = ET.fromstring(text)
    for el in root.iter():
        el.tag = el.tag.split("}")[-1]      # drop the long "{http://...}" in front
    return root


def _kml(text: str):
    shapes, lines, spots = [], [], Outline("points", [])
    for place in _xml(text).iter("Placemark"):
        name = (place.findtext("name") or "").strip()
        for poly in place.iter("Polygon"):
            holes = len(poly.findall("innerBoundaryIs"))
            shapes.append(Outline(name, _kml_points(poly.find("outerBoundaryIs").find(".//coordinates").text),
                                  note=_holes(holes)))
        for line in place.iter("LineString"):
            lines.append(Outline(name, _kml_points(line.find("coordinates").text)))
        for point in place.iter("Point"):
            spots.points += _kml_points(point.find("coordinates").text)[:1]
            spots.names.append(name)
    return shapes or lines or [spots], WGS84        # KML is always WGS84, by its own rules


def _kml_points(text: str) -> list[tuple[float, float]]:
    return [(float(p.split(",")[0]), float(p.split(",")[1])) for p in text.split()]


def _gpx(text: str):
    root, outlines = _xml(text), []

    def outline(points, name):
        outlines.append(Outline(name, [(float(p.get("lon")), float(p.get("lat"))) for p in points],
                                [(p.findtext("name") or "").strip() for p in points]))
    for kind, tag in (("trk", "trkpt"), ("rte", "rtept")):
        for line in root.iter(kind):
            outline(list(line.iter(tag)), (line.findtext("name") or kind).strip())
    if list(root.iter("wpt")):
        outline(list(root.iter("wpt")), "waypoints")
    return outlines, WGS84                          # so is GPX


def _geojson(text: str):
    data = json.loads(text)
    system = WGS84                                  # so is GeoJSON, unless an older file says otherwise
    if data.get("crs"):
        said = str(data["crs"]["properties"].get("name", ""))
        code = re.search(r"EPSG\D*(\d+)$", said)
        system = WGS84 if said.endswith("CRS84") else f"EPSG:{code[1]}" if code else None
    shapes, lines, spots = [], [], Outline("points", [])

    def points(coords):
        return [(float(c[0]), float(c[1])) for c in coords]

    def take(geometry, name):
        kind, coords = geometry["type"], geometry.get("coordinates")
        if kind == "GeometryCollection":
            for g in geometry["geometries"]:
                take(g, name)
        elif kind in ("Polygon", "MultiPolygon"):
            for poly in [coords] if kind == "Polygon" else coords:
                shapes.append(Outline(name, points(poly[0]), note=_holes(len(poly) - 1)))
        elif kind in ("LineString", "MultiLineString"):
            for line in [coords] if kind == "LineString" else coords:
                lines.append(Outline(name, points(line)))
        elif kind == "Point":
            spots.points += points([coords])
            spots.names.append(name)
        elif kind == "MultiPoint":
            spots.points += points(coords)
            spots.names += [name] * len(coords)

    for f in data["features"] if data["type"] == "FeatureCollection" else [data]:
        if f["type"] != "Feature":
            take(f, "")
        elif f.get("geometry"):
            take(f["geometry"], str((f.get("properties") or {}).get("name") or ""))
    return shapes or lines or [spots], system


def _holes(n: int) -> str:
    return f"The file also marks {n} area{'s' if n > 1 else ''} cut out of the middle. Those are NOT kept out of." if n else ""


X_NAMES = ("longitude", "lon", "lng", "long", "easting", "eastings", "east")
Y_NAMES = ("latitude", "lat", "northing", "northings", "north")


def _csv(text: str):
    first = text.splitlines()[0] if text.strip() else ""
    rows = csv.reader(io.StringIO(text), delimiter=max(",;\t", key=first.count))
    heads = [re.sub(r"[^a-z].*", "", h.strip().lower()) for h in next(rows, [])]
    x = next((i for i, h in enumerate(heads) if h in X_NAMES), None)
    y = next((i for i, h in enumerate(heads) if h in Y_NAMES), None)
    if x is None or y is None:
        # "x" and "y" aren't accepted: in some surveys x points north.
        raise ValueError("The first row must name the columns: latitude and longitude, or easting and northing. "
                         "(x and y aren't enough: surveys don't agree on which is which.)")
    label = next((i for i, h in enumerate(heads) if h in ("name", "pin", "point", "id", "label")), None)
    o = Outline("", [])
    for row in rows:
        if not any(c.strip() for c in row):
            continue
        try:
            try:
                point = float(row[x]), float(row[y])
            except ValueError:
                # Perhaps written in degrees, minutes and seconds.
                loc = gps_site.parse_location(f"{row[y]}, {row[x]}")
                point = loc.lon, loc.lat
        except (ValueError, IndexError) as e:
            raise ValueError(f"Row {rows.line_num} isn't a usable location: {', '.join(row)[:60]}") from e
        o.points.append(point)
        o.names.append(row[label].strip() if label is not None and label < len(row) else "")
    return [o], None                    # a CSV never says, so always ask


# ---------- map systems ----------

def utm(arc1950: bool, zone: str) -> str:
    """The EPSG number for a UTM zone written like 36S."""
    m = re.fullmatch(r"\s*(\d{1,2})\s*([NSns])\s*", zone)
    if not m or not 1 <= int(m[1]) <= 60:
        raise ValueError("Write the zone number, then N or S for the half of the world. For example: 36S")
    number, south = int(m[1]), m[2].upper() == "S"
    if arc1950:
        if not south or number not in (34, 35, 36):
            raise ValueError("Arc 1950 is only used with UTM zones 34S, 35S and 36S. Check the zone or the map system.")
        return f"EPSG:{20900 + number}"
    return f"EPSG:{(32700 if south else 32600) + number}"


def _pyproj():
    try:
        import pyproj
        import pyproj.transformer
    except ImportError as e:
        raise ValueError("Converting map systems needs one more program part. Run: "
                         "pip install -r requirements-control.txt") from e
    return pyproj


def system_name(system: str) -> str:
    return "WGS84" if system == WGS84 else _crs(system).name


def _crs(system: str):
    pyproj = _pyproj()
    try:
        crs = pyproj.CRS.from_user_input(system)
    except pyproj.exceptions.CRSError as e:
        raise ValueError(f"{system} isn't a known map system.") from e
    # Some systems count west and south. Columns called "easting" can't mean that.
    if sorted(a.direction for a in crs.axis_info[:2]) != ["east", "north"]:
        raise ValueError(f"{crs.name} doesn't use plain eastings and northings, so it can't be converted safely. "
                         "Ask for the file in WGS84.")
    return crs


def methods(system: str, outline: Outline) -> list[Method]:
    """The ways to convert this outline to GPS. More than one: ask which."""
    if system == WGS84:
        return [Method("no conversion needed", 0.0, "everywhere", None)]
    pyproj, crs = _pyproj(), _crs(system)
    group = pyproj.transformer.TransformerGroup(crs, WGS84, always_xy=True, allow_ballpark=False)
    already = crs.datum is not None and "World Geodetic System 1984" in crs.datum.name    # only the units differ
    found = []
    for t in group.transformers:
        lon, lat = t.transform(*outline.points[0])
        if not (math.isfinite(lon) and math.isfinite(lat)):
            continue
        a = t.area_of_use
        if a and not (a.south <= lat <= a.north and (a.west <= lon <= a.east if a.west <= a.east
                                                     else lon >= a.west or lon <= a.east)):
            continue                    # made for somewhere else
        name = re.sub(r"Inverse of [^+]*\+ | \(with axis order[^)]*\)", "", t.description)
        found.append(Method(name, t.accuracy if t.accuracy >= 0 else 0.0 if already else None,
                            a.name.rstrip(".") if a else "an unstated area", t))
    if not found:
        raise ValueError(f"These numbers don't fit {crs.name}: they land outside the area it's used in. "
                         "Check the map system and the zone.")
    return found


def to_site(boundary: Boundary, outline: Outline, system: str, method: Method, name: str) -> gps_site.GpsSite:
    """A new site, NOT confirmed: a person must check it on the map first."""
    spots = []
    for x, y in outline.points:
        lon, lat = method.transformer.transform(x, y) if method.transformer else (x, y)
        if not (math.isfinite(lat) and math.isfinite(lon) and abs(lat) <= 90 and abs(lon) <= 180):
            raise ValueError("Some points land nowhere on Earth in that map system. Check the system and the zone.")
        spots.append((lat, lon))
    # Points within about 10 cm of the one before are the same pin (and the
    # last one may be the first again, to close the line).
    same = [tuple(round(v, 6) for v in s) for s in spots]
    keep = [i for i in range(len(spots)) if same[i] != same[i - 1]]
    spots, names = [spots[i] for i in keep], [(outline.names or [""] * len(same))[i] for i in keep]
    notes = [f"These pins came from {boundary.file}."]
    if system == WGS84:
        notes.append("They were read as WGS84.")
    else:
        notes.append(f"They were converted from {system_name(system)}" + (
            "." if method.accuracy_m == 0 else f" using {method}."))
    if outline.note:
        notes.append(outline.note)

    if len(spots) > gps_site.MAX_PINS:
        frame = gps_maths.LocalFrame(*spots[0])
        metres = [frame.to_metres(*s) for s in spots]
        thin = gps_maths.simplify(metres, SIMPLIFY_M)
        if len(thin) > gps_site.MAX_PINS:
            raise ValueError(f"This outline needs {len(thin)} pins and the most is {gps_site.MAX_PINS}. "
                             "Simplify it first, or split the site into sectors.")
        kept = [metres.index(p) for p in thin]
        notes.append(f"{len(spots)} points were thinned to {len(kept)}; the line moved by at most {SIMPLIFY_M:g} m.")
        spots, names = [spots[i] for i in kept], [names[i] for i in kept]

    site = gps_site.GpsSite(name)
    for (lat, lon), label in zip(spots, names):
        site.add(gps_site.Location(lat, lon), label)
    # The fence can be as far out as the conversion is, so keep further back.
    error = method.accuracy_m if method.accuracy_m is not None else 50.0
    if error > 5:
        site.set_gap(min(gps_site.GAP_RANGE_M[1], math.ceil(error) + gps_site.GAP_M))
        notes.append(f"The safety gap was set to {site.gap_m:g} m because of that.")
    site.source = " ".join(notes)
    return site

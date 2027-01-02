"""Uploading a fence: every kind of file, every map system question."""
import json
import math

import pytest

from kestrel_core import boundary_files as bf
from kestrel_core import gps_maths, gps_site

pyproj = pytest.importorskip("pyproj")
CORNERS = [(-20.5, 28.5), (-20.497, 28.5), (-20.497, 28.503), (-20.5, 28.503)]      # lat, lon; made up
LONLAT = [(lon, lat) for lat, lon in CORNERS]
CLOSED = LONLAT + LONLAT[:1]


def write(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text if isinstance(text, str) else json.dumps(text))
    return str(p)


def import_(path, system=None, pick=0):
    b = bf.read(path)
    system = system or b.system
    return bf.to_site(b, b.outlines[0], system, bf.methods(system, b.outlines[0])[pick], "New")


def at(site):
    return [(round(p.lat, 6), round(p.lon, 6)) for p in site.pins]


def metres(a, b):
    return math.hypot(*gps_maths.LocalFrame(*a).to_metres(*b))


KML = ('<?xml version="1.0"?><kml xmlns="http://www.opengis.net/kml/2.2"><Placemark><name>Lease</name><Polygon>'
       "<outerBoundaryIs><LinearRing><coordinates>%s</coordinates></LinearRing></outerBoundaryIs>%s"
       "</Polygon></Placemark></kml>")
RING = " ".join(f"{x},{y},0" for x, y in CLOSED)


def test_kml_gpx_and_geojson(tmp_path):
    gpx = ('<gpx xmlns="http://www.topografix.com/GPX/1/1">'
           + "".join(f'<wpt lat="{a}" lon="{b}"><name>C{i}</name></wpt>' for i, (a, b) in enumerate(CORNERS)) + "</gpx>")
    shape = {"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [CLOSED]}}
    sites = [import_(write(tmp_path, "a.kml", KML % (RING, ""))), import_(write(tmp_path, "a.gpx", gpx)),
             import_(write(tmp_path, "a.geojson", shape))]
    for s in sites:
        assert at(s) == CORNERS and not s.confirmed and "a." in s.source
    assert [p.name for p in sites[1].pins] == ["C0", "C1", "C2", "C3"]


def test_holes_are_mentioned(tmp_path):
    hole = f"<innerBoundaryIs><LinearRing><coordinates>{RING}</coordinates></LinearRing></innerBoundaryIs>"
    assert "cut out" in import_(write(tmp_path, "a.kml", KML % (RING, hole))).source


def test_a_csv_always_has_to_be_asked_about(tmp_path):
    text = "Name;Lat;Long\n" + "".join(f"P{i};{a};{b}\n" for i, (a, b) in enumerate(CORNERS))
    path = write(tmp_path, "a.csv", text)
    assert bf.read(path).system is None
    assert at(import_(path, bf.WGS84)) == CORNERS


@pytest.mark.parametrize("name,text,says", [
    ("a.csv", "x,y\n1,2\n3,4\n5,6\n", "aren't enough"),
    ("a.csv", "lat,lon\n-20.5,28.5\n-20.4,oops\n", "Row 3"),
    ("a.kml", "<kml><Placemark>", "damaged"),
    ("a.kml", '<!DOCTYPE x [<!ENTITY a "b">]><kml/>', "shouldn't have"),
    ("a.kml", "<kml/>", "no outline"),
    ("a.geojson", "[1, 2]", "damaged"),
    ("a.geojson", '{"type": "Polygon", "coordinates": [[[1, NaN], [2, 2], [3, 1]]]}', "isn't a number"),
    ("a.kmz", "PK", "Unzip"),
    ("a.dwg", "?", "KML, GPX, GeoJSON or CSV"),
    ("a.gpx", '<gpx><wpt lat="1" lon="2"/></gpx>', "at least 3"),
])
def test_bad_files_say_why(tmp_path, name, text, says):
    with pytest.raises(ValueError, match=says):
        bf.read(write(tmp_path, name, text))


def in_system(code):
    t = pyproj.Transformer.from_crs(4326, code, always_xy=True)
    return [t.transform(*p) for p in LONLAT]


def test_utm_numbers_in_a_geojson_are_asked_about_then_converted(tmp_path):
    shape = {"type": "Polygon", "coordinates": [in_system(32735)]}
    path = write(tmp_path, "a.geojson", shape)
    assert bf.read(path).system is None                         # can't be degrees
    s = import_(path, bf.utm(False, "35S"))
    assert at(s) == CORNERS and s.gap_m == gps_site.GAP_M
    shape["crs"] = {"type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::32735"}}
    assert at(import_(write(tmp_path, "b.geojson", shape))) == CORNERS      # the file says so itself


def test_arc_1950_needs_a_choice_and_keeps_further_back(tmp_path):
    path = write(tmp_path, "a.csv", "lat,lon\n" + "".join(f"{a},{b}\n" for a, b in CORNERS))
    o = bf.read(path).outlines[0]
    ways = bf.methods("EPSG:4209", o)
    assert len(ways) > 1 and all("good to about" in str(w) for w in ways)
    for i, way in enumerate(ways):
        s = import_(path, "EPSG:4209", i)
        assert 100 < metres(CORNERS[0], (s.pins[0].lat, s.pins[0].lon)) < 500      # a real shift
        assert s.gap_m >= way.accuracy_m + gps_site.GAP_M
        assert "Arc 1950" in s.source and "safety gap was set" in s.source


def test_wrong_zone_or_system_is_refused(tmp_path):
    o = bf.Outline("", LONLAT)
    with pytest.raises(ValueError, match="36S"):
        bf.utm(False, "36K")
    with pytest.raises(ValueError, match="34S, 35S and 36S"):
        bf.utm(True, "50N")
    with pytest.raises(ValueError, match="don't fit"):
        bf.methods("EPSG:4209", bf.Outline("", [(10.0, 50.0)]))
    with pytest.raises(ValueError, match="known map system"):
        bf.methods("EPSG:99999", o)
    with pytest.raises(ValueError, match="eastings and northings"):
        bf.methods("EPSG:2053", o)                              # counts west and south


def test_a_detailed_outline_is_thinned_by_a_metre_at_most(tmp_path):
    f = gps_maths.LocalFrame(-20.5, 28.5)
    ring = [(300 * math.cos(i / 1000 * math.tau), 300 * math.sin(i / 1000 * math.tau)) for i in range(1000)]
    path = write(tmp_path, "a.geojson", {"type": "Polygon", "coordinates": [
        [(lon, lat) for lat, lon in (f.to_latlon(*p) for p in ring)]]})
    s = import_(path)
    line = [f.to_metres(p.lat, p.lon) for p in s.pins]
    assert 10 < len(line) <= 100 and "thinned" in s.source
    assert max(gps_maths.geometry.distance_to_boundary(p, line) for p in ring) <= 1.01

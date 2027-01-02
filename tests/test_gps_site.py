"""Reading typed locations, and keeping pins in a private file. The places
here are made up, not a real site."""
import os
import stat
import subprocess

import pytest

from kestrel_core import gps_maths
from kestrel_core import gps_site as g

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAT, LON = -20.1234, 30.5678


@pytest.mark.parametrize("text", [
    "-20.1234, 30.5678", "-20.1234,30.5678", "  -20.1234 30.5678 ", "-20.1234; 30.5678",
    "\u221220.1234, 30.5678",                       # a typographic minus, as some phones paste
    "-20.1234\u00b0, 30.5678\u00b0",
    "20.1234 S, 30.5678 E", "20.1234\u00b0S 30.5678\u00b0E", "S20.1234 E30.5678",
    "30.5678 E, 20.1234 S",                         # letters say which is which
    "20\u00b07'24.24\"S 30\u00b034'4.08\"E", "20\u00b0 7\u2032 24.24\u2033 S, 30\u00b0 34\u2032 4.08\u2033 E",
    "-20\u00b07'24.24\", 30\u00b034'4.08\"", "S 20 7 24.24 E 30 34 4.08",
    "20\u00b07.404'S 30\u00b034.068'E",             # degrees and decimal minutes
    "https://www.google.com/maps/place/Gate/@-21.5,31.5,17z/data=!3m1!4b1!8m2!3d-20.1234!4d30.5678",
    "https://www.google.com/maps?q=-20.1234,30.5678", "https://maps.google.com/?q=loc:-20.1234,30.5678",
    "https://www.google.co.zw/maps/search/?api=1&query=-20.1234%2C30.5678",
    "https://www.google.com/maps/search/-20.1234,+30.5678?entry=tts",
    "www.google.com/maps/place/20%C2%B007'24.24%22S+30%C2%B034'04.08%22E/@-21.5,31.5,17z",
])
def test_every_way_of_writing_one_place_gives_that_place(text):
    loc = g.parse_location(text)
    assert (loc.lat, loc.lon) == (pytest.approx(LAT, abs=1e-6), pytest.approx(LON, abs=1e-6))
    assert loc.note == ""


@pytest.mark.parametrize("text,says", [
    ("", "first"), ("gate 2", "can't read"), ("-20.1234", "can't read"), ("1, 2, 3", "can't read"),
    ("-20,1234, 30,5678", "can't read"),            # commas as decimal points: unclear
    ("20 30", "can't read"), ("20 7 24 30 34 4", "can't read"),
    ("120.5678, -20.1234", "swapped"), ("-20.1234, 190.5", "isn't a place"), ("nan, nan", "can't read"),
    ("0, 0", "GPS fix"), ("-20.1234 S, 30.5678 E", "not both"), ("20.1234 S, 30.5678", "Only one half"),
    ("20.1234 S, 30.5678 N", "one N or S"), ("20\u00b075'0\"S 30\u00b00'0\"E", "less than 60"),
    ("20.5\u00b07'S 30\u00b00'E", "can't tell"),
    ("https://maps.app.goo.gl/abc123", "short link"), ("https://goo.gl/maps/abc", "short link"),
    ("https://www.google.com/maps/place/Some+Mine", "no coordinates"),
    ("https://www.google.com/maps/dir/-20.1,30.1/-20.2,30.2/@-20.1,30.1,12z", "no coordinates"),
    ("https://www.google.com/maps/dir/x/data=!3d-20.1!4d30.1!3d-20.2!4d30.2", "more than one place"),
    ("https://google.com.evil.example/maps?q=-20.1234,30.5678", "isn't a Google Maps link"),
])
def test_unclear_locations_are_refused_and_say_why(text, says):
    with pytest.raises(ValueError, match=says):
        g.parse_location(text)


def test_rough_locations_are_accepted_with_a_note():
    assert "decimal places" in g.parse_location("-20.12, 30.57").note
    assert "decimal places" in g.parse_location("20\u00b07'S 30\u00b034'E").note
    assert "middle of the map" in g.parse_location("https://www.google.com/maps/@-20.1234,30.5678,17z").note


def site(n=3):
    s = g.GpsSite("Test Mine")
    for i in range(n):
        s.add(g.Location(LAT + i / 1000, LON), f"Corner {i + 1}")
    return s


def test_pins_keep_their_order_and_can_be_moved():
    s = site()
    assert s.move(0, 1) == 1 and [p.name for p in s.pins] == ["Corner 2", "Corner 1", "Corner 3"]
    assert s.move(2, 1) == 2 and s.move(0, -1) == 0 and s.move(-1, 1) == -1       # the ends, and nothing selected
    assert [p.name for p in s.pins] == ["Corner 2", "Corner 1", "Corner 3"]
    with pytest.raises(ValueError, match="pin 2"):
        s.add(g.Location(LAT, LON))


def test_saving_keeps_the_pins_private_and_unconfirmed(tmp_path):
    path = g.site_path(str(tmp_path / "sites"), "Test Mine")
    g.save(site(), path)
    assert g.load(path) == site() and g.saved_sites(str(tmp_path / "sites")) == [path]
    text = open(path).read()
    assert "confirmed: false" in text and "WGS84" in text
    if os.name == "posix":
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert os.listdir(tmp_path / "sites") == ["Test_Mine.yaml"]


@pytest.mark.parametrize("text", [
    "", "pins: 3", "name: x\nmap_system: WGS84\npins: [{lat: 1.5}]", "{{{",
    "name: x\nmap_system: WGS84\npins: [{lat: 95, lon: 3}]", "name: x\nmap_system: WGS84\npins: [{lat: .nan, lon: 3}]",
    "name: x\nmap_system: Arc 1950\npins: []", "name: x\npins: []"])
def test_a_damaged_site_is_refused_whole(tmp_path, text):
    (tmp_path / "x.yaml").write_text(text)
    with pytest.raises(ValueError, match="Could not read x.yaml"):
        g.load(str(tmp_path / "x.yaml"))


def test_a_site_name_cannot_leave_the_folder():
    assert g.site_path("sites", "../../etc/passwd") == os.path.join("sites", "etc_passwd.yaml")
    for name in ("", " ", "../.."):
        with pytest.raises(ValueError, match="name"):
            g.site_path("sites", name)


def test_git_ignores_site_files():
    r = subprocess.run(["git", "check-ignore", "-q", "sites/Test_Mine.yaml"], cwd=ROOT)
    assert r.returncode in (0, 128)         # 128: not a git checkout, so nothing to leak


# ---------- the finished shape ----------

def box(half_m, gap=15.0):
    """A square site, `half_m` metres from its middle to each side."""
    f = gps_maths.LocalFrame(LAT, LON)
    s = g.GpsSite("Box", gap_m=gap)
    for n, e in ((1, -1), (1, 1), (-1, 1), (-1, -1)):
        s.add(g.Location(*f.to_latlon(n * half_m, e * half_m)))
    return s


@pytest.mark.parametrize("half", [100, 5000])
def test_length_area_and_patrol_time(half):
    m = g.measure(box(half))
    assert m.problem == "" and len(m.routes) == 1 and len(m.routes[0]) == 4
    assert m.length_m == pytest.approx(8 * half, abs=0.05)
    assert m.area_m2 == pytest.approx((2 * half) ** 2, rel=1e-5)
    assert m.route_m == pytest.approx(8 * (half - 15), abs=0.05)
    assert m.patrol_s == pytest.approx(m.route_m / 5 + 4 * 14)       # 14 s to look round at each corner


def test_shapes_that_cannot_be_used_say_why():
    assert "at least 3" in g.measure(site(2)).problem
    crossed = box(100)
    crossed.move(0, 1)
    assert "cross" in g.measure(crossed).problem and g.measure(crossed).area_m2 == 0
    assert "no room" in g.measure(box(14)).problem
    with pytest.raises(ValueError, match="cross"):
        crossed.confirm()
    assert not crossed.confirmed


@pytest.mark.parametrize("change", [
    lambda s: s.add(g.Location(LAT, LON)), lambda s: s.place(0, LAT, LON), lambda s: s.move(0, 1),
    lambda s: s.remove(0), lambda s: s.set_gap(20)])
def test_changing_the_shape_cancels_confirm(tmp_path, change):
    s, path = box(100), str(tmp_path / "b.yaml")
    s.confirm()
    g.save(s, path)
    assert g.load(path).confirmed
    change(s)
    assert not s.confirmed


def test_gap_is_saved_and_kept_sensible(tmp_path):
    s, path = box(100, gap=25.0), str(tmp_path / "b.yaml")
    g.save(s, path)
    assert g.load(path).gap_m == 25
    for bad in (0, 101, float("nan")):
        with pytest.raises(ValueError, match="between"):
            s.set_gap(bad)
    text = open(path).read()
    open(path, "w").write(text.replace("safety_gap_m: 25.0", "safety_gap_m: 0"))
    with pytest.raises(ValueError, match="gap"):
        g.load(path)
    open(path, "w").write(text.replace("safety_gap_m: 25.0\n", ""))      # a file from step 1
    assert g.load(path).gap_m == 15

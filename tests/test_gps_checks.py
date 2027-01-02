"""Every check on a GPS site, each with a bad example."""
import pytest

from kestrel_core import gps_maths, gps_site
from kestrel_core.gps_site import GpsSite, Location, Pin, check

FRAME = gps_maths.LocalFrame(-20.5, 28.5)       # a made-up spot


def site(*metres, **kw):
    s = GpsSite("Test", **kw)
    for p in metres:
        s.add(Location(*FRAME.to_latlon(*p)))
    return s


def square(size=300, **kw):
    return site((0, 0), (size, 0), (size, size), (0, size), **kw)


def stops(s, **kw):
    return " ".join(check(s, **kw)[0])


def warns(s, **kw):
    return " ".join(check(s, **kw)[1])


def test_a_good_site_passes_with_only_the_height_warning():
    assert check(square()) == ([], [gps_site.HEIGHT_WARNING])
    assert "rock dump" in gps_site.HEIGHT_WARNING and "pit" in gps_site.HEIGHT_WARNING


def test_too_few_pins_and_crossing_lines():
    assert "3" in stops(site((0, 0), (100, 0)))
    assert "cross" in stops(site((0, 0), (200, 200), (200, 0), (0, 200)))


@pytest.mark.parametrize("wrong,says", [
    (lambda p: (p.lon, p.lat), "swapped"),
    (lambda p: (-p.lat, p.lon), "minus sign"),
    (lambda p: (p.lat, -p.lon), "minus sign"),
])
def test_swapped_or_missing_minus_says_what_was_meant(wrong, says):
    s = square()
    right = s.pins[2]
    s.pins[2] = Pin(*wrong(right))
    said = stops(s)
    assert said.startswith("Pin 3") and says in said
    assert f"Did you mean {right.lat:.6f}, {right.lon:.6f}?" in said
    with pytest.raises(ValueError, match="Pin 3"):
        s.confirm()


def test_every_pin_swapped_is_noticed_when_the_drone_is_known():
    s = square()
    s.pins = [Pin(p.lon, p.lat) for p in s.pins]
    assert "swapped" in warns(s, drone=(-20.5, 28.5))
    assert "swapped" not in warns(square(), drone=(-20.5, 28.5))


def test_one_pin_very_far_away():
    s = square()
    s.pins[1] = Pin(-25.0, 33.0)
    assert "Pin 2" in stops(s) and "km from the others" in stops(s)
    assert "Pin 5" in warns(site((0, 0), (300, 0), (300, 300), (0, 300), (-100, 5000)))


def test_too_long_for_one_battery_suggests_sectors():
    big = square(5000)
    assert "Split the site into about" in warns(big) and "sectors" in warns(big)
    big.confirm()                       # it can be confirmed: it's a warning here
    big.set_battery(200)
    assert "sectors" not in warns(big) and big.confirmed
    with pytest.raises(ValueError):
        big.set_battery(1)


def test_small_gap_warns_about_phone_gps():
    assert "phone GPS" in warns(square(gap_m=5))


def test_too_many_pins():
    import math
    s = site(*[(1000 * math.cos(i / 120 * 6.283185), 1000 * math.sin(i / 120 * 6.283185)) for i in range(120)])
    assert "most is 100" in stops(s)


def test_battery_and_source_are_saved(tmp_path):
    s = square(battery_min=35, source="These pins came from a.kml.")
    path = str(tmp_path / "s.yaml")
    gps_site.save(s, path)
    again = gps_site.load(path)
    assert (again.battery_min, again.source) == (35, "These pins came from a.kml.")

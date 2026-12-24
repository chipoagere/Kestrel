"""Kestrel Control map logic: site location, tiles, cache, settings, globe."""
import math

import numpy as np
import pytest

from control import globe_math as gm
from control import settings as st
from control import site, tiles
from control.alerts_log import parse_line
from kestrel_core.flight import Telemetry

HOME = (-35.363261, 149.165293)


# ---------- site location ----------

def test_offsets_round_trip():
    lat, lon = site.offset_to_latlon(HOME, 120.0, -45.0)
    n, e = site.latlon_to_offset(HOME, lat, lon)
    assert (n, e) == pytest.approx((120.0, -45.0), abs=1e-6)
    assert site.distance_m(HOME, (lat, lon)) == pytest.approx(math.hypot(120, 45), rel=1e-6)


@pytest.mark.parametrize("value,ok", [((10, 20), True), ((91, 0), False), ((0, 181), False),
                                      ((0, 0), False), (("a", 1), False), (None, False), ((1,), False)])
def test_valid_latlon(value, ok):
    assert (site.valid_latlon(value) is not None) == ok


def test_parse_latlon():
    assert site.parse_latlon(" -17.8, 31.05 ") == (-17.8, 31.05)
    with pytest.raises(ValueError):
        site.parse_latlon("somewhere")


def test_home_from_telemetry_undoes_offset():
    lat, lon = site.offset_to_latlon(HOME, 30.0, 10.0)
    tel = Telemetry(north=30.0, east=10.0, lat=lat, lon=lon, t_position=5.0)
    assert site.distance_m(site.home_from_telemetry(tel), HOME) < 0.01


def test_home_from_telemetry_needs_a_fix():
    assert site.home_from_telemetry(Telemetry()) is None
    assert site.home_from_telemetry(Telemetry(lat=0.0, lon=0.0, t_position=1.0)) is None
    assert site.home_from_telemetry(Telemetry(lat=-35.0, lon=149.0, t_position=0.0)) is None


def test_home_from_alerts_uses_newest_with_position():
    plat, plon = site.offset_to_latlon(HOME, 0.0, 5.0)
    good = parse_line(f"2026-12-15 20:19:41 | ALERT HIGH | person #1 | approx 0 m N, 5 m E of home "
                      f"(lat {plat:.6f}, lon {plon:.6f}) | +2 night | For human review")
    nopos = parse_line("2026-12-15 20:20:00 | ALERT MEDIUM | person #2 | position unknown | +2 night")
    home = site.home_from_alerts([good, nopos])
    assert site.distance_m(home, HOME) < 0.5
    assert site.home_from_alerts([nopos]) is None


# ---------- tiles ----------

def test_tile_round_trip_and_known_tile():
    x, y = tiles.latlon_to_tile(0.0, 0.0, 1)
    assert (x, y) == pytest.approx((1.0, 1.0))
    lat, lon = tiles.tile_to_latlon(*tiles.latlon_to_tile(51.5, -0.12, 15), 15)
    assert (lat, lon) == pytest.approx((51.5, -0.12), abs=1e-9)
    # Canberra at z=10 is tile (936, 619)
    x, y = tiles.latlon_to_tile(*HOME, 10)
    assert (int(x), int(y)) == (936, 619)


def test_zoom_for_matches_scale():
    z = tiles.zoom_for(1 / tiles.metres_per_pixel(HOME[0], 17), HOME[0], max_zoom=19)
    assert z == 17
    assert tiles.zoom_for(1000, HOME[0], max_zoom=19) == 19       # clamped
    assert tiles.zoom_for(0, HOME[0], max_zoom=19) == 2


def test_tiles_cover_area_and_respect_limit():
    ts = tiles.tiles_for_area(HOME, -100, 100, -100, 100, 17)
    assert ts and all(t[0] == 17 for t in ts)
    # The tile under home is first (nearest the centre)
    hx, hy = tiles.latlon_to_tile(*HOME, 17)
    assert ts[0][1:] == (int(hx), int(hy))
    # Every tile overlaps the area
    for z, x, y in ts:
        n_top, e_left, n_bot, e_right = tiles.tile_local_rect(HOME, z, x, y)
        assert n_bot <= 100 and n_top >= -100 and e_left <= 100 and e_right >= -100
    assert len(tiles.tiles_for_area(HOME, -5000, 5000, -5000, 5000, 19, limit=10)) == 10


def test_tile_local_rect_size():
    x, y = (int(v) for v in tiles.latlon_to_tile(*HOME, 17))   # the tile under home
    n_top, e_left, n_bot, e_right = tiles.tile_local_rect(HOME, 17, x, y)
    w = tiles.metres_per_pixel(HOME[0], 17) * 256
    assert e_right - e_left == pytest.approx(w, rel=0.01)
    assert n_top > n_bot


def test_source_check_and_url():
    src = tiles.TileSource()
    assert tiles.check_source(src) == []
    assert src.url_for(3, 4, 5).endswith("/tile/3/5/4")     # Esri is z/y/x
    bad = tiles.TileSource(url="ftp://x/{z}", credit=" ", max_zoom=40)
    problems = tiles.check_source(bad)
    assert len(problems) == 5


def test_cache_put_get_and_sources_kept_apart(tmp_path):
    a = tiles.TileCache(str(tmp_path), tiles.TileSource())
    b = tiles.TileCache(str(tmp_path), tiles.TileSource(url="https://other/{z}/{x}/{y}.png"))
    assert a.get(1, 2, 3) is None
    a.put(1, 2, 3, b"jpegdata")
    a.put(1, 2, 4, b"")                     # empty replies aren't cached
    assert a.get(1, 2, 3) == b"jpegdata" and a.get(1, 2, 4) is None
    assert b.get(1, 2, 3) is None
    assert not list(tmp_path.rglob("*.tmp"))


# ---------- settings ----------

def test_settings_defaults_when_missing(tmp_path):
    s = st.load(str(tmp_path / "nope.yaml"))
    assert s.home is None and s.map_style == "dark" and s.tiles == tiles.TileSource()


def test_settings_round_trip(tmp_path):
    p = str(tmp_path / "kc.yaml")
    s = st.Settings(home=(-17.8, 31.05), last_home=HOME, map_style="satellite",
                    tiles=tiles.TileSource(name="Mine", url="https://t.example/{z}/{x}/{y}.jpg",
                                           credit="Example imagery", max_zoom=18))
    st.save(s, p)
    again = st.load(p)
    assert again.home == (-17.8, 31.05) and again.last_home == pytest.approx(HOME)
    assert again.map_style == "satellite" and again.tiles == s.tiles and again.problems == []


def test_settings_bad_values_reported_not_fatal(tmp_path):
    p = tmp_path / "kc.yaml"
    p.write_text("home: [200, 5]\nmap_style: neon\ntiles: {url: 'not a url'}\n")
    s = st.load(str(p))
    assert s.home is None and s.map_style == "dark" and s.tiles == tiles.TileSource()
    assert any("home" in x for x in s.problems) and any("tile url" in x for x in s.problems)
    p.write_text("- just\n- a list\n")
    assert st.load(str(p)).problems


# ---------- globe ----------

def test_project_unproject_round_trip():
    xy = gm.project(-30.0, 150.0, -35.0, 149.0)
    assert xy is not None
    lat, lon = gm.unproject(*xy, -35.0, 149.0)
    assert (lat, lon) == pytest.approx((-30.0, 150.0), abs=1e-9)


def test_centre_projects_to_middle_and_far_side_hidden():
    assert gm.project(-35.0, 149.0, -35.0, 149.0) == pytest.approx((0.0, 0.0), abs=1e-12)
    assert gm.project(35.0, -31.0, -35.0, 149.0) is None          # the antipode
    assert gm.unproject(0.8, 0.8, 0, 0) is None
    # North is up and east is right at the centre
    x, y = gm.project(1.0, 0.0, 0.0, 0.0)
    assert x == pytest.approx(0) and y > 0
    x, y = gm.project(0.0, 1.0, 0.0, 0.0)
    assert x > 0 and y == pytest.approx(0)


def test_slerp_and_ease():
    assert gm.slerp_centre((0, 0), (0, 90), 0.5) == pytest.approx((0, 45))
    assert gm.slerp_centre((10, 20), (10, 20), 0.3) == pytest.approx((10, 20))
    assert gm.ease_in_out(0) == 0 and gm.ease_in_out(1) == 1 and gm.ease_in_out(0.5) == 0.5


def test_renderer_samples_texture_under_centre():
    tex = np.zeros((180, 360), dtype=np.uint32)
    tex[:, :180] = 0xFF0000FF          # western hemisphere blue
    tex[:, 180:] = 0xFFFF0000          # eastern hemisphere red
    r = gm.GlobeRenderer(tex, background=0xFF000000)
    img = r.render(101, 101, 40, 0.0, 90.0)       # looking at 90 E: all red
    assert img[50, 50] == 0xFFFF0000
    assert img[0, 0] == 0xFF000000                # outside the disc
    img = r.render(101, 101, 40, 0.0, -90.0)
    assert img[50, 50] == 0xFF0000FF


def test_neutralise_ocean_keeps_land():
    px = np.array([[[10, 10, 70], [120, 100, 60], [230, 235, 240]]], dtype=np.uint8)  # navy, land, ice
    out = gm.neutralise_ocean(px)
    r, g, b = out[0, 0]
    assert r == g == b and r < 30                 # navy became neutral dark
    assert (out[0, 1] == px[0, 1]).all() and (out[0, 2] == px[0, 2]).all()


# ---------- map tiles on the globe ----------

def test_globe_tile_zoom_matches_2d_map_zoom():
    radius = gm.EARTH_RADIUS_M / tiles.metres_per_pixel(HOME[0], 17) / math.cos(math.radians(HOME[0]))
    # A globe whose centre pixel matches a z17 tile pixel picks z17 like the 2D map
    assert gm.tile_zoom(radius * math.cos(math.radians(HOME[0])), HOME[0], 19) in (16, 17, 18)
    assert gm.tile_zoom(1e12, HOME[0], 19) == 19
    assert gm.tile_zoom(60, HOME[0], 19) < gm.MIN_TILE_ZOOM   # whole small globe: Blue Marble


def test_tile_texture_capacity_and_shape():
    t = gm.TileTexture(capacity=2)
    a = np.zeros((256, 256), dtype=np.uint32)
    t.add((1, 0, 0), a)
    t.add((1, 0, 1), a)
    t.get((1, 0, 0))                 # touched: kept
    t.add((1, 1, 1), a)
    assert (1, 0, 0) in t and (1, 0, 1) not in t and len(t) == 2
    with pytest.raises(ValueError):
        t.add((1, 2, 2), np.zeros((10, 10), dtype=np.uint32))


def _tile_under(lat, lon, z):
    x, y = tiles.latlon_to_tile(lat, lon, z)
    return z, int(x), int(y)


def test_globe_draws_tiles_at_street_level_and_asks_for_missing():
    tex = np.full((180, 360), 0xFF000000, dtype=np.uint32)
    r = gm.GlobeRenderer(tex, background=0xFF111111)
    radius = gm.EARTH_RADIUS_M / 0.5                 # 0.5 m per pixel
    level = gm.tile_zoom(radius, HOME[0], 19)
    store = gm.TileTexture(19)
    img = r.render(64, 64, radius, *HOME, tiles=store)
    assert r.tile_level == level and r.wanted[0] == _tile_under(*HOME, level)
    assert img[32, 32] == 0xFF000000                 # nothing loaded yet: Blue Marble
    store.add(_tile_under(*HOME, level), np.full((256, 256), 0xFF00FF00, dtype=np.uint32))
    img = r.render(64, 64, radius, *HOME, tiles=store)
    assert img[32, 32] == 0xFF00FF00                 # now the map tile


def test_globe_uses_parent_tile_while_child_loads():
    tex = np.full((180, 360), 0xFF000000, dtype=np.uint32)
    r = gm.GlobeRenderer(tex)
    radius = gm.EARTH_RADIUS_M / 2.0
    level = gm.tile_zoom(radius, HOME[0], 19)
    store = gm.TileTexture(19)
    store.add(_tile_under(*HOME, level - 2), np.full((256, 256), 0xFF0000FF, dtype=np.uint32))
    img = r.render(32, 32, radius, *HOME, tiles=store)
    assert img[16, 16] == 0xFF0000FF
    assert _tile_under(*HOME, level) in r.wanted


def test_globe_without_tiles_stays_blue_marble():
    tex = np.full((180, 360), 0xFF123456, dtype=np.uint32)
    r = gm.GlobeRenderer(tex)
    img = r.render(32, 32, gm.EARTH_RADIUS_M, *HOME)       # deep zoom, no tile store
    assert img[16, 16] == 0xFF123456 and r.wanted == [] and r.tile_level is None

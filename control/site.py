"""
Where the site is on Earth.

config.yaml only knows (north, east) metres from the take-off point, which
is all the drone needs. The globe and satellite map also need that point's
latitude and longitude ("home"). It comes from, in order:
  1. a home you set (--home, or `home:` in kestrel_control.yaml)
  2. the live drone: its GPS fix minus its offset from home
  3. the last home learned from the drone (saved in kestrel_control.yaml)
  4. past alerts: each logs the person's lat/lon and their offset from home

Flat-earth offsets, same constant as kestrel_core.mission, so both agree.
"""
from __future__ import annotations

import math

EARTH_RADIUS_M = 6378137.0
# ArduPilot SITL's default start point; used only by the labelled demo.
DEMO_HOME = (-35.363261, 149.165293)

LatLon = tuple[float, float]


def offset_to_latlon(home: LatLon, north: float, east: float) -> LatLon:
    lat0, lon0 = home
    lat = lat0 + math.degrees(north / EARTH_RADIUS_M)
    lon = lon0 + math.degrees(east / (EARTH_RADIUS_M * math.cos(math.radians(lat0))))
    return lat, lon


def latlon_to_offset(home: LatLon, lat: float, lon: float) -> tuple[float, float]:
    lat0, lon0 = home
    north = math.radians(lat - lat0) * EARTH_RADIUS_M
    east = math.radians(lon - lon0) * EARTH_RADIUS_M * math.cos(math.radians(lat0))
    return north, east


def valid_latlon(value) -> LatLon | None:
    """[lat, lon] from a settings file or command line, or None if unusable."""
    try:
        lat, lon = (float(v) for v in value)
    except (TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None  # 0,0 is what a GPS without a fix reports
    return lat, lon


def parse_latlon(text: str) -> LatLon:
    """'-17.82, 31.05' -> (-17.82, 31.05). Raises ValueError with a clear message."""
    parts = text.replace(" ", "").split(",")
    result = valid_latlon(parts) if len(parts) == 2 else None
    if result is None:
        raise ValueError(f"expected LAT,LON in degrees, got {text!r}")
    return result


def home_from_telemetry(tel) -> LatLon | None:
    if tel.lat is None or tel.lon is None or tel.t_position <= 0:
        return None
    fix = valid_latlon((tel.lat, tel.lon))
    if fix is None:
        return None
    # Undo the drone's offset: home = fix moved back by (north, east).
    return offset_to_latlon(fix, -tel.north, -tel.east)


def home_from_alerts(alerts) -> LatLon | None:
    """From the newest alert that logged both a lat/lon and an offset."""
    for a in reversed(list(alerts)):
        if a.lat_lon and a.north_east and valid_latlon(a.lat_lon):
            return offset_to_latlon(a.lat_lon, -a.north_east[0], -a.north_east[1])
    return None


def distance_m(a: LatLon, b: LatLon) -> float:
    n, e = latlon_to_offset(a, *b)
    return math.hypot(n, e)

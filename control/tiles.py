"""
Map tile maths and the on-disk tile cache (no Qt, no network).

Tiles use the standard Web Mercator {z}/{x}/{y} scheme. The 2D map is drawn
in local metres around home, so each tile is placed by converting its
corners to (north, east). Over a few hundred metres the error is far below
a pixel.
"""
from __future__ import annotations

import hashlib
import math
import os
from dataclasses import dataclass

from .site import LatLon, latlon_to_offset, offset_to_latlon

MAX_MERCATOR_LAT = 85.05112878
METRES_PER_PIXEL_Z0 = 156543.03392   # at the equator, 256-px tiles
TILE_PX = 256

ESRI_IMAGERY_URL = ("https://server.arcgisonline.com/ArcGIS/rest/services/"
                    "World_Imagery/MapServer/tile/{z}/{y}/{x}")
ESRI_CREDIT = ("Powered by Esri \u00b7 Source: Esri, Maxar, Earthstar Geographics, "
               "and the GIS User Community")


@dataclass(frozen=True)
class TileSource:
    name: str = "Esri World Imagery"
    url: str = ESRI_IMAGERY_URL
    credit: str = ESRI_CREDIT
    max_zoom: int = 19

    @property
    def key(self) -> str:
        """Cache folder name: tiles from different sources never mix."""
        return hashlib.sha1(self.url.encode()).hexdigest()[:12]

    def url_for(self, z: int, x: int, y: int) -> str:
        return self.url.format(z=z, x=x, y=y)


def check_source(src: TileSource) -> list[str]:
    problems = []
    if not src.url.startswith(("https://", "http://")):
        problems.append("tile url must start with https:// or http://")
    for part in ("{z}", "{x}", "{y}"):
        if part not in src.url:
            problems.append(f"tile url needs {part}")
    if not src.credit.strip():
        problems.append("tile credit can't be empty: imagery must be credited")
    if not (1 <= src.max_zoom <= 22):
        problems.append("tile max_zoom must be 1-22")
    return problems


def latlon_to_tile(lat: float, lon: float, z: int) -> tuple[float, float]:
    """Fractional tile coordinates."""
    lat = max(-MAX_MERCATOR_LAT, min(MAX_MERCATOR_LAT, lat))
    n = 2 ** z
    x = (lon + 180.0) / 360.0 * n
    y = (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n
    return x, y


def tile_to_latlon(x: float, y: float, z: int) -> LatLon:
    """Lat/lon of tile coordinate (x, y): integers give a tile's NW corner."""
    n = 2 ** z
    lon = x / n * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    return lat, lon


def metres_per_pixel(lat: float, z: int) -> float:
    return METRES_PER_PIXEL_Z0 * math.cos(math.radians(lat)) / 2 ** z


def zoom_for(px_per_m: float, lat: float, max_zoom: int, min_zoom: int = 2) -> int:
    """The zoom whose tile pixels are closest to screen pixels."""
    if px_per_m <= 0:
        return min_zoom
    z = math.log2(METRES_PER_PIXEL_Z0 * math.cos(math.radians(lat)) * px_per_m)
    return max(min_zoom, min(max_zoom, round(z)))


def tiles_for_area(home: LatLon, north_min: float, north_max: float, east_min: float,
                   east_max: float, z: int, limit: int = 80) -> list[tuple[int, int, int]]:
    """Tiles covering a local rectangle, nearest the centre first, at most `limit`."""
    lat_n, lon_w = offset_to_latlon(home, north_max, east_min)
    lat_s, lon_e = offset_to_latlon(home, north_min, east_max)
    x0, y0 = latlon_to_tile(lat_n, lon_w, z)
    x1, y1 = latlon_to_tile(lat_s, lon_e, z)
    n = 2 ** z
    ys = range(max(0, int(math.floor(y0))), min(n - 1, int(math.floor(y1))) + 1)
    xs = range(int(math.floor(x0)), int(math.floor(x1)) + 1)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    out = [(z, x % n, y) for y in ys for x in xs]
    out.sort(key=lambda t: (t[1] + 0.5 - cx) ** 2 + (t[2] + 0.5 - cy) ** 2)
    return out[:limit]


def tile_local_rect(home: LatLon, z: int, x: int, y: int) -> tuple[float, float, float, float]:
    """(north_top, east_left, north_bottom, east_right) of a tile, metres from home."""
    lat_n, lon_w = tile_to_latlon(x, y, z)
    lat_s, lon_e = tile_to_latlon(x + 1, y + 1, z)
    n_top, e_left = latlon_to_offset(home, lat_n, lon_w)
    n_bot, e_right = latlon_to_offset(home, lat_s, lon_e)
    return n_top, e_left, n_bot, e_right


class TileCache:
    """Tiles you've viewed, kept on disk so the map works offline later."""

    def __init__(self, root: str, source: TileSource):
        self.root = root
        self.source = source

    def path(self, z: int, x: int, y: int) -> str:
        return os.path.join(self.root, self.source.key, str(z), str(x), f"{y}.tile")

    def get(self, z: int, x: int, y: int) -> bytes | None:
        try:
            with open(self.path(z, x, y), "rb") as f:
                return f.read()
        except OSError:
            return None

    def put(self, z: int, x: int, y: int, data: bytes) -> None:
        if not data:
            return
        path = self.path(z, x, y)
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)   # never leave half a tile behind
        except OSError:
            pass  # a full disk must not break the map

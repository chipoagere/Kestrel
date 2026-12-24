"""
Orthographic globe maths and rendering with numpy (no Qt, no browser).

Frames: world X points at (0 N, 0 E), Y at (0 N, 90 E), Z at the north pole.
The view looks at a centre (lat0, lon0); on screen, x is east and y is north
at that centre, and z points at the viewer.
"""
from __future__ import annotations

import math
from collections import OrderedDict

import numpy as np

EARTH_RADIUS_M = 6378137.0
TILE_PX = 256
MIN_TILE_ZOOM = 3          # below this, the whole-Earth Blue Marble looks better
PARENT_LEVELS = 6          # while a tile loads, show a blurrier parent tile instead
MAX_MERC_LAT = 85.05112878


def unit(lat: float, lon: float) -> np.ndarray:
    la, lo = math.radians(lat), math.radians(lon)
    return np.array([math.cos(la) * math.cos(lo), math.cos(la) * math.sin(lo), math.sin(la)])


def basis(lat0: float, lon0: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(centre, east, north) unit vectors of the view."""
    la, lo = math.radians(lat0), math.radians(lon0)
    c = unit(lat0, lon0)
    e = np.array([-math.sin(lo), math.cos(lo), 0.0])
    n = np.array([-math.sin(la) * math.cos(lo), -math.sin(la) * math.sin(lo), math.cos(la)])
    return c, e, n


def project(lat: float, lon: float, lat0: float, lon0: float) -> tuple[float, float] | None:
    """(x, y) on the unit disc, or None if the point is on the far side."""
    c, e, n = basis(lat0, lon0)
    v = unit(lat, lon)
    if float(v @ c) <= 0:
        return None
    return float(v @ e), float(v @ n)


def unproject(x: float, y: float, lat0: float, lon0: float) -> tuple[float, float] | None:
    """Lat/lon under disc point (x, y), or None if it's off the globe."""
    r2 = x * x + y * y
    if r2 > 1:
        return None
    c, e, n = basis(lat0, lon0)
    v = math.sqrt(1 - r2) * c + x * e + y * n
    return math.degrees(math.asin(max(-1.0, min(1.0, v[2])))), math.degrees(math.atan2(v[1], v[0]))


def slerp_centre(a: tuple[float, float], b: tuple[float, float], t: float) -> tuple[float, float]:
    """Lat/lon a fraction t of the way along the great circle from a to b."""
    va, vb = unit(*a), unit(*b)
    dot = max(-1.0, min(1.0, float(va @ vb)))
    ang = math.acos(dot)
    if ang < 1e-9:
        v = vb
    else:
        v = (math.sin((1 - t) * ang) * va + math.sin(t * ang) * vb) / math.sin(ang)
    return math.degrees(math.asin(max(-1.0, min(1.0, v[2])))), math.degrees(math.atan2(v[1], v[0]))


def ease_in_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def neutralise_ocean(rgb: np.ndarray) -> np.ndarray:
    """Turn Blue Marble's navy deep ocean into a neutral near-black, so the
    globe matches the app's palette. Land, ice and shallow water keep their
    true colours. rgb: (h, w, 3) uint8."""
    r, g, b = (rgb[..., i].astype(np.int16) for i in range(3))
    deep = (b > r + 25) & (b > g + 15) & (r < 60) & (g < 70)
    out = rgb.copy()
    grey = ((r + g + b) // 3).clip(0, 255)
    level = (14 + grey // 6).astype(np.uint8)        # roughly #0E-#1A, keeps a hint of texture
    for i in range(3):
        out[..., i] = np.where(deep, level, out[..., i])
    return out


def metres_per_pixel(radius_px: float) -> float:
    """Ground size of one screen pixel at the centre of the globe."""
    return EARTH_RADIUS_M / radius_px


def tile_zoom(radius_px: float, lat0: float, max_zoom: int) -> int:
    """Map-tile zoom whose pixels best match the globe's centre at this size."""
    px_per_m = radius_px / EARTH_RADIUS_M
    z = math.log2(156543.03392 * max(0.05, math.cos(math.radians(lat0))) * px_per_m)
    return max(0, min(max_zoom, round(z)))


class TileTexture:
    """Decoded map tiles for the globe, newest kept, oldest dropped.
    Each tile is a (256, 256) uint32 ARGB array keyed by (z, x, y)."""

    def __init__(self, max_zoom: int = 19, capacity: int = 300):
        self.max_zoom = max_zoom
        self.capacity = capacity
        self._tiles: OrderedDict[tuple[int, int, int], np.ndarray] = OrderedDict()

    def add(self, key, tile: np.ndarray) -> None:
        if tile.shape != (TILE_PX, TILE_PX):
            raise ValueError("tiles must be 256 x 256")
        self._tiles[key] = tile
        self._tiles.move_to_end(key)
        while len(self._tiles) > self.capacity:
            self._tiles.popitem(last=False)

    def get(self, key):
        t = self._tiles.get(key)
        if t is not None:
            self._tiles.move_to_end(key)
        return t

    def __contains__(self, key):
        return key in self._tiles

    def __len__(self):
        return len(self._tiles)

    def clear(self) -> None:
        self._tiles.clear()


class GlobeRenderer:
    """Draws the textured globe into a (h, w) uint32 ARGB buffer.

    texture: (H, W) uint32 ARGB, equirectangular (lon -180..180, lat 90..-90).
    The per-pixel disc geometry is cached for each (size, radius)."""

    def __init__(self, texture: np.ndarray, background: int = 0xFF0A0A0B):
        self.tex = texture
        self.th, self.tw = texture.shape
        self.background = np.uint32(background)
        self._geom_key = None
        self._geom = None

    def _geometry(self, w: int, h: int, radius: float):
        key = (w, h, round(radius, 3))
        if key != self._geom_key:
            # float64 once zoomed in: at street level a pixel is ~1e-7 of the radius
            dtype = np.float64 if radius > 20000 else np.float32
            ys, xs = np.mgrid[0:h, 0:w].astype(dtype)
            x = (xs + 0.5 - w / 2) / radius
            y = (h / 2 - ys - 0.5) / radius
            r2 = x * x + y * y
            inside = r2 <= 1.0
            x, y = x[inside], y[inside]
            z = np.sqrt(1.0 - r2[inside])
            self._geom = (inside, x, y, z)
            self._geom_key = key
        return self._geom

    def render(self, w: int, h: int, radius: float, lat0: float, lon0: float,
               tiles: TileTexture | None = None) -> np.ndarray:
        """Blue Marble everywhere; where `tiles` has imagery for the view, map
        tiles on top. After a call, `self.wanted` lists the tiles that would
        sharpen this view (nearest the centre first) and `self.tile_level` is
        the zoom used, or None if tiles weren't used."""
        self.wanted: list[tuple[int, int, int]] = []
        self.tile_level: int | None = None
        out = np.full((h, w), self.background, dtype=np.uint32)
        inside, x, y, z = self._geometry(w, h, radius)
        if x.size == 0:
            return out
        c, e, n = (v.astype(x.dtype) for v in basis(lat0, lon0))
        vx = z * c[0] + x * e[0] + y * n[0]
        vy = z * c[1] + x * e[1] + y * n[1]
        vz = z * c[2] + x * e[2] + y * n[2]
        lat = np.arcsin(np.clip(vz, -1, 1))
        lon = np.arctan2(vy, vx)
        u = ((lon / (2 * np.pi) + 0.5) * self.tw).astype(np.int32) % self.tw
        v = ((0.5 - lat / np.pi) * self.th).astype(np.int32).clip(0, self.th - 1)
        colours = self.tex[v, u]
        if tiles is not None:
            level = tile_zoom(radius, lat0, tiles.max_zoom)
            if level >= MIN_TILE_ZOOM:
                self.tile_level = level
                self._apply_tiles(colours, lat, lon, level, tiles, x, y)
        out[inside] = colours
        return out

    def _apply_tiles(self, colours, lat, lon, level, tiles, x, y) -> None:
        lat_deg = np.degrees(lat)
        in_merc = np.abs(lat_deg) < MAX_MERC_LAT
        # Web Mercator: same maths as control.tiles, vectorised.
        merc_y = (1.0 - np.arcsinh(np.tan(np.radians(np.clip(lat_deg, -MAX_MERC_LAT, MAX_MERC_LAT))))
                  / np.pi) / 2.0
        merc_x = (np.degrees(lon) + 180.0) / 360.0
        todo = in_merc.copy()
        for lv in range(level, max(MIN_TILE_ZOOM - 1, level - PARENT_LEVELS) - 1, -1):
            if not todo.any():
                break
            nt = 2 ** lv
            fx, fy = merc_x * nt, merc_y * nt
            tx = np.floor(fx).astype(np.int64) % nt
            ty = np.clip(np.floor(fy).astype(np.int64), 0, nt - 1)
            key = tx * nt + ty
            # Which tiles does the view touch? A sparse sample finds them all:
            # tiles are far bigger than the sampling step.
            step = max(1, key.size // 40000)
            present = np.unique(key[todo][::step]) if todo.any() else []
            if lv == level:
                centre = np.argmin(x * x + y * y)
                cx, cy = fx[centre], fy[centre]
                want = [(lv, int(k // nt), int(k % nt)) for k in present]
                want.sort(key=lambda t: (t[1] + 0.5 - cx) ** 2 + (t[2] + 0.5 - cy) ** 2)
                self.wanted = [t for t in want if t not in tiles]
            px = ((fx - np.floor(fx)) * TILE_PX).astype(np.int32).clip(0, TILE_PX - 1)
            py = ((fy - np.floor(fy)) * TILE_PX).astype(np.int32).clip(0, TILE_PX - 1)
            for k in present:
                tile = tiles.get((lv, int(k // nt), int(k % nt)))
                if tile is None:
                    continue
                m = todo & (key == k)
                colours[m] = tile[py[m], px[m]]
                todo &= ~m

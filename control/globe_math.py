"""
Orthographic globe maths and rendering with numpy (no Qt, no browser).

Frames: world X points at (0 N, 0 E), Y at (0 N, 90 E), Z at the north pole.
The view looks at a centre (lat0, lon0); on screen, x is east and y is north
at that centre, and z points at the viewer.
"""
from __future__ import annotations

import math

import numpy as np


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
            ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
            x = (xs + 0.5 - w / 2) / radius
            y = (h / 2 - ys - 0.5) / radius
            r2 = x * x + y * y
            inside = r2 <= 1.0
            x, y = x[inside], y[inside]
            z = np.sqrt(1.0 - r2[inside])
            self._geom = (inside, x, y, z)
            self._geom_key = key
        return self._geom

    def render(self, w: int, h: int, radius: float, lat0: float, lon0: float) -> np.ndarray:
        out = np.full((h, w), self.background, dtype=np.uint32)
        inside, x, y, z = self._geometry(w, h, radius)
        if x.size == 0:
            return out
        c, e, n = (v.astype(np.float32) for v in basis(lat0, lon0))
        vx = z * c[0] + x * e[0] + y * n[0]
        vy = z * c[1] + x * e[1] + y * n[1]
        vz = z * c[2] + x * e[2] + y * n[2]
        lat = np.arcsin(np.clip(vz, -1, 1))
        lon = np.arctan2(vy, vx)
        u = ((lon / (2 * np.pi) + 0.5) * self.tw).astype(np.int32) % self.tw
        v = ((0.5 - lat / np.pi) * self.th).astype(np.int32).clip(0, self.th - 1)
        out[inside] = self.tex[v, u]
        return out

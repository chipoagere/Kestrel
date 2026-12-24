"""Globe view, drawn natively (no browser).

Zoomed out it shows NASA Blue Marble. With SATELLITE on, zooming in streams
the same map tiles as the 2D map onto the globe, down to street level;
tiles come from the shared disk cache first. With DARK on it sends nothing,
so it stops at the detail Blue Marble has.

Drag to rotate, scroll to zoom towards the cursor, click to fly in to the
site and hand over to the 2D map. Rendering is numpy per pixel; while
dragging or flying it renders at half resolution, then sharpens.
"""
from __future__ import annotations

import math
import os
import time

import numpy as np
from PySide6.QtCore import QElapsedTimer, QObject, QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QImage, QPainter, QPainterPath, QPen
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QWidget

from . import geo
from . import globe_math as gm
from . import tiles as tile_maths
from .qt_map import paint_card_corners
from .qt_tiles import _NETWORK_DOWN, USER_AGENT
from .theme import COLOURS, mono

TEXTURE_PATH = os.path.join(os.path.dirname(__file__), "assets", "blue_marble.jpg")
NASA_CREDIT = "NASA BLUE MARBLE \u00b7 VISIBLE EARTH"
FLY_MS = 1900
OFFLINE_MAX_RADIUS = 2000.0      # px: past this, Blue Marble pixels get bigger than screen pixels
SATELLITE_MIN_MPP = 0.25         # m per pixel: closest the satellite globe goes
MIN_ZOOM = 0.35
RETRY_OFFLINE_S = 30.0


def load_texture(path: str = TEXTURE_PATH) -> np.ndarray:
    """Blue Marble as a (h, w) uint32 ARGB array, deep ocean neutralised."""
    img = QImage(path)
    if img.isNull():
        # Missing image: plain globe so the view still works.
        tex = np.full((90, 180), 0xFF151517, dtype=np.uint32)
        tex[::15, :] = tex[:, ::15] = 0xFF34343A
        return tex
    img = img.convertToFormat(QImage.Format_RGB888)
    w, h = img.width(), img.height()
    raw = np.frombuffer(img.constBits(), dtype=np.uint8, count=img.bytesPerLine() * h)
    rgb = raw.reshape(h, img.bytesPerLine())[:, : w * 3].reshape(h, w, 3)
    rgb = gm.neutralise_ocean(rgb)
    r, g, b = (rgb[..., i].astype(np.uint32) for i in range(3))
    return (0xFF000000 | (r << 16) | (g << 8) | b).astype(np.uint32)


def decode_tile(data: bytes) -> np.ndarray | None:
    """Image bytes -> (256, 256) uint32 ARGB, or None if it isn't an image."""
    img = QImage()
    if not img.loadFromData(data) or img.isNull():
        return None
    if img.width() != gm.TILE_PX or img.height() != gm.TILE_PX:
        img = img.scaled(gm.TILE_PX, gm.TILE_PX, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    img = img.convertToFormat(QImage.Format_RGB32)
    arr = np.frombuffer(img.constBits(), dtype=np.uint32, count=gm.TILE_PX * gm.TILE_PX)
    return arr.reshape(gm.TILE_PX, gm.TILE_PX).copy()


class GlobeTiles(QObject):
    """Feeds map tiles to the globe: cache first, then the network."""
    arrived = Signal()

    def __init__(self, source: tile_maths.TileSource, cache_dir: str, parent=None):
        super().__init__(parent)
        self.source = source
        self.cache = tile_maths.TileCache(cache_dir, source)
        self.texture = gm.TileTexture(source.max_zoom)
        self.enabled = False
        self.offline_since: float | None = None
        self._net: QNetworkAccessManager | None = None
        self._pending: dict[tuple[int, int, int], QNetworkReply] = {}
        self._missing: set[tuple[int, int, int]] = set()

    def set_enabled(self, on: bool) -> None:
        self.enabled = on
        if not on:
            for r in list(self._pending.values()):
                r.abort()
            self._pending.clear()

    @property
    def offline(self) -> bool:
        return self.offline_since is not None

    def request(self, keys) -> None:
        if not self.enabled:
            return
        if self.offline and time.monotonic() - self.offline_since > RETRY_OFFLINE_S:
            self.offline_since = None          # try the network again now and then
        added = False
        for key in keys:
            if key in self.texture or key in self._pending or key in self._missing:
                continue
            data = self.cache.get(*key)
            tile = decode_tile(data) if data else None
            if tile is not None:
                self.texture.add(key, tile)
                added = True
            elif not self.offline and len(self._pending) < 24:
                self._fetch(key)
        if added:
            self.arrived.emit()

    def _fetch(self, key) -> None:
        if self._net is None:
            self._net = QNetworkAccessManager(self)
        req = QNetworkRequest(QUrl(self.source.url_for(*key)))
        req.setRawHeader(b"User-Agent", USER_AGENT)
        req.setTransferTimeout(15000)
        reply = self._net.get(req)
        self._pending[key] = reply
        reply.finished.connect(lambda key=key, reply=reply: self._done(key, reply))

    def _done(self, key, reply) -> None:
        if self._pending.get(key) is reply:
            del self._pending[key]
        err = reply.error()
        data = bytes(reply.readAll()) if err == QNetworkReply.NetworkError.NoError else b""
        reply.deleteLater()
        if err == QNetworkReply.NetworkError.OperationCanceledError or not self.enabled:
            return
        if err != QNetworkReply.NetworkError.NoError:
            if err in _NETWORK_DOWN:
                if self.offline_since is None:
                    self.offline_since = time.monotonic()
                    self.arrived.emit()          # repaint to show the offline note
            else:
                self._missing.add(key)
            return
        tile = decode_tile(data)
        if tile is None:
            self._missing.add(key)
            return
        self.offline_since = None
        self.cache.put(*key, data)
        self.texture.add(key, tile)
        self.arrived.emit()


class GlobeView(QWidget):
    fly_in_finished = Signal()

    def __init__(self, texture: np.ndarray | None = None, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setCursor(Qt.OpenHandCursor)
        self.setMinimumSize(200, 200)
        self.renderer = gm.GlobeRenderer(texture if texture is not None else load_texture(),
                                         background=int(COLOURS["panel"].replace("#", "0xFF"), 16))
        self.site: tuple[float, float] | None = None
        self.site_label = "SITE"
        self.site_span_m = 80.0
        self.outlines: list[tuple[list[tuple[float, float]], str, bool]] = []
        self.lat0, self.lon0 = 10.0, 20.0
        self.zoom = 0.85                      # globe radius as a fraction of half the short side
        self.drone: tuple[float, float, float] | None = None   # lat, lon, heading
        self.tiles: GlobeTiles | None = None
        self.credit = ""
        self._img: QImage | None = None
        self._buf = None
        self._fast = False
        self._press: QPointF | None = None
        self._dragged = False
        self._fly = None
        self._fly_clock = QElapsedTimer()
        self._fly_timer = QTimer(self, interval=16, timeout=self._fly_step)
        self._sharpen = QTimer(self, singleShot=True, interval=140, timeout=self._sharp)
        self._repaint_soon = QTimer(self, singleShot=True, interval=60,
                                    timeout=lambda: self._invalidate(self._fly is not None))

    # ---------- state ----------

    def set_imagery(self, source: tile_maths.TileSource, cache_dir: str) -> None:
        self.tiles = GlobeTiles(source, cache_dir, self)
        self.tiles.arrived.connect(self._repaint_soon.start)
        self.credit = source.credit

    def set_satellite(self, on: bool) -> None:
        if self.tiles is None:
            return
        self.tiles.set_enabled(on)
        if not on:
            self.zoom = min(self.zoom, self.max_zoom())
        self._invalidate()

    @property
    def satellite(self) -> bool:
        return self.tiles is not None and self.tiles.enabled

    def set_site(self, latlon, label: str = "SITE", perimeter=(), zones=(), span_m: float = 80.0) -> None:
        """Site location, plus its outlines as (north, east) metres from home."""
        from .site import offset_to_latlon
        from .theme import ZONE_STYLE
        self.site = latlon
        self.site_label = label
        self.site_span_m = max(20.0, span_m)
        self.outlines = []
        if latlon:
            for z in zones:
                colour = ZONE_STYLE.get(z.kind, (COLOURS["muted"],))[0]
                self.outlines.append(([offset_to_latlon(latlon, n, e) for n, e in z.points],
                                      colour, z.kind == "fence_buffer"))
            if len(perimeter) >= 3:
                self.outlines.append(([offset_to_latlon(latlon, n, e) for n, e in perimeter],
                                      COLOURS["text"], True))
            if self._fly is None:
                self.lat0, self.lon0 = latlon[0] * 0.6, latlon[1]   # site in view, a little off centre
        self._invalidate()

    def set_drone(self, latlon, heading_deg: float = 0.0) -> None:
        new = (latlon[0], latlon[1], heading_deg) if latlon else None
        if new != self.drone:
            self.drone = new
            if self.isVisible():
                self.update()           # marker only: no need to re-render the globe

    def half_side(self) -> float:
        return max(1.0, min(self.width(), self.height()) / 2)

    def radius(self) -> float:
        return self.zoom * self.half_side()

    def max_zoom(self) -> float:
        r = gm.EARTH_RADIUS_M / SATELLITE_MIN_MPP if self.satellite else OFFLINE_MAX_RADIUS
        return max(MIN_ZOOM, r / self.half_side())

    def site_zoom(self) -> float:
        """Zoom at which the whole site fills the view, like the 2D map's fit."""
        mpp = self.site_span_m * 1.4 / max(1, min(self.width(), self.height()))
        return gm.EARTH_RADIUS_M / mpp / self.half_side()

    def _invalidate(self, fast: bool = False) -> None:
        self._img = None
        self._fast = fast
        if fast:
            self._sharpen.start()
        self.update()

    def _sharp(self) -> None:
        if self._fly is None and self._press is None:
            self._invalidate(False)

    # ---------- painting ----------

    def _render(self) -> QImage:
        scale = 0.5 if self._fast else 1.0
        w, h = max(1, int(self.width() * scale)), max(1, int(self.height() * scale))
        tex = self.tiles.texture if self.satellite else None
        buf = self.renderer.render(w, h, self.radius() * scale, self.lat0, self.lon0, tiles=tex)
        if self.satellite and not self._fast and self.renderer.wanted:
            self.tiles.request(self.renderer.wanted[:40])
        self._buf = np.ascontiguousarray(buf)          # QImage borrows this memory
        return QImage(self._buf.data, w, h, w * 4, QImage.Format_RGB32)

    def paintEvent(self, _event):
        if self._img is None:
            self._img = self._render()
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform, self._fast)
        p.drawImage(QRectF(0, 0, self.width(), self.height()), self._img)
        p.setRenderHint(QPainter.Antialiasing)
        self._draw_graticule(p)
        self._draw_outlines(p)
        self._draw_site(p)
        self._draw_drone(p)
        self._draw_scale(p)
        self._draw_text(p)
        paint_card_corners(p, self.width(), self.height(), QColor(COLOURS["bg"]))
        p.end()

    def _to_screen(self, lat, lon):
        xy = gm.project(lat, lon, self.lat0, self.lon0)
        if xy is None:
            return None
        r = self.radius()
        return QPointF(self.width() / 2 + xy[0] * r, self.height() / 2 - xy[1] * r)

    def _draw_graticule(self, p: QPainter) -> None:
        if self.zoom > 6:
            return
        p.setPen(QPen(QColor(244, 244, 246, 28), 1))
        p.setBrush(Qt.NoBrush)
        lines = [[(lat, lon) for lon in range(-180, 181, 4)] for lat in range(-60, 61, 30)]
        lines += [[(lat, lon) for lat in range(-88, 89, 4)] for lon in range(-180, 180, 30)]
        for line in lines:
            path, drawing = QPainterPath(), False
            for lat, lon in line:
                pt = self._to_screen(lat, lon)
                if pt is None:
                    drawing = False
                    continue
                if drawing:
                    path.lineTo(pt)
                else:
                    path.moveTo(pt)
                    drawing = True
            p.drawPath(path)
        r = self.radius()
        p.setPen(QPen(QColor(COLOURS["border"]), 1))
        p.drawEllipse(QPointF(self.width() / 2, self.height() / 2), r, r)

    def _draw_outlines(self, p: QPainter) -> None:
        if not self.outlines:
            return
        # Only once the site is big enough on screen to read as a shape.
        if self.site_span_m / gm.metres_per_pixel(self.radius()) < 30:
            return
        casing = QPen(QColor(10, 10, 11, 190), 4)
        for pts, colour, dashed in self.outlines:
            screen = [self._to_screen(*ll) for ll in pts]
            if any(s is None for s in screen):
                continue
            path = QPainterPath()
            path.moveTo(screen[0])
            for s in screen[1:]:
                path.lineTo(s)
            path.closeSubpath()
            p.setBrush(Qt.NoBrush)
            p.setPen(casing)
            p.drawPath(path)
            pen = QPen(QColor(colour), 1.6)
            if dashed:
                pen.setDashPattern([4, 3])
            p.setPen(pen)
            p.drawPath(path)

    def _draw_site(self, p: QPainter) -> None:
        if not self.site:
            return
        pt = self._to_screen(*self.site)
        if pt is None:
            return
        red = QColor(COLOURS["alert"])
        p.setPen(QPen(QColor(10, 10, 11, 200), 4))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(pt, 11, 11)
        p.setPen(QPen(red, 1.8))
        p.drawEllipse(pt, 11, 11)
        p.setPen(QPen(QColor(10, 10, 11, 200), 1.5))
        p.setBrush(red)
        p.drawEllipse(pt, 4.5, 4.5)
        f = mono(7.5, 500, 118)
        p.setFont(f)
        fm = QFontMetricsF(f)
        text = self.site_label.upper()
        box = QRectF(pt.x() + 17, pt.y() - fm.height() / 2 - 4, fm.horizontalAdvance(text) + 12, fm.height() + 8)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(10, 10, 11, 210))
        p.drawRoundedRect(box, 4, 4)
        p.setPen(QColor(COLOURS["text"]))
        p.drawText(box, Qt.AlignCenter, text)

    def _draw_drone(self, p: QPainter) -> None:
        if not self.drone:
            return
        pt = self._to_screen(self.drone[0], self.drone[1])
        if pt is None:
            return
        from PySide6.QtGui import QPolygonF
        p.save()
        p.translate(pt)
        p.rotate(self.drone[2])
        p.setPen(QPen(QColor(10, 10, 11, 190), 3.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(QColor(COLOURS["text"]))
        p.drawPolygon(QPolygonF([QPointF(0, -11), QPointF(9, 7), QPointF(0, 2), QPointF(-9, 7)]))
        p.restore()

    def _draw_scale(self, p: QPainter) -> None:
        mpp = gm.metres_per_pixel(self.radius())
        if mpp > 2000:          # zoomed out: a scale bar would lie across the curve
            return
        metres = geo.grid_step(800 * mpp)
        length = metres / mpp
        x0, y0 = 20, self.height() - 54
        for pen in (QPen(QColor(10, 10, 11, 190), 4), QPen(QColor(COLOURS["text"]), 1.5)):
            p.setPen(pen)
            p.drawLine(QPointF(x0, y0), QPointF(x0 + length, y0))
            p.drawLine(QPointF(x0, y0 - 4), QPointF(x0, y0))
            p.drawLine(QPointF(x0 + length, y0 - 4), QPointF(x0 + length, y0))
        p.setFont(mono(7, 500, 115))
        p.drawText(QPointF(x0, y0 - 8), f"{metres:g} M" if metres < 1000 else f"{metres / 1000:g} KM")

    def _hint(self) -> str:
        if not self.site:
            return "SITE LOCATION UNKNOWN \u00b7 CONNECT THE DRONE OR SET HOME"
        if self.satellite and self.tiles.offline:
            return "OFFLINE \u00b7 SHOWING CACHED IMAGERY \u00b7 CLICK TO FLY IN"
        if not self.satellite and self.zoom >= self.max_zoom() * 0.999:
            return "MOST DETAIL WITHOUT INTERNET \u00b7 SWITCH TO SATELLITE TO ZOOM CLOSER"
        return "DRAG TO ROTATE \u00b7 SCROLL TO ZOOM \u00b7 CLICK TO FLY IN"

    def _draw_text(self, p: QPainter) -> None:
        h, w = self.height(), self.width()
        f = mono(7, 400, 112)
        p.setFont(f)
        fm = QFontMetricsF(f)
        hint = self._hint()
        box = QRectF(14, h - fm.height() - 18, fm.horizontalAdvance(hint) + 14, fm.height() + 8)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(10, 10, 11, 200))
        p.drawRoundedRect(box, 4, 4)
        p.setPen(QColor(COLOURS["muted"]))
        p.drawText(box, Qt.AlignCenter, hint)
        using_tiles = self.satellite and self.renderer.tile_level is not None and len(self.tiles.texture)
        if using_tiles:
            credit = self.credit
            cf = mono(7, 400, 104)
            p.setFont(cf)
            cfm = QFontMetricsF(cf)
            tw = cfm.horizontalAdvance(credit)
            box = QRectF(w - tw - 26, h - cfm.height() - 18, tw + 14, cfm.height() + 8)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(10, 10, 11, 200))
            p.drawRoundedRect(box, 4, 4)
            p.setPen(QColor(COLOURS["text"]))
            p.drawText(box, Qt.AlignCenter, credit)
        else:
            p.drawText(QPointF(w - fm.horizontalAdvance(NASA_CREDIT) - 20, h - 20), NASA_CREDIT)

    # ---------- interaction ----------

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self._fly is None:
            self._press = e.position()
            self._dragged = False
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if self._press is None:
            return
        d = e.position() - self._press
        if abs(d.x()) + abs(d.y()) > 3:
            self._dragged = True
        if self._dragged:
            deg_per_px = math.degrees(1.0 / self.radius())
            stretch = 1 / max(0.1, math.cos(math.radians(self.lat0)))
            self.lon0 = (self.lon0 - d.x() * deg_per_px * stretch + 180) % 360 - 180
            self.lat0 = max(-85.0, min(85.0, self.lat0 + d.y() * deg_per_px))
            self._press = e.position()
            self._invalidate(fast=True)

    def mouseReleaseEvent(self, e):
        if self._press is None:
            return
        clicked = not self._dragged
        self._press = None
        self.setCursor(Qt.OpenHandCursor)
        if clicked:
            self.fly_in()
        else:
            self._sharpen.start()

    def _under(self, pos: QPointF):
        r = self.radius()
        return gm.unproject((pos.x() - self.width() / 2) / r, (self.height() / 2 - pos.y()) / r,
                            self.lat0, self.lon0)

    def zoom_by(self, factor: float, at: QPointF | None = None) -> None:
        """Zoom, keeping the ground under `at` (the cursor) where it is."""
        before = self._under(at) if at is not None else None
        self.zoom = max(MIN_ZOOM, min(self.max_zoom(), self.zoom * factor))
        for _ in range(3):      # a few small corrections converge on the cursor point
            after = self._under(at) if before else None
            if not after:
                break
            self.lat0 = max(-85.0, min(85.0, self.lat0 + before[0] - after[0]))
            self.lon0 = (self.lon0 + before[1] - after[1] + 180) % 360 - 180
        self._invalidate(fast=True)

    def wheelEvent(self, e):
        if self._fly is not None:
            return
        steps = e.angleDelta().y() / 120.0
        if steps:
            self.zoom_by(1.3 ** steps, e.position())

    # ---------- fly-in ----------

    def fly_in(self) -> None:
        """Turn to the site and dive towards it, then hand over to the 2D map."""
        if not self.site:
            self.fly_in_finished.emit()
            return
        target = min(self.site_zoom(), self.max_zoom())
        self._fly = ((self.lat0, self.lon0), self.site, self.zoom, max(target, self.zoom))
        self._fly_clock.start()
        self._fly_timer.start()

    @property
    def flying(self) -> bool:
        return self._fly is not None

    def _fly_step(self) -> None:
        start, end, zoom0, zoom1 = self._fly
        t = min(1.0, self._fly_clock.elapsed() / FLY_MS)
        turn = gm.ease_in_out(min(1.0, t / 0.5))            # turn first...
        dive = gm.ease_in_out(max(0.0, (t - 0.2) / 0.8))     # ...then dive
        self.lat0, self.lon0 = gm.slerp_centre(start, end, turn)
        self.zoom = zoom0 * (zoom1 / zoom0) ** dive
        self._invalidate(fast=True)
        if t >= 1.0:
            self.finish_fly()

    def finish_fly(self) -> None:
        self._fly_timer.stop()
        if self._fly is None:
            return
        self.lat0, self.lon0 = self._fly[1]
        self._fly = None
        self._img = None
        self.fly_in_finished.emit()

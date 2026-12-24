"""Globe view: NASA Blue Marble on an orthographic globe, drawn natively.

Drag to rotate, scroll to zoom. A click flies in to the site and hands over
to the 2D map. Rendering is numpy per pixel; while dragging or flying it
renders at half resolution, then sharpens once the globe is still.
"""
from __future__ import annotations

import os

import numpy as np
from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from . import globe_math as gm
from .qt_map import paint_card_corners
from .theme import COLOURS, mono

TEXTURE_PATH = os.path.join(os.path.dirname(__file__), "assets", "blue_marble.jpg")
CREDIT = "NASA BLUE MARBLE \u00b7 VISIBLE EARTH"
FLY_MS = 1300
FLY_ZOOM = 60.0         # how far the fly-in zooms before switching to the map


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
        self.lat0, self.lon0 = 10.0, 20.0
        self.zoom = 0.85                      # globe radius as a fraction of half the short side
        self._img: QImage | None = None
        self._buf = None
        self._fast = False
        self._press: QPointF | None = None
        self._dragged = False
        self._fly = None
        self._fly_clock = QElapsedTimer()
        self._fly_timer = QTimer(self, interval=16, timeout=self._fly_step)
        self._sharpen = QTimer(self, singleShot=True, interval=140, timeout=self._sharp)

    # ---------- state ----------

    def set_site(self, latlon, label: str = "SITE") -> None:
        self.site = latlon
        self.site_label = label
        if latlon and self._fly is None:
            self.lat0, self.lon0 = latlon[0] * 0.6, latlon[1]   # site in view, a little off centre
        self._invalidate()

    def radius(self) -> float:
        return self.zoom * min(self.width(), self.height()) / 2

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
        buf = self.renderer.render(w, h, self.radius() * scale, self.lat0, self.lon0)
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
        self._draw_site(p)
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
        pen = QPen(QColor(244, 244, 246, 28), 1)
        p.setPen(pen)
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
        # Thin outline of the disc, no glow.
        r = self.radius()
        p.setPen(QPen(QColor(COLOURS["border"]), 1))
        p.drawEllipse(QPointF(self.width() / 2, self.height() / 2), r, r)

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

    def _draw_text(self, p: QPainter) -> None:
        f = mono(7, 400, 112)
        p.setFont(f)
        fm = QFontMetricsF(f)
        h = self.height()
        hint = ("DRAG TO ROTATE \u00b7 SCROLL TO ZOOM \u00b7 CLICK TO FLY IN" if self.site
                else "SITE LOCATION UNKNOWN \u00b7 CONNECT THE DRONE OR SET HOME")
        p.setPen(QColor(COLOURS["muted"]))
        p.drawText(QPointF(20, h - 20), hint)
        p.drawText(QPointF(self.width() - fm.horizontalAdvance(CREDIT) - 20, h - 20), CREDIT)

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
            deg_per_px = 57.3 / self.radius()
            self.lon0 = (self.lon0 - d.x() * deg_per_px + 180) % 360 - 180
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

    def wheelEvent(self, e):
        if self._fly is not None:
            return
        factor = 1.15 if e.angleDelta().y() > 0 else 1 / 1.15
        self.zoom = max(0.35, min(8.0, self.zoom * factor))
        self._invalidate(fast=True)

    # ---------- fly-in ----------

    def fly_in(self) -> None:
        """Turn to the site and dive towards it, then hand over to the 2D map."""
        if not self.site:
            self.fly_in_finished.emit()
            return
        self._fly = ((self.lat0, self.lon0), self.site, self.zoom)
        self._fly_clock.start()
        self._fly_timer.start()

    @property
    def flying(self) -> bool:
        return self._fly is not None

    def _fly_step(self) -> None:
        start, end, zoom0 = self._fly
        t = min(1.0, self._fly_clock.elapsed() / FLY_MS)
        turn = gm.ease_in_out(min(1.0, t / 0.6))            # turn first...
        dive = gm.ease_in_out(max(0.0, (t - 0.25) / 0.75))   # ...then dive
        self.lat0, self.lon0 = gm.slerp_centre(start, end, turn)
        self.zoom = zoom0 * (FLY_ZOOM / zoom0) ** dive
        self._invalidate(fast=True)
        if t >= 1.0:
            self.finish_fly()

    def finish_fly(self) -> None:
        self._fly_timer.stop()
        if self._fly is None:
            return
        self.lat0, self.lon0 = self._fly[1]
        self._fly = None
        self.zoom = 0.85             # ready for the next visit to the globe
        self._img = None
        self.fly_in_finished.emit()

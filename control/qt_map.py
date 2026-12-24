"""Offline site map: perimeter, zones, home, drone, trail and alert pins.

Scene units are metres (x = east, y = -north). Pens are cosmetic and labels
ignore the view transform, so lines and text stay crisp at any zoom.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (QGraphicsEllipseItem, QGraphicsItem, QGraphicsPathItem,
                               QGraphicsPolygonItem, QGraphicsScene, QGraphicsSimpleTextItem,
                               QGraphicsView)

from . import geo
from .theme import COLOURS, LEVEL_COLOURS, ZONE_COLOURS


def _pen(colour: str, width: float = 1.5, style=Qt.SolidLine) -> QPen:
    p = QPen(QColor(colour), width, style)
    p.setCosmetic(True)
    return p


def _poly(points) -> QPolygonF:
    return QPolygonF([QPointF(*geo.to_scene(n, e)) for n, e in points])


def _label(scene, text, n, e, colour, size=9, bold=False) -> QGraphicsSimpleTextItem:
    item = scene.addSimpleText(text)
    f = QFont("DejaVu Sans Mono", size)
    f.setBold(bold)
    item.setFont(f)
    item.setBrush(QColor(colour))
    item.setPos(*geo.to_scene(n, e))
    item.setFlag(QGraphicsItem.ItemIgnoresTransformations)
    item.setZValue(5)
    return item


class _Pin(QGraphicsEllipseItem):
    """Alert marker: fixed pixel size, clickable."""

    def __init__(self, key, level, n, e, on_click):
        super().__init__(-6, -6, 12, 12)
        self.key = key
        self._on_click = on_click
        colour = QColor(LEVEL_COLOURS.get(level, "#ffffff"))
        self.setBrush(QBrush(colour))
        self.setPen(_pen(COLOURS["bg"], 2))
        self.setPos(*geo.to_scene(n, e))
        self.setFlag(QGraphicsItem.ItemIgnoresTransformations)
        self.setZValue(8)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(f"{level} alert")

    def mousePressEvent(self, event):
        self._on_click(self.key)
        event.accept()

    def set_selected(self, on: bool) -> None:
        self.setPen(_pen(COLOURS["text"] if on else COLOURS["bg"], 3 if on else 2))
        self.setScale(1.5 if on else 1.0)


class SiteMap(QGraphicsView):
    alert_clicked = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setRenderHint(QPainter.Antialiasing)
        self.setBackgroundBrush(QColor(COLOURS["map_bg"]))
        self.setFrameShape(QGraphicsView.NoFrame)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._site_rect = QRectF(-20, -20, 40, 40)
        self._user_zoomed = False
        self._pins: dict[str, _Pin] = {}
        self._selected: str | None = None
        self.trail = geo.Trail()
        self._trail_item: QGraphicsPathItem | None = None
        self._drone: QGraphicsPolygonItem | None = None

    # ---------- site ----------

    def set_site(self, perimeter, zones) -> None:
        sc = self.scene()
        sc.clear()
        self._pins.clear()
        self._trail_item = self._drone = None
        all_pts = list(perimeter) + [p for z in zones for p in z.points]
        x, y, w, h = geo.bounds(all_pts, margin=15)
        self._site_rect = QRectF(x, y, w, h)
        self._draw_grid(x, y, w, h)

        for z in zones:
            colour = QColor(ZONE_COLOURS.get(z.kind, "#888888"))
            fill = QColor(colour)
            fill.setAlpha(45)
            item = sc.addPolygon(_poly(z.points), _pen(colour.name(), 1.2, Qt.DashLine), QBrush(fill))
            item.setZValue(1)
            cn = sum(p[0] for p in z.points) / len(z.points)
            ce = sum(p[1] for p in z.points) / len(z.points)
            _label(sc, z.name.upper(), cn, ce, colour.name(), 8)

        if len(perimeter) >= 3:
            item = sc.addPolygon(_poly(perimeter), _pen(COLOURS["perimeter"], 2.2), QBrush(Qt.NoBrush))
            item.setZValue(2)
            for n, e in perimeter:
                dot = sc.addEllipse(-3, -3, 6, 6, _pen(COLOURS["perimeter"], 1), QBrush(QColor(COLOURS["perimeter"])))
                dot.setPos(*geo.to_scene(n, e))
                dot.setFlag(QGraphicsItem.ItemIgnoresTransformations)
                dot.setZValue(3)

        home = sc.addRect(-5, -5, 10, 10, _pen(COLOURS["text"], 1.5), QBrush(Qt.NoBrush))
        home.setFlag(QGraphicsItem.ItemIgnoresTransformations)
        home.setZValue(4)
        _label(sc, " HOME", 0, 0, COLOURS["muted"], 8)

        self._trail_item = sc.addPath(QPainterPath(), _pen(COLOURS["trail"], 1.6))
        self._trail_item.setZValue(6)
        self._drone = QGraphicsPolygonItem(QPolygonF([QPointF(0, -11), QPointF(7, 8),
                                                       QPointF(0, 4), QPointF(-7, 8)]))
        self._drone.setBrush(QBrush(QColor(COLOURS["drone"])))
        self._drone.setPen(_pen(COLOURS["bg"], 1.5))
        self._drone.setFlag(QGraphicsItem.ItemIgnoresTransformations)
        self._drone.setZValue(10)
        self._drone.setVisible(False)
        sc.addItem(self._drone)
        self.trail.clear()
        sc.setSceneRect(self._site_rect.adjusted(-w, -h, w, h))
        self.fit()

    def _draw_grid(self, x, y, w, h) -> None:
        sc = self.scene()
        step = geo.grid_step(max(w, h))
        pen = _pen(COLOURS["grid"], 1)
        gx0, gx1 = math.floor((x - w) / step) * step, math.ceil((x + 2 * w) / step) * step
        gy0, gy1 = math.floor((y - h) / step) * step, math.ceil((y + 2 * h) / step) * step
        v = gx0
        while v <= gx1:
            sc.addLine(v, gy0, v, gy1, pen).setZValue(0)
            v += step
        v = gy0
        while v <= gy1:
            sc.addLine(gx0, v, gx1, v, pen).setZValue(0)
            v += step
        _label(sc, f"grid {step:g} m   N\u2191", -y, x, COLOURS["muted"], 8)

    # ---------- live items ----------

    def update_drone(self, north: float, east: float, heading_deg: float, visible: bool = True) -> None:
        if self._drone is None:
            return
        self._drone.setVisible(visible)
        if not visible:
            return
        self._drone.setPos(*geo.to_scene(north, east))
        self._drone.setRotation(heading_deg)  # Qt rotates clockwise, like compass headings
        if self.trail.add(north, east) and self._trail_item is not None:
            path = QPainterPath()
            pts = list(self.trail.points)
            path.moveTo(*geo.to_scene(*pts[0]))
            for p in pts[1:]:
                path.lineTo(*geo.to_scene(*p))
            self._trail_item.setPath(path)

    def add_alert(self, key: str, level: str, north_east) -> None:
        if north_east is None or key in self._pins:
            return
        pin = _Pin(key, level, *north_east, self.alert_clicked.emit)
        self.scene().addItem(pin)
        self._pins[key] = pin

    def select_alert(self, key: str | None) -> None:
        if self._selected in self._pins:
            self._pins[self._selected].set_selected(False)
        self._selected = key
        if key in self._pins:
            self._pins[key].set_selected(True)

    # ---------- view ----------

    def fit(self) -> None:
        self._user_zoomed = False
        self.resetTransform()
        self.fitInView(self._site_rect, Qt.KeepAspectRatio)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._user_zoomed:
            self.fitInView(self._site_rect, Qt.KeepAspectRatio)

    def wheelEvent(self, event):
        factor = 1.2 if event.angleDelta().y() > 0 else 1 / 1.2
        self.scale(factor, factor)
        self._user_zoomed = True

    def mouseDoubleClickEvent(self, event):
        self.fit()

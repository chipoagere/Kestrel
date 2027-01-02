"""2D site map: perimeter, zones, home, drone, trail and alert pins, over a
dark background or satellite imagery.

Scene units are metres (x = east, y = -north). Pens are cosmetic and marks
ignore the view transform, so they stay crisp at any zoom. Every line gets a
dark casing underneath so it reads on bright imagery as well as on dark.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QBrush, QColor, QFontMetricsF, QPainter, QPainterPath, QPen,
                           QPolygonF, QTransform)
from PySide6.QtWidgets import QGraphicsItem, QGraphicsScene, QGraphicsView

from . import geo
from .theme import COLOURS, LEVEL_COLOURS, ZONE_STYLE, mono

CASING = QColor(10, 10, 11, 190)


def _pen(colour, width: float = 1.5, style=Qt.SolidLine) -> QPen:
    p = QPen(QColor(colour), width, style)
    p.setCosmetic(True)
    p.setCapStyle(Qt.RoundCap)
    p.setJoinStyle(Qt.RoundJoin)
    if style == Qt.DashLine:
        p.setDashPattern([4, 3])
    return p


def _poly(points) -> QPolygonF:
    return QPolygonF([QPointF(*geo.to_scene(n, e)) for n, e in points])


class _Label(QGraphicsItem):
    """Small uppercase mono label on a dark chip, readable on any background."""

    def __init__(self, text: str, colour: str, size: float = 7.5):
        super().__init__()
        self.text = text.upper()
        self.colour = QColor(colour)
        self.font = mono(size, 500, 115)
        fm = QFontMetricsF(self.font)
        w, h = fm.horizontalAdvance(self.text) + 12, fm.height() + 6
        self._rect = QRectF(-w / 2, -h / 2, w, h)
        self.setFlag(QGraphicsItem.ItemIgnoresTransformations)
        self.setZValue(20)

    def boundingRect(self):
        return self._rect

    def paint(self, p, *_):
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(10, 10, 11, 200))
        p.drawRoundedRect(self._rect, 4, 4)
        p.setFont(self.font)
        p.setPen(self.colour)
        p.drawText(self._rect, Qt.AlignCenter, self.text)


class _Mark(QGraphicsItem):
    """Fixed-pixel-size marker: home square, drone chevron (outlined for a
    past position) or alert pin."""

    def __init__(self, kind: str, level: str = ""):
        super().__init__()
        self.kind, self.level = kind, level
        self.selected = False
        self.setFlag(QGraphicsItem.ItemIgnoresTransformations)
        self.setZValue({"home": 15, "pin": 25, "past": 29, "drone": 30}[kind])

    def boundingRect(self):
        return QRectF(-16, -16, 32, 32)

    def paint(self, p, *_):
        p.setRenderHint(QPainter.Antialiasing)
        if self.kind == "home":
            p.setPen(QPen(CASING, 4))
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(-5, -5, 10, 10))
            p.setPen(QPen(QColor(COLOURS["text"]), 1.5))
            p.drawRect(QRectF(-5, -5, 10, 10))
        elif self.kind in ("drone", "past"):
            chevron = QPolygonF([QPointF(0, -11), QPointF(9, 7), QPointF(0, 2), QPointF(-9, 7)])
            p.setPen(QPen(CASING, 3.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(QColor(COLOURS["text"] if self.kind == "drone" else COLOURS["bg"]))
            p.drawPolygon(chevron)
            if self.kind == "past":
                p.setPen(QPen(QColor(COLOURS["text"]), 1.6))
                p.drawPolygon(chevron)
        else:
            ring = QColor(COLOURS["alert"]) if self.level in ("HIGH", "MEDIUM", "CHECK", "ALERT") else QColor(COLOURS["muted"])
            r = 13 if self.selected else 10
            p.setPen(QPen(CASING, 4))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(0, 0), r, r)
            p.setPen(QPen(ring, 1.6 if not self.selected else 2.4))
            p.drawEllipse(QPointF(0, 0), r, r)
            p.setPen(QPen(CASING, 1.5))
            p.setBrush(QColor(LEVEL_COLOURS.get(self.level, COLOURS["text"])))
            p.drawEllipse(QPointF(0, 0), 5, 5)


class _Pin(_Mark):
    def __init__(self, key, level, n, e, on_click):
        super().__init__("pin", level)
        self.key = key
        self._on_click = on_click
        self.setPos(*geo.to_scene(n, e))
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(f"{level} alert")

    def mousePressEvent(self, event):
        self._on_click(self.key)
        event.accept()

    def set_selected(self, on: bool) -> None:
        self.selected = on
        self.update()


class SiteMap(QGraphicsView):
    alert_clicked = Signal(str)
    view_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setBackgroundBrush(QColor(COLOURS["panel"]))
        self.setFrameShape(QGraphicsView.NoFrame)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)  # overlays are in view coords
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.style_name = "dark"
        self.credit = ""
        self.corner_colour = QColor(COLOURS["bg"])
        self._site_rect = QRectF(-20, -20, 40, 40)
        self._user_zoomed = False
        self._pins: dict[str, _Pin] = {}
        self._selected: str | None = None
        self.zone_items: dict[str, QGraphicsItem] = {}
        self._grid: list[QGraphicsItem] = []
        self._dim = None
        self.trail = geo.Trail()
        self._trail_items = []
        self._drone: _Mark | None = None
        self._past: list[QGraphicsItem] = []

    # ---------- site ----------

    def set_site(self, perimeter, zones, fence=()) -> None:
        """fence: the real boundary of a GPS site; the perimeter is then only
        the route inside it. Without one, the perimeter is both."""
        sc = self.scene()
        sc.clear()
        self._pins.clear()
        self.zone_items.clear()
        self._grid.clear()
        self._past.clear()
        all_pts = list(perimeter) + list(fence) + [p for z in zones for p in z.points]
        x, y, w, h = geo.bounds(all_pts, margin=15)
        self._site_rect = QRectF(x, y, w, h)
        span = max(w, h)
        sc.setSceneRect(self._site_rect.adjusted(-8 * span, -8 * span, 8 * span, 8 * span))
        self._draw_grid(x, y, w, h)

        # Dims satellite imagery a little so the drawing stays the loudest thing.
        big = sc.sceneRect()
        self._dim = sc.addRect(big, QPen(Qt.NoPen), QBrush(QColor(10, 10, 11, 80)))
        self._dim.setZValue(-1)
        self._dim.setVisible(self.style_name == "satellite")

        for z in zones:
            outline, fill_hex, alpha, dashed = ZONE_STYLE.get(z.kind, (COLOURS["muted"], COLOURS["text"], 20, True))
            fill = QColor(fill_hex)
            fill.setAlpha(alpha)
            casing = sc.addPolygon(_poly(z.points), _pen(CASING, 4), QBrush(Qt.NoBrush))
            casing.setZValue(1)
            item = sc.addPolygon(_poly(z.points), _pen(outline, 1.3, Qt.DashLine if dashed else Qt.SolidLine),
                                 QBrush(fill))
            item.setZValue(2)
            cn = sum(p[0] for p in z.points) / len(z.points)
            ce = sum(p[1] for p in z.points) / len(z.points)
            label = _Label(z.name, outline if z.kind != "work_area" else COLOURS["text"])
            label.setPos(*geo.to_scene(cn, ce))
            sc.addItem(label)
            self.zone_items[z.name] = item

        if len(perimeter) >= 3:
            sc.addPolygon(_poly(perimeter), _pen(CASING, 5), QBrush(Qt.NoBrush)).setZValue(5)
            line = sc.addPolygon(_poly(perimeter), _pen(COLOURS["text"], 1.8, Qt.DashLine), QBrush(Qt.NoBrush))
            line.setZValue(6)
            self.perimeter_item = line

        if len(fence) >= 3:
            sc.addPolygon(_poly(fence), _pen(CASING, 5), QBrush(Qt.NoBrush)).setZValue(5)
            sc.addPolygon(_poly(fence), _pen(COLOURS["text"], 1.8), QBrush(Qt.NoBrush)).setZValue(6)

        home = _Mark("home")
        sc.addItem(home)

        trail_casing = sc.addPath(QPainterPath(), _pen(CASING, 4))
        trail_casing.setZValue(9)
        trail = sc.addPath(QPainterPath(), _pen(COLOURS["muted"], 1.6))
        trail.setZValue(10)
        self._trail_items = [trail_casing, trail]
        self._drone = _Mark("drone")
        self._drone.setVisible(False)
        sc.addItem(self._drone)
        self.trail.clear()
        self.fit()

    def _draw_grid(self, x, y, w, h) -> None:
        sc = self.scene()
        step = geo.grid_step(max(w, h))
        pen = _pen(COLOURS["grid"], 1)
        r = sc.sceneRect()
        gx0, gx1 = math.floor(r.left() / step) * step, math.ceil(r.right() / step) * step
        gy0, gy1 = math.floor(r.top() / step) * step, math.ceil(r.bottom() / step) * step
        v = gx0
        while v <= gx1:
            self._grid.append(sc.addLine(v, gy0, v, gy1, pen))
            v += step
        v = gy0
        while v <= gy1:
            self._grid.append(sc.addLine(gx0, v, gx1, v, pen))
            v += step
        for item in self._grid:
            item.setZValue(-2)
            item.setVisible(self.style_name == "dark")

    # ---------- style ----------

    def set_style(self, name: str, credit: str = "") -> None:
        self.style_name = name
        self.credit = credit if name == "satellite" else ""
        for item in self._grid:
            item.setVisible(name == "dark")
        if self._dim is not None:
            self._dim.setVisible(name == "satellite")
        self.viewport().update()

    # ---------- live items ----------

    def update_drone(self, north: float, east: float, heading_deg: float, visible: bool = True) -> None:
        if self._drone is None:
            return
        self._drone.setVisible(visible)
        if not visible:
            return
        self._drone.setPos(*geo.to_scene(north, east))
        self._drone.setRotation(heading_deg)  # Qt rotates clockwise, like compass headings
        if self.trail.add(north, east) and self._trail_items:
            path = QPainterPath()
            pts = list(self.trail.points)
            path.moveTo(*geo.to_scene(*pts[0]))
            for p in pts[1:]:
                path.lineTo(*geo.to_scene(*p))
            for item in self._trail_items:
                item.setPath(path)

    def show_past(self, north: float, east: float, heading_deg: float, label: str, runs=()) -> None:
        """Mark where the drone was at an earlier time, with the way it came.
        The live drone stays on the map as well."""
        self.clear_past()
        sc = self.scene()
        path = QPainterPath()
        for run in runs:
            path.moveTo(*geo.to_scene(*run[0]))
            for q in run[1:]:
                path.lineTo(*geo.to_scene(*q))
        for pen, z in ((_pen(CASING, 4), 11), (_pen(COLOURS["text"], 1.6, Qt.DashLine), 12)):
            line = sc.addPath(path, pen)
            line.setZValue(z)
            self._past.append(line)
        mark = _Mark("past")
        mark.setRotation(heading_deg)
        text = _Label(label, COLOURS["text"])
        text.setZValue(31)
        text.setTransform(QTransform.fromTranslate(0, 28))   # pixels: below the marker
        for item in (mark, text):
            item.setPos(*geo.to_scene(north, east))
            sc.addItem(item)
            self._past.append(item)

    def clear_past(self) -> None:
        for item in self._past:
            self.scene().removeItem(item)
        self._past.clear()

    def add_alert(self, key: str, level: str, north_east) -> None:
        if north_east is None or key in self._pins:
            return
        pin = _Pin(key, level, *north_east, self.alert_clicked.emit)
        self.scene().addItem(pin)
        self._pins[key] = pin

    def clear_trail(self) -> None:
        self.trail.clear()
        for item in self._trail_items:
            item.setPath(QPainterPath())

    def clear_alerts(self) -> None:
        for pin in self._pins.values():
            self.scene().removeItem(pin)
        self._pins.clear()
        self._selected = None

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
        self.view_changed.emit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._user_zoomed:
            self.fitInView(self._site_rect, Qt.KeepAspectRatio)
        self.view_changed.emit()

    def wheelEvent(self, event):
        factor = 1.2 if event.angleDelta().y() > 0 else 1 / 1.2
        new_scale = self.transform().m11() * factor
        if 0.02 <= new_scale <= 200:          # metres-per-pixel limits
            self.scale(factor, factor)
            self._user_zoomed = True
            self.view_changed.emit()

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        self.view_changed.emit()

    def mouseDoubleClickEvent(self, event):
        self.fit()

    # ---------- overlays drawn in window pixels ----------

    def drawForeground(self, p: QPainter, rect):
        p.save()
        p.resetTransform()
        p.setRenderHint(QPainter.Antialiasing)
        vw, vh = self.viewport().width(), self.viewport().height()
        self._draw_scale_bar(p, vh)
        if self.credit:
            f = mono(7, 400, 104)
            p.setFont(f)
            fm = QFontMetricsF(f)
            tw = fm.horizontalAdvance(self.credit)
            box = QRectF(vw - tw - 26, vh - fm.height() - 18, tw + 14, fm.height() + 8)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(10, 10, 11, 200))
            p.drawRoundedRect(box, 4, 4)
            p.setPen(QColor(COLOURS["text"]))
            p.drawText(box, Qt.AlignCenter, self.credit)
        paint_card_corners(p, vw, vh, self.corner_colour)
        p.restore()

    def _draw_scale_bar(self, p: QPainter, vh: int) -> None:
        px_per_m = self.transform().m11()
        if px_per_m <= 0:
            return
        metres = geo.grid_step(800 / px_per_m)   # a round length near 100 px
        length = metres * px_per_m
        x0, y0 = 20, vh - 22
        p.setPen(QPen(CASING, 4))
        p.drawLine(QPointF(x0, y0), QPointF(x0 + length, y0))
        p.setPen(QPen(QColor(COLOURS["text"]), 1.5))
        p.drawLine(QPointF(x0, y0), QPointF(x0 + length, y0))
        p.drawLine(QPointF(x0, y0 - 4), QPointF(x0, y0))
        p.drawLine(QPointF(x0 + length, y0 - 4), QPointF(x0 + length, y0))
        p.setFont(mono(7, 500, 115))
        label = f"{metres:g} M" if metres < 1000 else f"{metres / 1000:g} KM"
        p.setPen(QColor(10, 10, 11, 220))
        p.drawText(QPointF(x0 + 1, y0 - 7), label)
        p.setPen(QColor(COLOURS["text"]))
        p.drawText(QPointF(x0, y0 - 8), label)


def paint_card_corners(p: QPainter, w: int, h: int, outside: QColor, radius: float = 12) -> None:
    """Round a view's corners to match the cards: paint the window colour
    outside a rounded rectangle, then the card's thin border."""
    full = QPainterPath()
    full.addRect(QRectF(0, 0, w, h))
    rounded = QPainterPath()
    rounded.addRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), radius, radius)
    p.setPen(Qt.NoPen)
    p.setBrush(outside)
    p.drawPath(full.subtracted(rounded))
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(COLOURS["border"]), 1))
    p.drawPath(rounded)

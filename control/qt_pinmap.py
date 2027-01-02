"""
The map on the SITE page: numbered pins, the fence joining them, and the
flight path inside it. Click to add a pin, drag a pin to move it, drag the
background to look around.

Pins are placed with the same formula as the satellite tiles (site.py), so
they always sit on the right spot in the picture. Lengths and areas are NOT
measured here: gps_maths does that with a more exact formula.
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QGraphicsItem

from . import geo, site
from .qt_map import CASING, SiteMap, _Label, _pen
from .theme import COLOURS, mono

GRAB_PX = 14            # this close to a pin counts as on it
CLICK_PX = 4            # moving less than this is a click, not a drag
REACH_M = 60_000        # how far the map can be dragged from where it starts


class _NumberedPin(QGraphicsItem):
    def __init__(self, number: int, name: str):
        super().__init__()
        self.number, self.name, self.selected = number, name, False
        self.setFlag(QGraphicsItem.ItemIgnoresTransformations)
        self.setZValue(25)

    def boundingRect(self):
        return QRectF(-14, -14, 28, 28)

    def paint(self, p, *_):
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(CASING, 4))
        p.setBrush(QColor(COLOURS["alert"] if self.selected else COLOURS["text"]))
        p.drawEllipse(QPointF(0, 0), 10, 10)
        p.setPen(QColor(COLOURS["bg"]))
        p.setFont(mono(8 if self.number < 100 else 6, 600, 100))
        p.drawText(self.boundingRect(), Qt.AlignCenter, str(self.number))


class PinMap(SiteMap):
    clicked_at = Signal(float, float)           # lat, lon: the person wants a pin here
    pin_dropped = Signal(int, float, float)     # which pin, and where it was dragged to
    pin_picked = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.adding = True
        self.origin: site.LatLon | None = None      # the place that is (0, 0) on the map
        self._drawn: list[QGraphicsItem] = []
        self._markers: list[_NumberedPin] = []
        self._names: list[_Label | None] = []
        self._fence = []
        self._pressed: QPointF | None = None        # where the mouse button went down
        self._dragging: int | None = None
        self._set_reach()

    def _set_reach(self) -> None:
        r = QRectF(-REACH_M, -REACH_M, 2 * REACH_M, 2 * REACH_M)
        self.scene().setSceneRect(r)
        self._dim = self.scene().addRect(r, QPen(Qt.NoPen), QBrush(QColor(10, 10, 11, 80)))
        self._dim.setZValue(-1)
        self._dim.setVisible(False)

    # ---------- GPS <-> map ----------

    def set_origin(self, origin: site.LatLon | None) -> None:
        self.origin = origin

    def _to_map(self, lat: float, lon: float) -> QPointF:
        return QPointF(*geo.to_scene(*site.latlon_to_offset(self.origin, lat, lon)))

    def _to_gps(self, p: QPointF) -> site.LatLon:
        return site.offset_to_latlon(self.origin, -p.y(), p.x())        # the map's y goes down

    # ---------- drawing ----------

    def show_pins(self, pins, routes, selected: int = -1) -> None:
        """pins: (lat, lon, name) in order. routes: the flight path, as loops of (lat, lon)."""
        sc = self.scene()
        for item in self._drawn:
            sc.removeItem(item)
        self._drawn, self._markers, self._names, self._fence = [], [], [], []
        self._dragging = None
        if self.origin is None or not pins:
            self._site_rect = QRectF(-300, -300, 600, 600)
            self.viewport().update()
            return
        spots = [self._to_map(lat, lon) for lat, lon, _ in pins]
        for loop in routes:
            line = QPolygonF([self._to_map(*p) for p in loop])
            self._draw(sc.addPolygon(line, _pen(CASING, 4), QBrush(Qt.NoBrush)), 3)
            self._draw(sc.addPolygon(line, _pen(COLOURS["muted"], 1.6, Qt.DashLine), QBrush(Qt.NoBrush)), 4)
        fill = QColor(COLOURS["text"])
        fill.setAlpha(22)
        for pen, brush, z in ((_pen(CASING, 5), QBrush(Qt.NoBrush), 5), (_pen(COLOURS["text"], 2.2), QBrush(fill), 6)):
            self._fence.append(self._draw(sc.addPolygon(QPolygonF(spots), pen, brush), z))
        for i, (spot, (_, _, name)) in enumerate(zip(spots, pins)):
            marker = _NumberedPin(i + 1, name)
            marker.setPos(spot)
            marker.selected = i == selected
            sc.addItem(marker)
            self._drawn.append(marker)
            self._markers.append(marker)
            self._names.append(self._name_tag(name, spot) if name else None)
        x, y, w, h = geo.bounds([(-p.y(), p.x()) for p in spots], margin=40, min_size=150)
        self._site_rect = QRectF(x, y, w, h)
        self.viewport().update()

    def _draw(self, item, z):
        item.setZValue(z)
        self._drawn.append(item)
        return item

    def _name_tag(self, name: str, spot: QPointF) -> _Label:
        label = _Label(name, COLOURS["text"])
        # Beside the pin, in screen pixels, whatever the zoom.
        label._rect.moveLeft(16)
        label.setPos(spot)
        self.scene().addItem(label)
        self._drawn.append(label)
        return label

    def select(self, index: int) -> None:
        for i, marker in enumerate(self._markers):
            marker.selected = i == index
            marker.update()

    def keep_in_view(self, lat: float, lon: float) -> None:
        """A typed pin may be off the edge: show the whole site if it is."""
        at = self.mapFromScene(self._to_map(lat, lon))
        if not self.viewport().rect().adjusted(20, 20, -20, -20).contains(at):
            self.fit()

    # ---------- mouse ----------

    def _pin_under(self, at: QPointF) -> int | None:
        best = None
        for i, marker in enumerate(self._markers):
            d = QPointF(self.mapFromScene(marker.pos())) - at
            away = (d.x() ** 2 + d.y() ** 2) ** 0.5
            if away <= GRAB_PX and (best is None or away < best[0]):
                best = (away, i)
        return best[1] if best else None

    def mousePressEvent(self, event):
        self._pressed = None
        if event.button() == Qt.LeftButton and self.origin is not None:
            self._pressed = event.position()
            self._dragging = self._pin_under(event.position())
            if self._dragging is not None:
                event.accept()
                return              # holding a pin: the background must not move too
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging is None or self._pressed is None:
            super().mouseMoveEvent(event)
            return
        if self._moved(event):
            spot, i = self.mapToScene(event.position().toPoint()), self._dragging
            self._markers[i].setPos(spot)
            if self._names[i]:
                self._names[i].setPos(spot)
            for fence in self._fence:
                line = fence.polygon()
                line[i] = spot
                fence.setPolygon(line)

    def mouseReleaseEvent(self, event):
        pressed, held, moved = self._pressed, self._dragging, self._moved(event)
        self._pressed = self._dragging = None
        super().mouseReleaseEvent(event)
        if pressed is None or event.button() != Qt.LeftButton:
            return
        if held is not None:
            if moved:
                self.pin_dropped.emit(held, *self._to_gps(self.mapToScene(event.position().toPoint())))
            else:
                self.pin_picked.emit(held)
        elif self.adding and not moved:
            self.clicked_at.emit(*self._to_gps(self.mapToScene(event.position().toPoint())))

    def _moved(self, event) -> bool:
        return self._pressed is not None and (event.position() - self._pressed).manhattanLength() > CLICK_PX

    def mouseDoubleClickEvent(self, event):
        self._pressed = None        # the first click already counted; the second adds nothing

    # ---------- a hint when there is nowhere to show ----------

    def drawForeground(self, p, rect):
        super().drawForeground(p, rect)
        if self.origin is not None:
            return
        p.save()
        p.resetTransform()
        p.setPen(QColor(COLOURS["muted"]))
        p.setFont(mono(9, 500, 104))
        p.drawText(QRectF(self.viewport().rect()), Qt.AlignCenter,
                   "Paste the first corner's location,\nand the map will open there.")
        p.restore()

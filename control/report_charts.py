"""
Charts and site maps for reports, drawn with QPainter so the same drawing
appears in the REPORTS tab (dark) and in the exported PDF (light, for print).
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPolygonF

from .theme import COLOURS, mono

DARK = {"bg": COLOURS["panel"], "text": COLOURS["text"], "muted": COLOURS["muted"],
        "faint": COLOURS["faint"], "grid": COLOURS["grid"], "border": COLOURS["border"],
        "alert": COLOURS["alert"], "bar": COLOURS["text"], "zone": COLOURS["border"]}
LIGHT = {"bg": "#FFFFFF", "text": "#0A0A0B", "muted": "#55555D", "faint": "#8A8A92",
         "grid": "#ECECEF", "border": "#C9C9CF", "alert": "#E0483D", "bar": "#0A0A0B",
         "zone": "#D9D9DE"}


def _font(size: float, weight: int = 400) -> QFont:
    return mono(size, weight, 108)


def paint_bars(p: QPainter, rect: QRectF, items: list[tuple[str, int, bool]], pal: dict) -> None:
    """Horizontal bars: (label, value, highlight)."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    if not items:
        p.setPen(QColor(pal["muted"]))
        p.setFont(_font(7.5))
        p.drawText(rect, Qt.AlignCenter, "NO DATA")
        p.restore()
        return
    top = max(v for _, v, _ in items) or 1
    row_h = min(26.0, rect.height() / len(items))
    label_w = rect.width() * 0.42
    p.setFont(_font(7.5))
    for k, (label, value, hot) in enumerate(items):
        y = rect.top() + k * row_h
        p.setPen(QColor(pal["muted"]))
        p.drawText(QRectF(rect.left(), y, label_w - 8, row_h), Qt.AlignVCenter | Qt.AlignLeft,
                   p.fontMetrics().elidedText(label.upper(), Qt.ElideRight, int(label_w - 8)))
        bar_w = (rect.width() - label_w - 34) * value / top
        bar = QRectF(rect.left() + label_w, y + row_h * 0.3, max(bar_w, 1.5 if value else 0), row_h * 0.4)
        path = QPainterPath()
        path.addRoundedRect(bar, 2, 2)
        p.fillPath(path, QColor(pal["alert"] if hot else pal["bar"]))
        p.setPen(QColor(pal["text"]))
        p.drawText(QRectF(bar.right() + 6, y, 40, row_h), Qt.AlignVCenter | Qt.AlignLeft, str(value))
    p.restore()


def paint_hours(p: QPainter, rect: QRectF, counts: list[int], serious: list[int] | None, pal: dict) -> None:
    """24 columns, one per hour. The MEDIUM/HIGH share of each is drawn in the alert colour."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    axis_h = 16
    chart = QRectF(rect.left(), rect.top() + 14, rect.width(), rect.height() - axis_h - 14)
    top = max(counts) if counts and max(counts) else 1
    col = chart.width() / 24
    p.setPen(QPen(QColor(pal["grid"]), 1))
    p.drawLine(QPointF(chart.left(), chart.bottom()), QPointF(chart.right(), chart.bottom()))
    p.setFont(_font(6.5))
    for h in range(24):
        x = chart.left() + h * col
        n = counts[h]
        if n:
            hgt = chart.height() * n / top
            full = QRectF(x + col * 0.18, chart.bottom() - hgt, col * 0.64, hgt)
            p.fillRect(full, QColor(pal["bar"]))
            if serious and serious[h]:
                sh = chart.height() * serious[h] / top
                p.fillRect(QRectF(full.left(), chart.bottom() - sh, full.width(), sh), QColor(pal["alert"]))
            p.setPen(QColor(pal["text"]))
            p.drawText(QRectF(x - 6, full.top() - 14, col + 12, 12), Qt.AlignCenter, str(n))
        if h % 3 == 0:
            p.setPen(QColor(pal["muted"]))
            p.drawText(QRectF(x + 1, chart.bottom() + 3, col * 3, axis_h), Qt.AlignLeft | Qt.AlignTop, f"{h:02d}")
    p.restore()


def _fit(points, rect: QRectF, margin: float = 14):
    """Map (north, east) metres into rect, north up, keeping the scale equal."""
    ns = [pt[0] for pt in points]
    es = [pt[1] for pt in points]
    n0, n1, e0, e1 = min(ns), max(ns), min(es), max(es)
    span_n, span_e = max(n1 - n0, 10.0), max(e1 - e0, 10.0)
    scale = min((rect.width() - 2 * margin) / span_e, (rect.height() - 2 * margin) / span_n)
    cn, ce = (n0 + n1) / 2, (e0 + e1) / 2
    cx, cy = rect.center().x(), rect.center().y()

    def to(ne):
        return QPointF(cx + (ne[1] - ce) * scale, cy - (ne[0] - cn) * scale)
    return to, scale


SITE_MARGIN_M = 25.0     # hotspot map: shown around the site; further out is marked at the edge


def outside_site(perimeter, zones, ne) -> bool:
    """True if ne is beyond the area the hotspot map shows."""
    site = list(perimeter or []) + [q for z in zones or [] for q in z.points]
    if not site:
        return False
    return not (min(q[0] for q in site) - SITE_MARGIN_M <= ne[0] <= max(q[0] for q in site) + SITE_MARGIN_M
                and min(q[1] for q in site) - SITE_MARGIN_M <= ne[1] <= max(q[1] for q in site) + SITE_MARGIN_M)


def paint_site(p: QPainter, rect: QRectF, perimeter, zones, pal: dict, *, hotspots=(), paths=(),
               highlight_cell=None, show_labels: bool = True) -> None:
    """Perimeter, zones, hotspot circles (area by count) and observed paths.
    paths: list of segments per incident; each segment is a list of (north, east).
    Nothing is drawn across a gap: movement between drone passes is unknown.
    With hotspots the map is fitted to the site, and any further out are
    drawn as hollow markers on the edge, so a stray far position can't
    shrink the site to a dot."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setClipRect(rect)
    site = list(perimeter or [])
    for z in zones or []:
        site += list(z.points)
    pts = list(site)
    if hotspots and site:
        pad = [(min(q[0] for q in site) - SITE_MARGIN_M, min(q[1] for q in site) - SITE_MARGIN_M),
               (max(q[0] for q in site) + SITE_MARGIN_M, max(q[1] for q in site) + SITE_MARGIN_M)]
        pts += pad
    else:
        for c in hotspots:
            pts.append(c["centre"])
    for segs in paths:
        for seg in segs:
            pts += list(seg)
    if not pts:
        p.setPen(QColor(pal["muted"]))
        p.setFont(_font(7.5))
        p.drawText(rect, Qt.AlignCenter, "NO POSITIONS")
        p.restore()
        return
    to, scale = _fit(pts, rect)
    inner = rect.adjusted(9, 9, -9, -9)

    styles = {"work_area": (pal["muted"], pal["zone"], 150, False),
              "restricted": (pal["alert"], pal["alert"], 40, False),
              "fence_buffer": (pal["muted"], pal["muted"], 18, True)}
    p.setFont(_font(6.5, 500))
    for z in zones or []:
        line, fill, alpha, dashed = styles.get(z.kind, (pal["muted"], pal["zone"], 60, False))
        poly = QPolygonF([to(q) for q in z.points])
        c = QColor(fill)
        c.setAlpha(alpha)
        p.setBrush(QBrush(c))
        pen = QPen(QColor(line), 1.2)
        if dashed:
            pen.setStyle(Qt.DashLine)
        p.setPen(pen)
        p.drawPolygon(poly)
        if show_labels:
            p.setPen(QColor(line))
            p.drawText(poly.boundingRect(), Qt.AlignCenter, z.name.upper())
    if perimeter:
        pen = QPen(QColor(pal["text"]), 1.3, Qt.DashLine)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPolygon(QPolygonF([to(q) for q in perimeter]))

    if hotspots:
        top = max(c["count"] for c in hotspots) or 1
        for c in hotspots:
            r = 4 + 11 * math.sqrt(c["count"] / top)
            centre = to(c["centre"])
            far = not inner.contains(centre)
            if far:
                centre = QPointF(min(max(centre.x(), inner.left()), inner.right()),
                                 min(max(centre.y(), inner.top()), inner.bottom()))
                r = 6
            col = QColor(pal["alert"] if c["serious"] else pal["muted"])
            hot = highlight_cell is not None and tuple(c["cell"]) == tuple(highlight_cell)
            col.setAlpha(0 if far else 200 if hot else 90)
            p.setBrush(col)
            pen = QPen(QColor(pal["alert"] if c["serious"] else pal["muted"]), 1.2)
            if far:
                pen.setStyle(Qt.DotLine)
            p.setPen(pen)
            p.drawEllipse(centre, r, r)
            p.setPen(QColor(pal["text"]))
            p.setFont(_font(6.5, 500))
            p.drawText(QRectF(centre.x() - 20, centre.y() - 8, 40, 16), Qt.AlignCenter, str(c["count"]))

    for segs in paths:
        for seg in segs:
            if len(seg) > 1:
                p.setPen(QPen(QColor(pal["alert"]), 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.drawPolyline(QPolygonF([to(q) for q in seg]))
            for q in seg:
                p.setBrush(QColor(pal["alert"]))
                p.setPen(QPen(QColor(pal["bg"]), 1))
                p.drawEllipse(to(q), 3.2, 3.2)
        flat = [q for seg in segs for q in seg]
        if flat:
            p.setFont(_font(6, 500))
            p.setPen(QColor(pal["text"]))
            a, b = to(flat[0]), to(flat[-1])
            p.drawText(QPointF(a.x() + 6, a.y() - 5), "FIRST")
            if len(flat) > 1:
                p.drawText(QPointF(b.x() + 6, b.y() + 12), "LAST")

    # scale bar
    step = next(s for s in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000) if s * scale >= 40)
    x0, y0 = rect.left() + 10, rect.bottom() - 10
    p.setPen(QPen(QColor(pal["muted"]), 1.2))
    p.drawLine(QPointF(x0, y0), QPointF(x0 + step * scale, y0))
    p.setFont(_font(6))
    p.drawText(QPointF(x0, y0 - 4), f"{step} M")
    p.restore()


def render(width: int, height: int, draw, pal: dict, scale: float = 2.0) -> QImage:
    """Draw into an image (for the PDF), at `scale` times for sharp print."""
    img = QImage(int(width * scale), int(height * scale), QImage.Format_ARGB32)
    img.fill(QColor(pal["bg"]))
    p = QPainter(img)
    p.scale(scale, scale)
    draw(p, QRectF(0, 0, width, height))
    p.end()
    return img

"""
REPORTS tab: incidents, totals and analysis from intrusions.log, with PDF and
CSV export. Watch only and read only: nothing here sends anything to the
drone, and nothing writes to the log or the photos.

Live: new log lines refresh the report while keeping the filters, the
selected incident and the scroll position.
"""
from __future__ import annotations

import html
import os
from datetime import datetime

from PySide6.QtCore import QDateTime, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDateTimeEdit, QFileDialog, QFrame,
                               QGridLayout, QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QScrollArea, QSizePolicy, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from . import incidents as I
from . import report_charts as charts
from . import report_export
from .alerts_log import LogData
from .theme import COLOURS, LEVEL_COLOURS, mono, sans

C = COLOURS
THUMB = QSize(84, 56)
ROW_H = 64
COLUMNS = ["PHOTO", "#", "FIRST SEEN", "OBSERVED", "LEVEL", "ZONE", "MOVEMENT", "REVIEW", "PHOTOS"]
REVIEW_KEYS = [(I.REVIEW_REAL, "REAL"), (I.REVIEW_FALSE, "FALSE ALARM"), (I.REVIEW_NONE, "NOT REVIEWED")]


def _label(text="", font=None, name="", wrap=False, rich=False) -> QLabel:
    lab = QLabel(text)
    lab.setFont(font or sans(10))
    if name:
        lab.setObjectName(name)
    lab.setWordWrap(wrap)
    if rich:
        lab.setTextFormat(Qt.RichText)
    return lab


def _card(title: str | None = None) -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(22, 18, 22, 18)
    lay.setSpacing(10)
    if title:
        lay.addWidget(_label(title, mono(7.5, 500, 140), "cap"))
    return f, lay


def _pill(text: str, checked=True) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("seg")
    b.setFont(mono(7.5, 500, 118))
    b.setCheckable(True)
    b.setChecked(checked)
    b.setCursor(Qt.PointingHandCursor)
    return b


def _rich_table(head: list[str] | None, rows: list[list[str]], widths=None) -> str:
    if head is None:
        body = "".join("<tr>" + "".join(
            f"<td style='padding:3px 14px 3px 0'{f' width={widths[k]}' if widths and i == 0 else ''}>{c}</td>"
            for k, c in enumerate(r)) + "</tr>" for i, r in enumerate(rows))
        return f"<table cellspacing=0 width='100%'>{body}</table>"
    th = "".join(f"<td style='padding:0 14px 6px 0; color:{C['muted']}; font-family:\"IBM Plex Mono\";"
                 f" font-size:7pt; letter-spacing:1px'"
                 f"{f' width={widths[k]}' if widths else ''}>{html.escape(h)}</td>" for k, h in enumerate(head))
    body = "".join("<tr>" + "".join(f"<td style='padding:4px 14px 4px 0'>{c}</td>" for c in r) + "</tr>"
                   for r in rows)
    return f"<table cellspacing=0 width='100%'><tr>{th}</tr>{body}</table>"


class Chart(QWidget):
    """A QPainter drawing from report_charts, kept on screen."""

    def __init__(self, height: int, parent=None):
        super().__init__(parent)
        self.setFixedHeight(height)
        self.draw = None
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def paintEvent(self, _event):
        p = QPainter(self)
        if self.draw:
            self.draw(p, QRectF(self.rect()).adjusted(2, 2, -2, -2))
        p.end()


class ReportsView(QWidget):
    open_alert = Signal(str)        # alert key: show it in the LIVE view
    message = Signal(str)

    def __init__(self, *, perimeter, zones, find_photo, reviews, export_dir: str,
                 demo: bool = False, parent=None):
        super().__init__(parent)
        self.perimeter, self.zones = perimeter, zones
        self.find_photo = find_photo
        self.reviews = reviews
        self.export_dir = export_dir
        self.demo = demo
        self.data = LogData()
        self.dataset: I.Dataset | None = None
        self.report: I.Report | None = None
        self.selected_id: str | None = None
        self._detail_sig = None
        self._dirty = True
        self._all_time = True
        self._thumbs: dict[str, QPixmap] = {}
        self._photos: dict[str, QPixmap] = {}
        self._building = False

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(22)

        left = QVBoxLayout()
        left.setSpacing(16)
        left.addWidget(self._filters())
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        page = QWidget()
        self.page = QVBoxLayout(page)
        self.page.setContentsMargins(0, 0, 8, 0)
        self.page.setSpacing(16)
        self._build_page()
        self.scroll.setWidget(page)
        left.addWidget(self.scroll, 1)
        root.addLayout(left, 1)
        root.addWidget(self._detail_panel())

    # ---------- building ----------

    def _filters(self) -> QFrame:
        card, lay = _card()
        lay.setSpacing(12)
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(_label("FROM", mono(7, 500, 125), "cap"))
        self.f_from = QDateTimeEdit()
        self.f_to = QDateTimeEdit()
        for e in (self.f_from, self.f_to):
            e.setCalendarPopup(True)
            e.setDisplayFormat("dd MMM yyyy  HH:mm")
            e.setFont(mono(8.5))
            e.dateTimeChanged.connect(self._dates_edited)
        row.addWidget(self.f_from)
        row.addWidget(_label("TO", mono(7, 500, 125), "cap"))
        row.addWidget(self.f_to)
        self.b_all_time = _pill("ALL TIME")
        self.b_all_time.clicked.connect(self._all_time_clicked)
        row.addWidget(self.b_all_time)
        row.addSpacing(18)
        row.addWidget(_label("SESSION", mono(7, 500, 125), "cap"))
        self.f_session = QComboBox()
        self.f_session.setFont(mono(8.5))
        self.f_session.setMinimumWidth(230)
        self.f_session.currentIndexChanged.connect(self._filters_changed)
        row.addWidget(self.f_session)
        row.addWidget(_label("ZONE", mono(7, 500, 125), "cap"))
        self.f_zone = QComboBox()
        self.f_zone.setFont(mono(8.5))
        self.f_zone.setMinimumWidth(150)
        self.f_zone.currentIndexChanged.connect(self._filters_changed)
        row.addWidget(self.f_zone)
        row.addStretch(1)
        lay.addLayout(row)

        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(_label("LEVEL", mono(7, 500, 125), "cap"))
        row.addSpacing(6)
        self.f_levels = {}
        for lv in ("HIGH", "MEDIUM", "LOW"):
            b = _pill(lv)
            b.clicked.connect(self._filters_changed)
            self.f_levels[lv] = b
            row.addWidget(b)
        row.addSpacing(22)
        row.addWidget(_label("REVIEW", mono(7, 500, 125), "cap"))
        row.addSpacing(6)
        self.f_reviews = {}
        for key, text in REVIEW_KEYS:
            b = _pill(text)
            b.clicked.connect(self._filters_changed)
            self.f_reviews[key] = b
            row.addWidget(b)
        row.addStretch(1)
        self.b_csv = QPushButton("Export CSV")
        self.b_pdf = QPushButton("Export PDF")
        for b in (self.b_csv, self.b_pdf):
            b.setFont(sans(9.5, 500))
            b.setCursor(Qt.PointingHandCursor)
            row.addWidget(b)
        self.b_csv.clicked.connect(lambda: self._export("csv"))
        self.b_pdf.clicked.connect(lambda: self._export("pdf"))
        lay.addLayout(row)
        return card

    def _build_page(self) -> None:
        self.sim_banner = _label("", mono(7.5, 500, 200), "simtext")
        self.sim_banner.setAlignment(Qt.AlignCenter)
        self.sim_banner.setFixedHeight(28)
        self.sim_banner.setStyleSheet(f"background:{C['text']}; color:{C['bg']}; border-radius:8px;")
        self.page.addWidget(self.sim_banner)

        card, lay = _card("SUMMARY")
        self.summary = _label("", sans(11, 300), wrap=True, rich=True)
        lay.addWidget(self.summary)
        self.summary_note = _label("Built only from intrusions.log, which is read and never changed. "
                                   "Tracker numbers are not identities. Kestrel does not record why anyone "
                                   "was there. Movement between drone passes is unknown.",
                                   mono(7, 400, 108), "cap", wrap=True)
        lay.addWidget(self.summary_note)
        self.page.addWidget(card)

        totals = QHBoxLayout()
        totals.setSpacing(16)
        card, lay = _card("BY LEVEL")
        self.c_levels = Chart(90)
        lay.addWidget(self.c_levels)
        lay.addStretch(1)
        totals.addWidget(card, 2)
        card, lay = _card("BY ZONE  \u00b7  RESTRICTED IN RED")
        self.c_zones = Chart(110)
        lay.addWidget(self.c_zones)
        lay.addStretch(1)
        totals.addWidget(card, 3)
        card, lay = _card("BY HOUR  \u00b7  MEDIUM AND HIGH IN RED")
        self.c_hours = Chart(110)
        lay.addWidget(self.c_hours)
        lay.addStretch(1)
        totals.addWidget(card, 4)
        self.page.addLayout(totals)

        card, lay = _card()
        head = QHBoxLayout()
        self.t_title = _label("INCIDENTS", mono(7.5, 500, 140), "cap")
        head.addWidget(self.t_title)
        head.addStretch(1)
        head.addWidget(_label("CLICK A ROW FOR PHOTOS, REASONS AND PLACE", mono(7, 400, 112), "cap"))
        lay.addLayout(head)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(ROW_H)
        self.table.setIconSize(THUMB)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.setFont(sans(9.5))
        hh = self.table.horizontalHeader()
        hh.setFont(mono(6.5, 500, 125))
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        hh.setHighlightSections(False)
        for k, w in enumerate([THUMB.width() + 16, 44, 150, 84, 112, 150, 0, 110, 100]):
            if w:
                hh.resizeSection(k, w)
        hh.setSectionResizeMode(6, QHeaderView.Stretch)
        self.table.setStyleSheet(
            f"QTableWidget {{ background: transparent; border: none; }}"
            f"QTableWidget::item {{ border-bottom: 1px solid {C['border']}; padding-left: 6px; }}"
            f"QTableWidget::item:selected {{ background: {C['bg']}; color: {C['text']}; }}"
            f"QHeaderView::section {{ background: transparent; color: {C['muted']}; border: none;"
            f" border-bottom: 1px solid {C['border']}; padding: 4px 6px;"
            f" font-family: 'IBM Plex Mono'; font-size: 7pt; letter-spacing: 1px; }}")
        self.table.itemSelectionChanged.connect(self._row_selected)
        lay.addWidget(self.table)
        self.page.addWidget(card)

        grid = QGridLayout()
        grid.setSpacing(16)
        card, lay = _card("NEEDS ATTENTION  \u00b7  RANKED, WITH EVIDENCE")
        self.a_attention = _label("", sans(10), wrap=True, rich=True)
        self.a_attention.linkActivated.connect(self._link)
        lay.addWidget(self.a_attention)
        lay.addStretch(1)
        grid.addWidget(card, 0, 0, 1, 2)
        card, lay = _card("MEDIUM AND HIGH THREATS BY ZONE AND HOUR")
        self.a_serious = _label("", sans(10), wrap=True, rich=True)
        lay.addWidget(self.a_serious)
        lay.addStretch(1)
        grid.addWidget(card, 1, 0)
        card, lay = _card("HOTSPOTS  \u00b7  BUSIEST HOURS  \u00b7  REPEAT LOCATIONS")
        self.c_hotspots = Chart(300)
        lay.addWidget(self.c_hotspots)
        self.a_hotspots = _label("", sans(10), wrap=True, rich=True)
        lay.addWidget(self.a_hotspots)
        lay.addStretch(1)
        grid.addWidget(card, 1, 1)
        card, lay = _card("CHANGES BETWEEN SESSIONS")
        self.a_sessions = _label("", sans(10), wrap=True, rich=True)
        lay.addWidget(self.a_sessions)
        lay.addStretch(1)
        grid.addWidget(card, 2, 0)
        card, lay = _card("MOVEMENT  \u00b7  THRESHOLDS USED")
        self.a_movement = _label("", sans(10), wrap=True, rich=True)
        lay.addWidget(self.a_movement)
        lay.addStretch(1)
        grid.addWidget(card, 2, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        self.page.addLayout(grid)
        self.page.addStretch(1)

    def _detail_panel(self) -> QWidget:
        wrap = QScrollArea()
        wrap.setWidgetResizable(True)
        wrap.setFrameShape(QFrame.NoFrame)
        wrap.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        wrap.setFixedWidth(440)
        self.detail_scroll = wrap
        card, lay = _card()
        lay.setSpacing(12)
        self.d_title = _label("No incident selected", sans(22, 200, 104))
        lay.addWidget(self.d_title)
        self.d_meta = _label("", mono(7.5, 400, 108), "cap", wrap=True, rich=True)
        lay.addWidget(self.d_meta)
        lay.addWidget(_label("PLACE  \u00b7  OBSERVED PATH ONLY", mono(7, 500, 140), "cap"))
        self.d_map = Chart(230)
        lay.addWidget(self.d_map)
        lay.addWidget(_label("MOVEMENT", mono(7, 500, 140), "cap"))
        self.d_movement = _label("", sans(9.5), wrap=True, rich=True)
        lay.addWidget(self.d_movement)
        lay.addWidget(_label("REASONS", mono(7, 500, 140), "cap"))
        self.d_reasons = _label("", sans(9.5), wrap=True, rich=True)
        lay.addWidget(self.d_reasons)
        self.d_photos_title = _label("PHOTOS", mono(7, 500, 140), "cap")
        lay.addWidget(self.d_photos_title)
        self.d_photos = QVBoxLayout()
        self.d_photos.setSpacing(10)
        lay.addLayout(self.d_photos)
        self.d_open = QPushButton("Review in LIVE view")
        self.d_open.setFont(sans(9.5, 500))
        self.d_open.setToolTip("Mark the alerts real or false alarm. Nothing is sent to the drone.")
        self.d_open.clicked.connect(self._open_live)
        self.d_open.setEnabled(False)
        lay.addWidget(self.d_open)
        lay.addStretch(1)
        wrap.setWidget(card)
        return wrap

    # ---------- data in ----------

    def set_data(self, data: LogData) -> None:
        """Called whenever the log grows (or the demo adds alerts)."""
        self.data = data
        self.refresh()

    def set_site(self, perimeter, zones) -> None:
        self.perimeter, self.zones = perimeter, zones
        self._detail_sig = None         # redraw the open incident's map too
        self.refresh()

    def refresh(self) -> None:
        if self.isVisible():
            self._rebuild()
        else:
            self._dirty = True

    def showEvent(self, event):
        super().showEvent(event)
        if self._dirty:
            self._rebuild()

    # ---------- filters ----------

    def _dates_edited(self, *_):
        if self._building:
            return
        self._all_time = False
        self.b_all_time.setChecked(False)
        self._filters_changed()

    def _all_time_clicked(self):
        self._all_time = True
        self.b_all_time.setChecked(True)
        self._rebuild()

    def _filters_changed(self, *_):
        if not self._building:
            self._rebuild(data_changed=False)

    def filters(self) -> I.Filters:
        f = I.Filters()
        if not self._all_time:
            f.start = self.f_from.dateTime().toPython().replace(second=0, microsecond=0)
            f.end = self.f_to.dateTime().toPython().replace(second=59, microsecond=0)
        f.levels = {lv for lv, b in self.f_levels.items() if b.isChecked()}
        f.reviews = {k for k, b in self.f_reviews.items() if b.isChecked()}
        z = self.f_zone.currentData()
        f.zones = None if z is None else {z}
        s = self.f_session.currentData()
        f.sessions = None if s is None else {s}
        return f

    def _fill_combo(self, combo: QComboBox, first: str, items: list[tuple[str, object]]) -> None:
        keep = combo.currentData()
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(first, None)
        for text, value in items:
            combo.addItem(text, value)
        idx = combo.findData(keep) if keep is not None else 0
        combo.setCurrentIndex(max(0, idx))
        combo.blockSignals(False)

    # ---------- rebuild ----------

    def _rebuild(self, data_changed: bool = True) -> None:
        self._dirty = False
        bar = self.scroll.verticalScrollBar()
        dbar = self.detail_scroll.verticalScrollBar()
        keep_scroll, keep_detail = bar.value(), dbar.value()
        self._building = True
        try:
            if data_changed or self.dataset is None:
                self.dataset = I.build(self.data, self.zones, self.reviews, self.find_photo)
                ds = self.dataset
                with_alerts = sorted({i.session for i in ds.incidents})
                by_no = {s.number: s for s in ds.sessions}
                self._fill_combo(self.f_session, "All sessions", [(by_no[n].label, n) for n in with_alerts])
                self._fill_combo(self.f_zone, "All zones",
                                 [(z, z) for z in ds.zone_names] + [("No zone", I.NO_ZONE)])
                if self._all_time and ds.incidents:
                    lo = min(i.first for i in ds.incidents).replace(second=0)
                    hi = max(i.last for i in ds.incidents).replace(second=0)
                    self.f_from.setDateTime(QDateTime(lo))
                    self.f_to.setDateTime(QDateTime(hi))
            self.report = I.make_report(self.dataset, self.filters())
            self._show_report()
        finally:
            self._building = False
        # Keep the reader where they were: restore after the layout settles.
        self.page.activate()
        bar.setValue(keep_scroll)
        dbar.setValue(keep_detail)
        QTimer.singleShot(0, lambda: (bar.setValue(keep_scroll), dbar.setValue(keep_detail)))

    def _show_report(self) -> None:
        r = self.report
        restricted = {z.name for z in self.zones if z.kind == "restricted"}
        if r.simulated:
            self.sim_banner.setText("ALL DATA SHOWN IS SIMULATED  \u00b7  NOT FROM A REAL DRONE" if r.all_simulated
                                    else "SOME INCIDENTS ARE SIMULATED  \u00b7  MARKED SIM")
        self.sim_banner.setVisible(r.simulated)
        self.summary.setText("".join(f"<p style='margin:0 0 6px 0'>{html.escape(s)}</p>" for s in r.summary()))

        lv = r.by_level()
        self.c_levels.draw = lambda p, rect: charts.paint_bars(
            p, rect, [(k, lv[k], k == "HIGH") for k in ("HIGH", "MEDIUM", "LOW")], charts.DARK)
        zn = r.by_zone()
        self.c_zones.setFixedHeight(max(90, 26 * len(zn)))
        self.c_zones.draw = lambda p, rect: charts.paint_bars(
            p, rect, [(k, v, k in restricted) for k, v in zn.items()], charts.DARK)
        hrs, ser = r.by_hour(), r.by_hour(("MEDIUM", "HIGH"))
        self.c_hours.draw = lambda p, rect: charts.paint_hours(p, rect, hrs, ser, charts.DARK)

        self._fill_table()
        self._fill_analysis()
        for c in (self.c_levels, self.c_zones, self.c_hours, self.c_hotspots):
            c.update()
        self._show_detail()

    def _thumb(self, path: str | None) -> QPixmap | None:
        if not path:
            return None
        if path not in self._thumbs:
            pix = QPixmap(path)
            self._thumbs[path] = pix.scaled(THUMB, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation) \
                if not pix.isNull() else QPixmap()
        pix = self._thumbs[path]
        return None if pix.isNull() else pix

    def _fill_table(self) -> None:
        incs = list(reversed(self.report.incidents))       # newest first
        t = self.table
        t.blockSignals(True)
        t.clearContents()
        t.setRowCount(len(incs))
        select_row = None
        for row, inc in enumerate(incs):
            photo = next((p for _, p in inc.photos if p), None)
            first = QTableWidgetItem()
            pix = self._thumb(photo)
            if pix:
                first.setData(Qt.DecorationRole, pix)
            else:
                first.setText("PHOTO\nMISSING" if inc.missing_photos else "NO\nPHOTO")
                first.setForeground(QColor(C["alert"] if inc.missing_photos else C["faint"]))
                first.setFont(mono(6.5, 500, 112))
            first.setData(Qt.UserRole, inc.id)
            m = inc.movement
            photos = f"{len(inc.photos) - inc.missing_photos}/{len(inc.photos)}"
            cells = [first, QTableWidgetItem(str(inc.number)),
                     QTableWidgetItem(f"{m.first_seen:%d %b %H:%M:%S}"),
                     QTableWidgetItem(I.fmt_duration(m.observed_s)),
                     QTableWidgetItem(inc.level + ("  SIM" if inc.simulated else "")),
                     QTableWidgetItem(inc.zone_label),
                     QTableWidgetItem(m.label),
                     QTableWidgetItem(I.REVIEW_TEXT[inc.review]),
                     QTableWidgetItem(photos + ("  MISSING" if inc.missing_photos else ""))]
            for k, item in enumerate(cells):
                if k:
                    item.setFont(mono(8, 400, 104) if k in (1, 2, 3, 8) else sans(9.5))
                t.setItem(row, k, item)
            cells[4].setForeground(QColor(LEVEL_COLOURS.get(inc.level, C["text"])))
            if inc.restricted:
                cells[5].setForeground(QColor(C["alert"]))
                cells[6].setForeground(QColor(C["alert"]))
            if inc.missing_photos:
                cells[8].setForeground(QColor(C["alert"]))
            if inc.review != I.REVIEW_NONE:
                cells[7].setForeground(QColor(C["alert"] if inc.review == I.REVIEW_REAL else C["muted"]))
            if inc.id == self.selected_id:
                select_row = row
        header = t.horizontalHeader().height() or 28
        t.setFixedHeight(header + ROW_H * len(incs) + 4)
        if select_row is not None:
            t.selectRow(select_row)
        else:
            t.clearSelection()
        t.blockSignals(False)
        n_alerts = sum(len(i.alerts) for i in self.report.incidents)
        self.t_title.setText(f"INCIDENTS  \u00b7  {len(incs)}  \u00b7  {n_alerts} ALERTS"
                             + (f"  \u00b7  {len(self.dataset.incidents) - len(incs)} HIDDEN BY FILTERS"
                                if len(incs) < len(self.dataset.incidents) else ""))

    def _fill_analysis(self) -> None:
        r = self.report
        att = r.attention()
        if att:
            rows = []
            for k, it in enumerate(att, 1):
                inc = it["incident"]
                colour = LEVEL_COLOURS.get(inc.level, C["text"])
                rows.append([f"<span style='font-family:\"IBM Plex Mono\"; color:{C['muted']}'>{k}</span>",
                             f"<a href='inc:{inc.number}' style='color:{colour}; text-decoration:none'>"
                             f"Incident {inc.number} \u00b7 {inc.level}</a>"
                             + (" <span style='color:#A8A8B0'>SIM</span>" if inc.simulated else ""),
                             f"<span style='font-family:\"IBM Plex Mono\"'>{it['score']}</span>",
                             html.escape("; ".join(it["evidence"]))])
            self.a_attention.setText(
                _rich_table(["RANK", "INCIDENT", "SCORE", "EVIDENCE"], rows, ["6%", "22%", "8%", "64%"])
                + f"<p style='color:{C['muted']}; font-family:\"IBM Plex Mono\"; font-size:7pt'>SCORE = HIGH 30 / "
                  "MEDIUM 15, NOT REVIEWED 10 (REAL 5), RESTRICTED ZONE 10, REPEAT PLACE 5, MISSING PHOTO 3. "
                  "FALSE ALARMS LEFT OUT.</p>")
        else:
            self.a_attention.setText("Nothing needs attention in this selection.")

        table = r.serious_by_zone_hour()
        hrs = sorted({h for row in table.values() for h in row})
        text = _rich_table(["ZONE"] + [f"{h:02d}:00" for h in hrs] + ["TOTAL"],
                           [[html.escape(z)] + [str(row.get(h, "")) for h in hrs] + [f"<b>{sum(row.values())}</b>"]
                            for z, row in table.items()]) if table else "No medium or high threats here."
        reasons = r.serious_reasons()
        if reasons:
            text += "<p style='margin-top:14px'></p>" + _rich_table(
                ["SCORE", "SCORING REASON", "INCIDENTS"],
                [[f"<span style='font-family:\"IBM Plex Mono\"; color:"
                  f"{C['alert'] if s > 0 else C['muted']}'>{s:+d}</span>",
                  html.escape(t[:1].upper() + t[1:]), str(n)] for t, s, n in reasons], ["12%", "72%", "16%"])
        self.a_serious.setText(text)

        hot = r.hotspots()
        self.c_hotspots.draw = lambda p, rect: charts.paint_site(p, rect, self.perimeter, self.zones,
                                                                 charts.DARK, hotspots=hot)
        hours = r.by_hour()
        busiest = [h for h in sorted(range(24), key=lambda h: -hours[h])[:3] if hours[h]]
        far = sum(c["count"] for c in hot if charts.outside_site(self.perimeter, self.zones, c["centre"]))
        text = (f"<p><b>Busiest hours:</b> "
                + (", ".join(f"{h:02d}:00\u2013{(h + 1) % 24:02d}:00 ({hours[h]})" for h in busiest) or "none")
                + "</p>")
        rep = r.repeat_locations()
        text += ("<p><b>Repeat locations</b> (incidents in more than one session):</p>" + _rich_table(
            ["PLACE", "ZONE", "INCIDENTS", "SESSIONS"],
            [[f"{c['centre'][0]:.0f} m N, {c['centre'][1]:.0f} m E", html.escape(", ".join(c["zones"]) or I.NO_ZONE),
              str(c["count"]), ", ".join(map(str, c["sessions"]))] for c in rep])
                 if rep else "<p><b>Repeat locations:</b> none in more than one session.</p>")
        text += (f"<p style='color:{C['muted']}; font-family:\"IBM Plex Mono\"; font-size:7pt'>CIRCLES: INCIDENTS "
                 f"FIRST SEEN IN EACH {I.HOTSPOT_CELL_M:g} M CELL; RED HAS MEDIUM OR HIGH."
                 + (f" {far} FURTHER THAN {charts.SITE_MARGIN_M:g} M FROM THE SITE ARE DOTTED AT THE EDGE." if far else "")
                 + "</p>")
        self.a_hotspots.setText(text)

        ch = r.session_changes()
        self.a_sessions.setText(_rich_table(
            ["SESSION", "INCIDENTS", "HIGH", "MED", "CHANGE"],
            [[html.escape(x["session"].short), str(x["incidents"]), str(x["levels"]["HIGH"]),
              str(x["levels"]["MEDIUM"]), html.escape(x["text"])] for x in ch], ["24%", "12%", "8%", "8%", "48%"])
            if ch else "No sessions in this selection.")

        from collections import Counter
        labels = Counter(i.movement.label for i in r.incidents)
        text = "<p>" + html.escape(", ".join(f"{n} {lab}" for lab, n in labels.most_common()) or "none") + "</p>"
        text += _rich_table(["TERM", "MEANING"], [[f"<b>{html.escape(k)}</b>", html.escape(v)]
                                                  for k, v in I.THRESHOLDS], ["30%", "70%"])
        self.a_movement.setText(text)

    # ---------- selection and detail ----------

    def _row_selected(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        item = self.table.item(rows[0].row(), 0)
        self.selected_id = item.data(Qt.UserRole) if item else None
        self._show_detail()

    def select_incident(self, number: int) -> None:
        inc = next((i for i in self.report.incidents if i.number == number), None) if self.report else None
        if not inc:
            return
        self.selected_id = inc.id
        for row in range(self.table.rowCount()):
            if self.table.item(row, 0).data(Qt.UserRole) == inc.id:
                self.table.selectRow(row)
                self.scroll.ensureWidgetVisible(self.table, 0, 0)
                break
        self._show_detail()

    def _link(self, href: str) -> None:
        if href.startswith("inc:"):
            self.select_incident(int(href[4:]))

    def selected(self) -> I.Incident | None:
        if not self.report or not self.selected_id:
            return None
        return next((i for i in self.report.incidents if i.id == self.selected_id), None)

    def _show_detail(self) -> None:
        inc = self.selected()
        sig = None if inc is None else (inc.id, len(inc.alerts), len(inc.sightings), inc.review, inc.number)
        if sig == self._detail_sig:
            return
        self._detail_sig = sig
        while self.d_photos.count():
            w = self.d_photos.takeAt(0).widget()
            if w:
                w.deleteLater()
        self.d_open.setEnabled(inc is not None)
        if inc is None:
            self.d_title.setText("No incident selected")
            self.d_title.setStyleSheet(f"color:{C['muted']}")
            self.d_meta.setText("Click a row in the incident table.")
            self.d_movement.setText("")
            self.d_reasons.setText("")
            self.d_map.draw = None
            self.d_map.update()
            self.d_photos_title.setText("PHOTOS")
            return
        m = inc.movement
        self.d_title.setText(f"{'Simulated ' if inc.simulated else ''}Incident {inc.number}")
        self.d_title.setStyleSheet(f"color:{LEVEL_COLOURS.get(inc.level, C['text'])}")
        sess = next((s for s in self.dataset.sessions if s.number == inc.session), None)
        meta = [f"{inc.level}  \u00b7  {m.first_seen:%d %b %Y %H:%M:%S}\u2013{m.last_seen:%H:%M:%S}",
                html.escape(sess.label.upper() if sess else f"SESSION {inc.session}"),
                "TRACKER " + ", ".join(f"#{p}" for p in inc.persons) + "  \u00b7  NOT AN IDENTITY",
                f"REVIEW  \u00b7  {I.REVIEW_TEXT[inc.review].upper()}"]
        if inc.simulated and sess and sess.sim_reason:
            meta.append(f"SIMULATED  \u00b7  {html.escape(sess.sim_reason.upper())}")
        self.d_meta.setText("<br>".join(meta))
        segs = [[q.ne for q in seg] for seg in m.path]
        self.d_map.draw = (lambda p, rect, s=segs: charts.paint_site(
            p, rect, self.perimeter, self.zones, charts.DARK, paths=[s])) if segs else \
            (lambda p, rect: charts.paint_site(p, rect, self.perimeter, self.zones, charts.DARK))
        self.d_map.update()
        facts = [("First seen", f"{m.first_seen:%H:%M:%S}"), ("Last seen", f"{m.last_seen:%H:%M:%S}"),
                 ("Observed", I.fmt_duration(m.observed_s) + (f" of {I.fmt_duration(m.span_s)}" if m.gaps else "")),
                 ("Distance", "unknown" if m.distance_m is None else f"{m.distance_m:.0f} m, observed path only"),
                 ("Positions", str(len(m.points))),
                 ("Zones", ", ".join(m.zones_entered) or I.NO_ZONE),
                 ("Label", f"<b>{html.escape(m.label)}</b>"), ("Why", html.escape(m.why))]
        self.d_movement.setText(_rich_table(None, [[f"<span style='color:{C['muted']}'>{k}</span>", v]
                                                      for k, v in facts], ["28%", "72%"]))
        from .qt_app import format_reasons
        self.d_reasons.setText(format_reasons(inc.reasons))
        self.d_photos_title.setText(f"PHOTOS  \u00b7  {len(inc.photos) - inc.missing_photos} OF {len(inc.photos)}"
                                    + ("  \u00b7  SOME MISSING" if inc.missing_photos else ""))
        for a, path in inc.photos:
            box = QVBoxLayout()
            if path:
                pix = self._photos.get(path) or QPixmap(path)
                self._photos[path] = pix
                lab = QLabel()
                lab.setObjectName("photo")
                lab.setPixmap(pix.scaledToWidth(380, Qt.SmoothTransformation))
                lab.setToolTip(path)
                cap = f"{a.stamp[11:]}  \u00b7  {a.level}  \u00b7  {os.path.basename(path)}"
                colour = C["muted"]
            else:
                lab = None
                cap = ("PHOTO MISSING  \u00b7  " + a.snapshot) if a.snapshot else \
                    f"{a.stamp[11:]}  \u00b7  NO PHOTO LOGGED FOR THIS ALERT"
                colour = C["alert"] if a.snapshot else C["faint"]
            holder = QWidget()
            hl = QVBoxLayout(holder)
            hl.setContentsMargins(0, 0, 0, 0)
            hl.setSpacing(4)
            if lab:
                hl.addWidget(lab)
            c = _label(cap, mono(6.5, 400, 108), wrap=True)
            c.setStyleSheet(f"color:{colour}")
            hl.addWidget(c)
            self.d_photos.addWidget(holder)
            del box

    def _open_live(self) -> None:
        inc = self.selected()
        if inc:
            self.open_alert.emit(inc.alerts[-1].key)

    # ---------- export ----------

    def default_name(self, ext: str) -> str:
        return os.path.join(self.export_dir, f"kestrel_report_{datetime.now():%Y%m%d-%H%M}.{ext}")

    def export_to(self, kind: str, path: str) -> str:
        if self.report is None or self._dirty:
            self._rebuild()
        if kind == "csv":
            n = report_export.export_csv(self.report, path)
            return f"Saved {n} rows to {path}"
        report_export.export_pdf(self.report, path, self.perimeter, self.zones)
        return f"Saved the report ({len(self.report.incidents)} incidents) to {path}"

    def _export(self, kind: str) -> None:
        label = "PDF (*.pdf)" if kind == "pdf" else "CSV (*.csv)"
        path, _ = QFileDialog.getSaveFileName(self, f"Export {kind.upper()}", self.default_name(kind), label)
        if not path:
            return
        try:
            self.message.emit(self.export_to(kind, path))
        except OSError as e:
            self.message.emit(f"Could not save {path}: {e}")

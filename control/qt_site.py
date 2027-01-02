"""
The SITE page: build a site's fence from GPS pins, on a map.

It only edits a file on this computer. Like the rest of Kestrel Control it
sends nothing to the drone. Kestrel itself checks the site again before it
flies it (kestrel_core/gps_flight.py).

Every change is saved straight away, because the person may be walking from
corner to corner and close the laptop in between.
"""
from __future__ import annotations

import copy
import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDoubleSpinBox, QFileDialog, QFrame, QHBoxLayout,
                               QHeaderView, QInputDialog, QLabel, QLineEdit, QPushButton, QScrollArea, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from kestrel_core import boundary_files, gps_site

from .qt_pinmap import PinMap
from .qt_tiles import TileLayer
from .theme import COLOURS, mono, sans

NAME_COLUMN = 1


def distance_text(m: float) -> str:
    return f"{m:.0f} m" if m < 1000 else f"{m / 1000:.2f} km"


def area_text(m2: float) -> str:
    return f"{m2 / 1e4:.2f} ha" if m2 < 1e6 else f"{m2 / 1e6:.2f} km\u00b2"


def time_text(s: float) -> str:
    minutes = max(1, round(s / 60))
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d} min"


class SitePage(QWidget):
    changed = Signal()          # the pins changed (the map will listen to this)

    def __init__(self, folder: str | None, tile_source=None, cache_dir: str = "", parent=None):
        """folder: where sites are saved. None (the demo) saves nothing.
        tile_source: where satellite pictures come from. None: a plain map."""
        super().__init__(parent)
        self.folder = folder
        self.home = None            # the drone's take-off point, if known: where an empty map starts
        self.shape = gps_site.Shape()
        self.stops: list[str] = []      # what has to be fixed before it can be confirmed
        self._hold_view = False
        self._sure = False          # CONFIRM was pressed once; the next press is the real one
        self.site: gps_site.GpsSite | None = None
        self.path: str | None = None
        self._filling = False   # True while the table is being filled by us, not typed in
        self._build()
        self.tiles = TileLayer(self.map.scene(), tile_source, cache_dir, self) if tile_source else None
        if self.tiles:
            self.map.view_changed.connect(self.tiles.request_refresh)
            self.tiles.offline.connect(self._offline)
        self._set_style("satellite" if self.tiles else "dark")
        self._list_sites()
        if self.picker.count():
            self._open(self.picker.itemData(0))
        self._show()

    # ---------- building the page ----------

    def _build(self) -> None:
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(22)
        outer.addLayout(self._map_column(), 3)
        card = QFrame()
        card.setObjectName("card")
        outer.addWidget(card, 2)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(22, 20, 22, 20)
        lay.setSpacing(12)

        top = QHBoxLayout()
        title = QLabel("Site fence")
        title.setFont(sans(18, 300))
        top.addWidget(title)
        top.addStretch(1)
        self.picker = QComboBox()
        self.picker.setFont(mono(8.5))
        self.picker.setMinimumWidth(150)
        self.picker.activated.connect(lambda i: self._open(self.picker.itemData(i)))
        top.addWidget(self.picker)
        self.b_new = self._button("NEW SITE", self._new_site)
        top.addWidget(self.b_new)
        self.b_upload = self._button("UPLOAD FILE", self._choose_file)
        self.b_upload.setToolTip("KML, GPX, GeoJSON or CSV. It becomes a new site for you to check.")
        top.addWidget(self.b_upload)
        lay.addLayout(top)

        how = QLabel("Stand at a corner, copy your location from your phone's map and paste it here. "
                     "Or click the map. Go round the edge in order. Drag a pin to move it.")
        how.setObjectName("muted")
        how.setWordWrap(True)
        lay.addWidget(how)

        self.where = QLineEdit()
        self.where.setPlaceholderText("-20.1234, 30.5678   or a full Google Maps link")
        self.where.returnPressed.connect(self.add_pin)
        self.pin_name = QLineEdit()
        self.pin_name.setPlaceholderText("Name (optional), e.g. Gate 2")
        self.pin_name.returnPressed.connect(self.add_pin)
        lay.addWidget(self.where)
        row = QHBoxLayout()
        row.addWidget(self.pin_name, 1)
        self.b_add = self._button("ADD PIN", self.add_pin)
        row.addWidget(self.b_add)
        lay.addLayout(row)

        self.message = QLabel("")
        self.message.setWordWrap(True)
        lay.addWidget(self.message)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["PIN", "NAME", "LATITUDE", "LONGITUDE"])
        self.table.setFont(mono(9, 400, 104))
        self.table.horizontalHeader().setFont(mono(7.5, 500, 112))
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setStyleSheet(
            f"QTableWidget {{ background: {COLOURS['panel']}; border: 1px solid {COLOURS['border']}; }}"
            f"QTableWidget::item:selected {{ background: {COLOURS['border']}; color: {COLOURS['text']}; }}"
            f"QHeaderView::section {{ background: {COLOURS['panel']}; color: {COLOURS['muted']};"
            f" border: none; padding: 8px; }}")
        self.table.setToolTip("Double-click a name to change it")
        self.table.itemChanged.connect(self._renamed)
        self.table.itemSelectionChanged.connect(self._selected)
        lay.addWidget(self.table, 1)

        row = QHBoxLayout()
        self.b_up = self._button("MOVE UP", lambda: self._move(-1))
        self.b_down = self._button("MOVE DOWN", lambda: self._move(1))
        self.b_delete = self._button("DELETE PIN", self.delete_pin)
        for b in (self.b_up, self.b_down, self.b_delete):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)

        self.facts = QLabel("")
        self.facts.setWordWrap(True)
        self.warnings = QLabel("")
        self.warnings.setObjectName("muted")
        self.warnings.setWordWrap(True)
        # A box of fixed height that scrolls, so a long warning never pushes
        # the page about while someone is clicking on the map.
        inside = QWidget()
        box = QVBoxLayout(inside)
        box.setContentsMargins(0, 0, 8, 0)
        box.addWidget(self.facts)
        box.addWidget(self.warnings)
        box.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidget(inside)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFixedHeight(120)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        lay.addWidget(scroll)
        row = QHBoxLayout()
        gap = QLabel("Safety gap: fly this far inside the fence")
        gap.setObjectName("muted")
        row.addWidget(gap, 1)
        self.gap = QDoubleSpinBox()
        self.gap.setRange(*gps_site.GAP_RANGE_M)
        self.gap.setDecimals(0)
        self.gap.setSuffix(" m")
        self.gap.setValue(gps_site.GAP_M)
        self.gap.setKeyboardTracking(False)     # wait until they've finished typing
        self.gap.valueChanged.connect(self._gap_changed)
        row.addWidget(self.gap)
        lay.addLayout(row)
        row = QHBoxLayout()
        label = QLabel("How long one battery flies")
        label.setObjectName("muted")
        row.addWidget(label, 1)
        self.battery = QDoubleSpinBox()
        self.battery.setRange(*gps_site.BATTERY_RANGE_MIN)
        self.battery.setDecimals(0)
        self.battery.setSuffix(" min")
        self.battery.setValue(gps_site.BATTERY_MIN)
        self.battery.setKeyboardTracking(False)
        self.battery.valueChanged.connect(self._battery_changed)
        row.addWidget(self.battery)
        lay.addLayout(row)
        self.b_confirm = self._button("CONFIRM THIS FENCE", self.confirm)
        lay.addWidget(self.b_confirm)
        self.status = QLabel("")
        self.status.setFont(mono(8, 500, 110))
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)

    def _map_column(self) -> QVBoxLayout:
        col = QVBoxLayout()
        col.setSpacing(14)
        row = QHBoxLayout()
        self.b_satellite = self._button("SATELLITE", lambda: self._set_style("satellite"), "seg")
        self.b_dark = self._button("DARK", lambda: self._set_style("dark"), "seg")
        self.b_click = self._button("CLICK MAP TO ADD PINS", lambda: None, "seg")
        for b in (self.b_satellite, self.b_dark, self.b_click):
            b.setCheckable(True)
        self.b_click.setChecked(True)
        self.b_click.toggled.connect(lambda on: setattr(self.map, "adding", on))
        self.b_fit = self._button("SHOW WHOLE SITE", lambda: self.map.fit(), "seg")
        row.addWidget(self.b_satellite)
        row.addWidget(self.b_dark)
        row.addStretch(1)
        row.addWidget(self.b_click)
        row.addWidget(self.b_fit)
        col.addLayout(row)
        self.map = PinMap()
        self.map.clicked_at.connect(self._map_clicked)
        self.map.pin_dropped.connect(self._pin_dropped)
        self.map.pin_picked.connect(lambda i: self.table.setCurrentCell(i, 0))
        col.addWidget(self.map, 1)
        key = QLabel("Solid line: the fence.   Dashed line: where the drone flies.   "
                     "Phone GPS can be several metres out, so no pin is exact.")
        key.setObjectName("muted")
        key.setWordWrap(True)
        col.addWidget(key)
        return col

    def _button(self, text: str, on_click, look: str = "") -> QPushButton:
        b = QPushButton(text)
        b.setObjectName(look)
        b.setFont(mono(8, 500, 112))
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(lambda _=False: on_click())
        return b

    # ---------- the map ----------

    def set_home(self, home) -> None:
        """Where the drone takes off, for an empty map to start at."""
        self.home = home
        if not (self.site and self.site.pins):
            self._show_map(fit=True)
        self._show_facts()          # it can now say if the drone is far away

    def _set_style(self, name: str) -> None:
        if not self.tiles:
            name = "dark"
        self.b_satellite.setChecked(name == "satellite")
        self.b_dark.setChecked(name == "dark")
        self.b_satellite.setEnabled(self.tiles is not None)
        self.map.set_style(name, self.tiles.source.credit if self.tiles else "")
        self._ask_for_tiles()

    def _ask_for_tiles(self) -> None:
        # Only while this page is on screen: every picture asked for tells
        # the picture server which place is being looked at.
        if self.tiles:
            self.tiles.set_enabled(self.map.style_name == "satellite" and self.isVisible(), self.map)

    def showEvent(self, event):
        super().showEvent(event)
        self._ask_for_tiles()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._ask_for_tiles()

    def _offline(self, why: str) -> None:
        self._set_style("dark")
        self._say(f"Can't reach the satellite pictures ({why}). Showing the plain map.", bad=True)

    def _map_clicked(self, lat: float, lon: float) -> None:
        self._hold_view = True      # they're looking at the spot already: don't jump away
        self._add(gps_site.Location(lat, lon), "")
        self._hold_view = False

    def _pin_dropped(self, index: int, lat: float, lon: float) -> None:
        new = self._copy()
        try:
            new.place(index, lat, lon)
        except ValueError as e:
            self._say(str(e), bad=True)
            self._show(index)
            return
        self._keep(new, self.path, f"Pin {index + 1} moved.", select=index)

    def _show_map(self, fit: bool = False) -> None:
        pins = self.site.pins if self.site else []
        start = (pins[0].lat, pins[0].lon) if pins else self.home
        fit = fit and not self._hold_view
        if self.map.origin is None or fit:
            self.map.set_origin(start)
            if self.tiles:
                self.tiles.set_home(start)
        self.map.show_pins([(p.lat, p.lon, p.name) for p in pins], self.shape.routes, self.table.currentRow())
        if fit:
            self.map.fit()

    # ---------- choosing a site ----------

    def _list_sites(self) -> None:
        self.picker.clear()
        for path in gps_site.saved_sites(self.folder) if self.folder else []:
            self.picker.addItem(os.path.splitext(os.path.basename(path))[0].replace("_", " "), path)
        self.picker.setCurrentIndex(self.picker.findData(self.path))
        self.picker.setEnabled(self.picker.count() > 0)

    def _open(self, path: str) -> None:
        try:
            site = gps_site.load(path)
        except ValueError as e:
            # Keep the site that was open, and never save over the damaged file.
            self._list_sites()
            self._say(str(e), bad=True)
            return
        self.site, self.path = site, path
        self._list_sites()
        self._say("")
        self._show(fit=True)
        self.changed.emit()

    def _new_site(self) -> None:
        name, ok = QInputDialog.getText(self, "New site", "What is the site called?")
        if ok:
            self.start_site(name)

    def start_site(self, name: str) -> bool:
        try:
            path = gps_site.site_path(self.folder or "", name)
        except ValueError as e:
            self._say(str(e), bad=True)
            return False
        if self.folder and os.path.exists(path):
            self._say("There is already a site with that name. Pick it from the list, or use another name.", bad=True)
            return False
        return self._keep(gps_site.GpsSite(name.strip()), path, f"New site: {name.strip()}. Add its first corner.")

    # ---------- a boundary file ----------

    def _choose_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Upload a boundary file", "", "Boundary files (*.kml *.kmz *.gpx *.geojson *.json *.csv)")
        if path:
            self.upload(path)

    def _pick(self, title: str, question: str, options: list[str]) -> int | None:
        """Ask the person to choose. Starts on a blank line, so pressing Enter
        by habit never picks one for them."""
        blank = "Choose..."
        text, ok = QInputDialog.getItem(self, title, question, [blank] + options, 0, False)
        return options.index(text) if ok and text != blank else None

    def _ask_text(self, title: str, question: str) -> str | None:
        text, ok = QInputDialog.getText(self, title, question)
        return text if ok else None

    def upload(self, path: str) -> bool:
        """A file becomes a NEW site, never confirmed, so it can't change one
        that is already in use."""
        try:
            site = self._read_file(path)
        except ValueError as e:
            self._say(str(e), bad=True)
            return False
        if site is None:
            self._say("Nothing was uploaded.")
            return False
        saved = self._keep(site, gps_site.site_path(self.folder or "", site.name), "")
        if saved:
            self._say(f"{len(site.pins)} pins from {os.path.basename(path)}. Is every corner in the right place on "
                      "the map? If the whole shape is shifted, the map system is wrong: upload it again.")
        return saved

    def _read_file(self, path: str) -> gps_site.GpsSite | None:
        """None: the person backed out of a question."""
        b = boundary_files.read(path)
        outline = b.outlines[0]
        if len(b.outlines) > 1:
            i = self._pick("Which shape?", "This file has more than one shape. Which is the fence?",
                           [f"{n}. {o.name or 'no name'} ({len(o.points)} points)" for n, o in enumerate(b.outlines, 1)])
            if i is None:
                return None
            outline = b.outlines[i]
        system = b.system or self._ask_system()
        if system is None:
            return None
        ways = boundary_files.methods(system, outline)
        way = ways[0]
        if len(ways) > 1:
            i = self._pick("How to convert it", f"There are {len(ways)} ways to convert {boundary_files.system_name(system)} "
                           "to GPS, and they differ by many metres.\nAsk the surveyor if you're not sure.",
                           [f"{n}. {w}" for n, w in enumerate(ways, 1)])
            if i is None:
                return None
            way = ways[i]
        name = self._ask_text("New site", "What is the site called?")
        if name is None:
            return None
        if self.folder and os.path.exists(gps_site.site_path(self.folder, name)):
            raise ValueError("There is already a site with that name. Upload it again with another name.")
        return boundary_files.to_site(b, outline, system, way, name.strip())

    def _ask_system(self) -> str | None:
        names = list(boundary_files.SYSTEMS)
        i = self._pick("Which map system?", "The file doesn't say which map system its numbers are in.\n"
                       "The wrong one puts the fence hundreds of metres out. If you don't know, press\n"
                       "Cancel and ask whoever made the file.", names)
        if i is None:
            return None
        if boundary_files.SYSTEMS[names[i]]:
            return boundary_files.SYSTEMS[names[i]]
        if "UTM" in names[i]:
            zone = self._ask_text("UTM zone", "Which UTM zone? The number, then N or S for the half of the world, "
                                              "for example 36S")
            return None if zone is None else boundary_files.utm("Arc" in names[i], zone)
        code = self._ask_text("EPSG number", "Its EPSG number, for example 32736")
        if code is None:
            return None
        if not code.strip().isdigit():
            raise ValueError("An EPSG number is only digits, for example 32736.")
        return f"EPSG:{int(code)}"

    # ---------- changing pins ----------

    def add_pin(self) -> None:
        try:
            loc = gps_site.parse_location(self.where.text())
        except ValueError as e:
            self._say(str(e), bad=True)         # what they typed stays, ready to fix
            return
        if self._add(loc, self.pin_name.text()):
            self.where.clear()
            self.pin_name.clear()
            self.where.setFocus()
            self.map.keep_in_view(loc.lat, loc.lon)

    def _add(self, loc: gps_site.Location, name: str) -> bool:
        if self.site is None and not self.start_site("My site"):
            return False
        new = self._copy()
        try:
            new.add(loc, name)
        except ValueError as e:
            self._say(str(e), bad=True)
            return False
        said = f"Pin {len(new.pins)} added at {loc.lat:.6f}, {loc.lon:.6f}."
        return self._keep(new, self.path, f"{said} {loc.note}".strip(), select=len(new.pins) - 1)

    def delete_pin(self) -> None:
        i = self.table.currentRow()
        if self.site is None or not 0 <= i < len(self.site.pins):
            return
        new = self._copy()
        pin = new.remove(i)
        if self._keep(new, self.path, f"Pin {i + 1} deleted. Its location is back in the box: "
                                      "press ADD PIN to undo (it goes to the end of the list).",
                      select=min(i, len(new.pins) - 1)):
            self.where.setText(f"{pin.lat:.7f}, {pin.lon:.7f}")
            self.pin_name.setText(pin.name)

    def _move(self, by: int) -> None:
        if self.site is None:
            return
        new = self._copy()
        to = new.move(self.table.currentRow(), by)
        self._keep(new, self.path, "", select=to)

    def _renamed(self, item: QTableWidgetItem) -> None:
        if self._filling or item.column() != NAME_COLUMN:
            return
        new = self._copy()
        new.pins[item.row()].name = item.text().strip()
        self._keep(new, self.path, "", select=item.row())

    def _gap_changed(self, metres: float) -> None:
        if self._filling or self.site is None:
            return
        new = self._copy()
        new.set_gap(metres)
        self._keep(new, self.path, "", select=self.table.currentRow())

    def _battery_changed(self, minutes: float) -> None:
        if self._filling or self.site is None:
            return
        new = self._copy()
        new.set_battery(minutes)
        self._keep(new, self.path, "", select=self.table.currentRow())

    def confirm(self) -> None:
        """Two presses: the first shows the whole fence, the second agrees to
        it, so nobody confirms a shape that was off the screen."""
        if self.site is None or self.stops:
            return
        if not self._sure:
            self._sure = True
            self.map.fit()
            self.b_confirm.setText("YES, THIS IS THE FENCE")
            self._say("Look at the whole shape on the map. Is every corner in the right place?\n\n"
                      + gps_site.HEIGHT_WARNING)
            return
        new = self._copy()
        new.confirm()
        if self._keep(new, self.path, "Fence confirmed. Changing its shape will need confirming again."):
            self.b_click.setChecked(False)      # so a stray click can't add a pin to it

    def _copy(self) -> gps_site.GpsSite:
        return copy.deepcopy(self.site)

    def _keep(self, site: gps_site.GpsSite, path: str, said: str, select: int = -1) -> bool:
        """Save first, then show. If saving fails the screen stays as it was,
        so it never shows pins that aren't in the file."""
        if self.folder:
            try:
                gps_site.save(site, path)
            except OSError as e:
                self._say(f"Not saved: {e}", bad=True)
                self._show()
                return False
        if self.site and self.site.confirmed and not site.confirmed and path == self.path:
            said = f"{said} The fence changed, so it needs confirming again.".strip()
        first = not (self.site and self.site.pins) or path != self.path
        self.site, self.path = site, path
        self._list_sites()
        self._show(select, fit=first)
        self._say(said)
        self.changed.emit()
        return True

    # ---------- showing ----------

    def _say(self, text: str, bad: bool = False) -> None:
        self.message.setText(text)
        self.message.setStyleSheet(f"color: {COLOURS['alert'] if bad else COLOURS['text']};")

    def _show(self, select: int = -1, fit: bool = False) -> None:
        self._sure = False
        self.shape = gps_site.measure(self.site) if self.site else gps_site.Shape("No site yet.")
        pins = self.site.pins if self.site else []
        self._filling = True
        self.table.setRowCount(len(pins))
        for row, p in enumerate(pins):
            for col, text in enumerate((str(row + 1), p.name, f"{p.lat:.6f}", f"{p.lon:.6f}")):
                item = QTableWidgetItem(text)
                if col != NAME_COLUMN:
                    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                self.table.setItem(row, col, item)
        self.table.clearSelection()
        self.table.setCurrentCell(select, 0) if 0 <= select < len(pins) else self.table.setCurrentCell(-1, -1)
        self.gap.setValue(self.site.gap_m if self.site else gps_site.GAP_M)
        self.battery.setValue(self.site.battery_min if self.site else gps_site.BATTERY_MIN)
        self._filling = False
        self._show_facts()
        self._show_map(fit)
        where = "not saved (demo)" if not self.folder else "saved on this computer only"
        flown = f'TO FLY IT: kestrel.py --site "{self.site.name}"' if self.site and self.site.confirmed \
            else "CAN'T BE FLOWN UNTIL CONFIRMED"
        state = "CONFIRMED" if self.site and self.site.confirmed else "NOT CONFIRMED"
        self.status.setText(f"{len(pins)} PIN{'' if len(pins) == 1 else 'S'}  \u00b7  {where.upper()}  \u00b7  "
                            f"{state}  \u00b7  {flown}" if self.site else "NO SITE YET")
        self._show_buttons()

    def _show_facts(self) -> None:
        s = self.shape
        self.stops, warns = gps_site.check(self.site, drone=self.home) if self.site else ([], [])
        # The height warning comes with CONFIRM, when it will be read.
        self.warnings.setText("\n".join(f"\u2022 {w}" for w in warns if w != gps_site.HEIGHT_WARNING))
        self.warnings.setVisible(bool(self.warnings.text()))
        lines = []
        # With a misplaced pin the length is thousands of km: leave it out.
        if s.length_m and (s.problem or not self.stops):
            lines.append(f"Fence {distance_text(s.length_m)}" + (f"   \u00b7   Area {area_text(s.area_m2)}"
                                                                 if s.area_m2 else ""))
        if self.stops:
            lines += self.stops
        elif s.routes:
            lines.append(f"One patrol: about {time_text(s.patrol_s)} ({distance_text(s.route_m)} at "
                         f"{gps_site.SPEED_MPS:g} m/s, stopping to look round at each corner)")
        self.facts.setText("\n".join(lines))
        crossed = self.site is not None and len(self.site.pins) >= 2 and self.stops and "at least 3" not in self.stops[0]
        self.facts.setStyleSheet(f"color: {COLOURS['alert'] if crossed else COLOURS['text']};")

    def _selected(self) -> None:
        self._show_buttons()
        if not self._filling:
            self.map.select(self.table.currentRow())

    def _show_buttons(self) -> None:
        row, last = self.table.currentRow(), self.table.rowCount() - 1
        self.b_up.setEnabled(row > 0)
        self.b_down.setEnabled(0 <= row < last)
        self.b_delete.setEnabled(row >= 0)
        done = self.site is not None and self.site.confirmed
        self.b_confirm.setEnabled(self.site is not None and not self.stops and not done)
        self.b_confirm.setText("FENCE CONFIRMED" if done else
                               "YES, THIS IS THE FENCE" if self._sure else "CONFIRM THIS FENCE")

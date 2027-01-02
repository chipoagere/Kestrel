"""
The SITE page: build a site's fence from GPS pins.

It only edits a file on this computer. Like the rest of Kestrel Control it
sends nothing to the drone, and nothing flies these pins yet.

Every change is saved straight away, because the person may be walking from
corner to corner and close the laptop in between.
"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QHBoxLayout, QHeaderView,
                               QInputDialog, QLabel, QLineEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from kestrel_core import gps_site

from .theme import COLOURS, mono, sans

NAME_COLUMN = 1


class SitePage(QWidget):
    changed = Signal()          # the pins changed (the map will listen to this)

    def __init__(self, folder: str | None, parent=None):
        """folder: where sites are saved. None (the demo) saves nothing."""
        super().__init__(parent)
        self.folder = folder
        self.site: gps_site.GpsSite | None = None
        self.path: str | None = None
        self._filling = False   # True while the table is being filled by us, not typed in
        self._build()
        self._list_sites()
        if self.picker.count():
            self._open(self.picker.itemData(0))
        self._show()

    # ---------- building the page ----------

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame()
        card.setObjectName("card")
        outer.addWidget(card)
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
        self.picker.setMinimumWidth(220)
        self.picker.activated.connect(lambda i: self._open(self.picker.itemData(i)))
        top.addWidget(self.picker)
        self.b_new = self._button("NEW SITE", self._new_site)
        top.addWidget(self.b_new)
        lay.addLayout(top)

        how = QLabel("Stand at a corner, copy your location from your phone's map and paste it here. "
                     "Then walk to the next corner. Go round the edge in order.")
        how.setObjectName("muted")
        how.setWordWrap(True)
        lay.addWidget(how)

        row = QHBoxLayout()
        self.where = QLineEdit()
        self.where.setPlaceholderText("Location:  -20.1234, 30.5678   or   20\u00b07'24\"S 30\u00b034'4\"E   "
                                      "or a full Google Maps link")
        self.where.returnPressed.connect(self.add_pin)
        self.pin_name = QLineEdit()
        self.pin_name.setPlaceholderText("Name (optional), e.g. Gate 2")
        self.pin_name.returnPressed.connect(self.add_pin)
        row.addWidget(self.where, 3)
        row.addWidget(self.pin_name, 1)
        self.b_add = self._button("ADD PIN", self.add_pin)
        row.addWidget(self.b_add)
        lay.addLayout(row)

        self.message = QLabel("")
        self.message.setWordWrap(True)
        lay.addWidget(self.message)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["PIN", "NAME (double-click to change)", "LATITUDE", "LONGITUDE"])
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
        self.table.itemChanged.connect(self._renamed)
        self.table.itemSelectionChanged.connect(self._show_buttons)
        lay.addWidget(self.table, 1)

        row = QHBoxLayout()
        self.b_up = self._button("MOVE UP", lambda: self._move(-1))
        self.b_down = self._button("MOVE DOWN", lambda: self._move(1))
        self.b_delete = self._button("DELETE PIN", self.delete_pin)
        for b in (self.b_up, self.b_down, self.b_delete):
            row.addWidget(b)
        row.addStretch(1)
        self.status = QLabel("")
        self.status.setFont(mono(8, 500, 110))
        self.status.setObjectName("muted")
        row.addWidget(self.status)
        lay.addLayout(row)

    def _button(self, text: str, on_click) -> QPushButton:
        b = QPushButton(text)
        b.setFont(mono(8, 500, 112))
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(lambda _=False: on_click())
        return b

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
        self._show()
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

    # ---------- changing pins ----------

    def add_pin(self) -> None:
        try:
            loc = gps_site.parse_location(self.where.text())
            if self.site is None and not self.start_site("My site"):
                return
            new = self._copy()
            new.add(loc, self.pin_name.text())
        except ValueError as e:
            self._say(str(e), bad=True)         # what they typed stays, ready to fix
            return
        said = f"Pin {len(new.pins)} added at {loc.lat:.6f}, {loc.lon:.6f}."
        if self._keep(new, self.path, f"{said} {loc.note}".strip(), select=len(new.pins) - 1):
            self.where.clear()
            self.pin_name.clear()
            self.where.setFocus()

    def delete_pin(self) -> None:
        i = self.table.currentRow()
        if self.site is None or not 0 <= i < len(self.site.pins):
            return
        new = self._copy()
        pin = new.pins.pop(i)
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

    def _copy(self) -> gps_site.GpsSite:
        return gps_site.GpsSite(self.site.name, [gps_site.Pin(p.lat, p.lon, p.name) for p in self.site.pins])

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
        self.site, self.path = site, path
        self._list_sites()
        self._show(select)
        self._say(said)
        self.changed.emit()
        return True

    # ---------- showing ----------

    def _say(self, text: str, bad: bool = False) -> None:
        self.message.setText(text)
        self.message.setStyleSheet(f"color: {COLOURS['alert'] if bad else COLOURS['text']};")

    def _show(self, select: int = -1) -> None:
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
        self._filling = False
        where = "not saved (demo)" if not self.folder else "saved on this computer only"
        self.status.setText(f"{len(pins)} PIN{'' if len(pins) == 1 else 'S'}  \u00b7  {where.upper()}  \u00b7  "
                            "NOT CONFIRMED, CAN'T BE FLOWN YET" if self.site else "NO SITE YET")
        self._show_buttons()

    def _show_buttons(self) -> None:
        row, last = self.table.currentRow(), self.table.rowCount() - 1
        self.b_up.setEnabled(row > 0)
        self.b_down.setEnabled(0 <= row < last)
        self.b_delete.setEnabled(row >= 0)

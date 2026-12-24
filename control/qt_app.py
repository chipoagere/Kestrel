"""Kestrel Control main window.

Watch only: this window has no control that sends anything to the drone.
The Connect button only starts or stops *listening* on an address.
"""
from __future__ import annotations

import os
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow, QPushButton, QSizePolicy,
                               QSplitter, QVBoxLayout, QWidget)

from kestrel_core.config import Config, ConfigError, load

from .alerts_log import Alert, LogTail, resolve_snapshot
from .demo import DemoAlerts, DemoDrone
from .link import DEFAULT_ADDRESS, WatchLink, link_health
from .qt_map import SiteMap
from .reviews import Reviews
from .theme import COLOURS, LEVEL_COLOURS

ICON_PATH = os.path.join(os.path.dirname(__file__), "assets", "kestrel.svg")
VERDICT_TEXT = {"real": "REAL THREAT", "false": "FALSE ALARM", None: "NOT REVIEWED"}


def _readout(caption: str) -> tuple[QWidget, QLabel]:
    box = QWidget()
    box.setStyleSheet("background: transparent;")
    lay = QVBoxLayout(box)
    lay.setContentsMargins(14, 0, 14, 0)
    lay.setSpacing(0)
    cap = QLabel(caption)
    cap.setObjectName("cap")
    val = QLabel("--")
    val.setObjectName("val")
    lay.addWidget(cap)
    lay.addWidget(val)
    return box, val


def _vline() -> QFrame:
    f = QFrame()
    f.setFixedWidth(1)
    f.setStyleSheet(f"background: {COLOURS['border']};")
    return f


def _set_colour(label: QLabel, colour: str) -> None:
    label.setStyleSheet(f"color: {colour}; background: transparent;")


class MainWindow(QMainWindow):
    def __init__(self, *, demo: bool, address: str = DEFAULT_ADDRESS,
                 config_path: str, log_path: str, snapshot_dir: str, reviews_path: str):
        super().__init__()
        self.demo = demo
        self.log_dir = os.path.dirname(os.path.abspath(log_path))
        self.snapshot_dir = snapshot_dir
        self.alerts: dict[str, Alert] = {}
        self.link: WatchLink | None = None
        self.reviews = Reviews(None if demo else reviews_path)
        self.tail = None if demo else LogTail(log_path)
        self._t0 = time.monotonic()

        self.setWindowTitle("Kestrel Control" + ("  [SIMULATED DEMO]" if demo else ""))
        if os.path.exists(ICON_PATH):
            self.setWindowIcon(QIcon(ICON_PATH))
        self.resize(1440, 880)

        cfg, cfg_note = self._load_config(config_path)
        self.cfg = cfg

        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        if demo:
            outer.addWidget(self._sim_banner())
        outer.addWidget(self._top_bar(address))

        split = QSplitter(Qt.Horizontal)
        split.setHandleWidth(1)
        self.map = SiteMap()
        self.map.alert_clicked.connect(self._select_key)
        split.addWidget(self.map)
        split.addWidget(self._side_panel())
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 1)
        split.setSizes([1020, 420])
        outer.addWidget(split, 1)
        self.setCentralWidget(root)

        self.map.set_site(cfg.perimeter, cfg.zones)
        self.statusBar().showMessage(cfg_note)

        if demo:
            self.demo_drone = DemoDrone(cfg.perimeter, cfg.patrol_altitude_m)
            self.demo_alerts = DemoAlerts(cfg.perimeter)
        else:
            self._start_link()
            self._poll_log()
            if self.list.count():
                self.list.setCurrentRow(0)   # open on the newest alert

        self._tel_timer = QTimer(self, interval=200, timeout=self._tick)
        self._tel_timer.start()
        self._log_timer = QTimer(self, interval=1000, timeout=self._poll_log)
        if not demo:
            self._log_timer.start()
        self._update_counts()

    # ---------- building the window ----------

    def _load_config(self, path: str) -> tuple[Config, str]:
        try:
            return load(path), f"Site: {path}"
        except FileNotFoundError:
            return Config(), f"No {path}; showing the default perimeter"
        except (ConfigError, ValueError, OSError) as e:
            return Config(), f"Could not read {path} ({e}); showing the default perimeter"

    def _sim_banner(self) -> QFrame:
        f = QFrame()
        f.setObjectName("simbanner")
        lay = QHBoxLayout(f)
        lay.setContentsMargins(0, 4, 0, 4)
        t = QLabel("SIMULATED DEMO  \u2014  NOT A REAL DRONE  \u2014  NO REAL ALERTS")
        t.setObjectName("simtext")
        t.setAlignment(Qt.AlignCenter)
        lay.addWidget(t)
        return f

    def _top_bar(self, address: str) -> QFrame:
        bar = QFrame()
        bar.setObjectName("topbar")
        bar.setFixedHeight(64)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(16, 6, 16, 6)
        lay.setSpacing(0)

        brand = QLabel("KESTREL CONTROL")
        brand.setObjectName("brand")
        lay.addWidget(brand)
        lay.addSpacing(12)
        badge = QLabel("SIMULATED" if self.demo else "WATCH ONLY")
        badge.setObjectName("badge")
        if self.demo:
            badge.setStyleSheet(f"color: {COLOURS['sim']}; border-color: {COLOURS['sim']};")
        badge.setToolTip("Kestrel Control never sends flight commands.")
        lay.addWidget(badge)
        lay.addSpacing(18)
        lay.addWidget(_vline())

        box, self.v_link = _readout("LINK")
        self.v_link.setMinimumWidth(180)
        lay.addWidget(box)
        lay.addWidget(_vline())
        box, self.v_mode = _readout("MODE")
        self.v_mode.setMinimumWidth(150)
        lay.addWidget(box)
        lay.addWidget(_vline())
        box, self.v_alt = _readout("ALTITUDE")
        self.v_alt.setMinimumWidth(90)
        lay.addWidget(box)
        lay.addWidget(_vline())
        box, self.v_batt = _readout("BATTERY")
        self.v_batt.setMinimumWidth(80)
        lay.addWidget(box)
        lay.addWidget(_vline())
        lay.addStretch(1)

        cap = QLabel("MAVLINK")
        cap.setObjectName("cap")
        lay.addWidget(cap)
        lay.addSpacing(8)
        self.address = QLineEdit("simulated" if self.demo else address)
        self.address.setFixedWidth(210)
        self.address.setToolTip("Any MAVLink address, e.g. tcp:127.0.0.1:5763, udp:0.0.0.0:14550")
        self.address.returnPressed.connect(self._reconnect)
        lay.addWidget(self.address)
        lay.addSpacing(6)
        self.btn_connect = QPushButton("Listen")
        self.btn_connect.setToolTip("Start or stop listening. Nothing is sent to the drone.")
        self.btn_connect.clicked.connect(self._toggle_link)
        lay.addWidget(self.btn_connect)
        if self.demo:
            self.address.setEnabled(False)
            self.btn_connect.setEnabled(False)
        return bar

    def _side_panel(self) -> QFrame:
        side = QFrame()
        side.setObjectName("side")
        side.setMinimumWidth(360)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        head = QHBoxLayout()
        t = QLabel("ALERTS")
        t.setObjectName("section")
        head.addWidget(t)
        head.addStretch(1)
        self.counts = QLabel("")
        self.counts.setObjectName("cap")
        head.addWidget(self.counts)
        lay.addLayout(head)

        self.list = QListWidget()
        self.list.setMaximumHeight(230)
        self.list.currentItemChanged.connect(self._on_list_change)
        lay.addWidget(self.list)

        self.d_level = QLabel("No alert selected")
        self.d_level.setStyleSheet("font-size: 16pt; font-weight: bold; background: transparent;")
        lay.addWidget(self.d_level)
        self.d_meta = QLabel("")
        self.d_meta.setObjectName("cap")
        self.d_meta.setWordWrap(True)
        lay.addWidget(self.d_meta)

        self.photo = QLabel("No photo")
        self.photo.setObjectName("photo")
        self.photo.setAlignment(Qt.AlignCenter)
        self.photo.setMinimumHeight(180)
        self.photo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        lay.addWidget(self.photo, 1)

        t = QLabel("REASONS")
        t.setObjectName("section")
        lay.addWidget(t)
        self.d_reasons = QLabel("")
        self.d_reasons.setWordWrap(True)
        self.d_reasons.setTextFormat(Qt.RichText)
        self.d_reasons.setStyleSheet("background: transparent;")
        lay.addWidget(self.d_reasons)

        self.d_verdict = QLabel("")
        self.d_verdict.setObjectName("cap")
        lay.addWidget(self.d_verdict)
        row = QHBoxLayout()
        self.btn_real = QPushButton("Real threat")
        self.btn_real.setObjectName("real")
        self.btn_false = QPushButton("False alarm")
        self.btn_false.setObjectName("false")
        for b, v in ((self.btn_real, "real"), (self.btn_false, "false")):
            b.setCheckable(True)
            b.setEnabled(False)
            b.setMinimumHeight(38)
            b.clicked.connect(lambda _=False, v=v: self._review(v))
            row.addWidget(b)
        lay.addLayout(row)
        note = QLabel("Your answer is saved for later review. It does not command the drone.")
        note.setObjectName("cap")
        note.setWordWrap(True)
        lay.addWidget(note)
        return side

    # ---------- link ----------

    def _start_link(self) -> None:
        self.link = WatchLink(self.address.text().strip() or DEFAULT_ADDRESS)
        self.link.start()
        self.btn_connect.setText("Stop")
        self.address.setEnabled(False)
        self.map.trail.clear()

    def _stop_link(self) -> None:
        if self.link:
            self.link.stop()
            self.link = None
        self.btn_connect.setText("Listen")
        self.address.setEnabled(True)

    def _toggle_link(self) -> None:
        if self.link:
            self._stop_link()
        else:
            self._start_link()

    def _reconnect(self) -> None:
        self._stop_link()
        self._start_link()

    # ---------- periodic updates ----------

    def _tick(self) -> None:
        now = time.monotonic()
        if self.demo:
            t = now - self._t0
            tel = self.demo_drone.at(t)
            self._show_link("SIMULATED", COLOURS["sim"])
            for a in self.demo_alerts.due(t):
                self._add_alert(a)
        elif self.link:
            tel = self.link.telemetry()
            health = link_health(now, tel.t_heartbeat)
            colour = {"ok": COLOURS["ok"], "stale": COLOURS["warn"], "lost": COLOURS["bad"]}[health]
            text = {"ok": "\u25cf CONNECTED", "stale": "\u25cf STALE", "lost": "\u25cf NO LINK"}[health]
            self._show_link(text, colour, self.link.status)
            while self.link.messages:
                self.statusBar().showMessage("Autopilot: " + self.link.messages.popleft(), 15000)
            if health == "lost":
                self._blank_readouts()
                self.map.update_drone(0, 0, 0, visible=False)
                return
        else:
            self._show_link("\u25cf OFF", COLOURS["muted"], "not listening")
            self._blank_readouts()
            return

        mode = tel.mode or "--"
        self.v_mode.setText(f"{mode}{'  ARMED' if tel.armed else ''}")
        _set_colour(self.v_mode, COLOURS["warn"] if tel.armed else COLOURS["text"])
        self.v_alt.setText(f"{tel.alt:5.1f} m")
        if tel.battery_pct is None:
            self.v_batt.setText("--")
            _set_colour(self.v_batt, COLOURS["muted"])
        else:
            pct = tel.battery_pct
            self.v_batt.setText(f"{pct:.0f}%")
            low = self.cfg.battery_return_pct
            _set_colour(self.v_batt, COLOURS["bad"] if pct <= low else
                        COLOURS["warn"] if pct <= low + 15 else COLOURS["ok"])
        has_pos = self.demo or tel.t_position > 0
        self.map.update_drone(tel.north, tel.east, tel.heading_deg, visible=has_pos)

    def _show_link(self, text: str, colour: str, tip: str = "") -> None:
        self.v_link.setText(text)
        _set_colour(self.v_link, colour)
        self.v_link.setToolTip(tip)

    def _blank_readouts(self) -> None:
        for v in (self.v_mode, self.v_alt, self.v_batt):
            v.setText("--")
            _set_colour(v, COLOURS["muted"])

    def _poll_log(self) -> None:
        if not self.tail:
            return
        alerts, warnings = self.tail.read_new()
        for a in alerts:
            self._add_alert(a)
        if warnings:
            w = warnings[-1]
            self.statusBar().showMessage(f"Kestrel {w.stamp}: {w.text}", 15000)

    # ---------- alerts ----------

    def _add_alert(self, a: Alert) -> None:
        if a.key in self.alerts:
            return
        self.alerts[a.key] = a
        item = QListWidgetItem()
        item.setData(Qt.UserRole, a.key)
        self._style_item(item, a)
        self.list.insertItem(0, item)             # newest first
        self.map.add_alert(a.key, a.level, a.north_east)
        if self.list.currentItem() is None:
            self.list.setCurrentItem(item)
        self._update_counts()

    def _style_item(self, item: QListWidgetItem, a: Alert) -> None:
        verdict = self.reviews.get(a.key)
        mark = {"real": "  \u2716 REAL", "false": "  \u2714 FALSE", None: "  \u2022 NEW"}[verdict]
        sim = "SIM  " if a.simulated else ""
        item.setText(f"{sim}{a.level:<6}  #{a.person:<3}  {a.stamp[5:]}{mark}")
        item.setForeground(QColor(LEVEL_COLOURS.get(a.level, COLOURS["text"])
                                  if verdict is None else COLOURS["muted"]))

    def _on_list_change(self, current, _previous) -> None:
        key = current.data(Qt.UserRole) if current else None
        self._show_alert(key)

    def _select_key(self, key: str) -> None:
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole) == key:
                self.list.setCurrentRow(i)
                return

    def _show_alert(self, key: str | None) -> None:
        self.map.select_alert(key)
        a = self.alerts.get(key) if key else None
        enabled = a is not None
        self.btn_real.setEnabled(enabled)
        self.btn_false.setEnabled(enabled)
        if not a:
            self.d_level.setText("No alert selected")
            self.d_meta.setText("")
            self.d_reasons.setText("")
            self.photo.setPixmap(QPixmap())
            self.photo.setText("No photo")
            self.d_verdict.setText("")
            return
        colour = LEVEL_COLOURS.get(a.level, COLOURS["text"])
        prefix = "SIMULATED \u2014 " if a.simulated else ""
        self.d_level.setText(f"{prefix}{a.level}")
        self.d_level.setStyleSheet(f"font-size: 16pt; font-weight: bold; color: {colour};"
                                   " background: transparent;")
        meta = f"{a.stamp}   \u00b7   person #{a.person}<br>{a.where}"
        if a.notes:
            meta += "<br>" + " \u00b7 ".join(a.notes)
        self.d_meta.setText(meta)
        self.d_reasons.setText("".join(f"\u25b8 {r}<br>" for r in a.reasons) or "none given")
        self._show_photo(a)
        self._show_verdict(a)

    def _show_photo(self, a: Alert) -> None:
        path = None if a.simulated else resolve_snapshot(a, self.log_dir, self.snapshot_dir)
        pix = QPixmap(path) if path else QPixmap()
        if pix.isNull():
            self.photo.setPixmap(QPixmap())
            self.photo.setText("Simulated alert: no photo" if a.simulated else
                               "Photo not found" if a.snapshot else "No photo for this alert")
            self._pix = None
            return
        self._pix = pix
        self.photo.setPixmap(pix.scaled(self.photo.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.photo.setToolTip(path)

    def _show_verdict(self, a: Alert) -> None:
        v = self.reviews.get(a.key)
        self.btn_real.setChecked(v == "real")
        self.btn_false.setChecked(v == "false")
        where = "kept for this demo only" if self.demo else "saved"
        self.d_verdict.setText(f"YOUR ANSWER: {VERDICT_TEXT[v]}" + (f"  ({where})" if v else ""))

    def _review(self, verdict: str) -> None:
        item = self.list.currentItem()
        if not item:
            return
        a = self.alerts[item.data(Qt.UserRole)]
        try:
            self.reviews.set(a, verdict)
        except OSError as e:
            self.statusBar().showMessage(f"Could not save your answer: {e}", 15000)
        self._style_item(item, a)
        self._show_verdict(a)
        self._update_counts()

    def _update_counts(self) -> None:
        reviewed = sum(1 for k in self.alerts if self.reviews.get(k))
        self.counts.setText(f"{len(self.alerts)} total \u00b7 {len(self.alerts) - reviewed} to review")

    # ---------- window events ----------

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "_pix", None) is not None:
            self.photo.setPixmap(self._pix.scaled(self.photo.size(), Qt.KeepAspectRatio,
                                                  Qt.SmoothTransformation))

    def closeEvent(self, event):
        self._stop_link()
        super().closeEvent(event)

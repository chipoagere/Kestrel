"""Kestrel Control main window.

Watch only: this window has no control that sends anything to the drone.
Listen / Stop only start or stop *listening* on an address.
"""
from __future__ import annotations

import html
import os
import re
import time

from PySide6.QtCore import QStandardPaths, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMainWindow, QPushButton,
                               QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from kestrel_core import active_site, gps_site
from kestrel_core.behaviour import records as behaviour_records
from kestrel_core.config import Config, ConfigError, load
from kestrel_core.track import DIRNAME as TRACK_DIR, TrackStore, sample_from

from . import geo
from . import settings as settings_mod
from . import site
from .alerts_log import Alert, LogData, LogTail, resolve_snapshot
from .behaviour_log import BehaviourTail
from .cleared import Cleared
from .demo import DemoAlerts, DemoDrone
from .link import DEFAULT_ADDRESS, WatchLink, clean_address, link_health, taken_by_kestrel
from .qt_globe import GlobeView
from .qt_map import SiteMap
from .qt_reports import ReportsView
from .qt_site import SitePage
from .qt_tiles import TileLayer
from .qt_when import WhenBar
from .reviews import Reviews
from .theme import COLOURS, LEVEL_COLOURS, mono, sans

ASSETS = os.path.join(os.path.dirname(__file__), "assets")
ICON_PATH = os.path.join(ASSETS, "kestrel_icon.png")
LOGO_PATH = os.path.join(ASSETS, "quorin_mark.png")
VERDICT_TEXT = {"real": "REAL THREAT", "false": "FALSE ALARM", None: "NOT REVIEWED"}
HOME_MOVED_M = 25.0       # a new home further than this redraws the satellite map
PAST_TRAIL_S = 120.0      # how much of the way it came to draw behind a past position
_REASON_RE = re.compile(r"^([+-]\d+)\s+(.*)$")


def default_cache_dir() -> str:
    base = QStandardPaths.writableLocation(QStandardPaths.CacheLocation)
    return os.path.join(base or os.path.expanduser("~/.cache/kestrel-control"), "tiles")


def _label(text: str, font, name: str = "", colour: str | None = None) -> QLabel:
    lab = QLabel(text)
    lab.setFont(font)
    if name:
        lab.setObjectName(name)
    if colour:
        lab.setStyleSheet(f"color: {colour};")
    return lab


def _set_colour(label: QLabel, colour: str) -> None:
    label.setStyleSheet(f"color: {colour};")

REFRESH_MIN_S = 0.6      # keep REFRESHING on screen long enough to be seen
REFRESH_MAX_S = 12.0     # longer than the link's own 8 s wait for a heartbeat


def _card() -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(22, 20, 22, 20)
    lay.setSpacing(10)
    return f, lay


def _segmented(options, on_change) -> tuple[QWidget, dict[str, QPushButton]]:
    box = QWidget()
    lay = QHBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(6)
    group = QButtonGroup(box)
    group.setExclusive(True)
    buttons = {}
    for key, text in options:
        b = QPushButton(text)
        b.setObjectName("seg")
        b.setFont(mono(7.5, 500, 118))
        b.setCheckable(True)
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(lambda _=False, k=key: on_change(k))
        group.addButton(b)
        lay.addWidget(b)
        buttons[key] = b
    box._group = group  # keep it alive
    return box, buttons


def format_reasons(reasons: list[str]) -> str:
    """Rich text in the deck's style: score in mono, then the reason."""
    rows = []
    for r in reasons:
        m = _REASON_RE.match(r)
        score, text = (m.group(1), m.group(2)) if m else ("", r)
        text = text[:1].upper() + text[1:]
        colour = COLOURS["alert"] if score.startswith("+") and score != "+0" else COLOURS["muted"]
        rows.append(f"<tr><td style='padding:3px 14px 3px 0; font-family:\"IBM Plex Mono\";"
                    f" color:{colour if score else COLOURS['muted']}'>{html.escape(score)}</td>"
                    f"<td style='padding:3px 0'>{html.escape(text)}</td></tr>")
    return f"<table cellspacing='0'>{''.join(rows)}</table>" if rows else "none given"


def format_behaviour(a: Alert) -> str:
    """The behaviour reader's sentence, how sure it is and why, then its points."""
    sure = f"Confidence: {a.confidence}" + (f" ({'; '.join(a.doubts)})" if a.doubts else "")
    return (f"<div>{html.escape(a.sentence)}</div>"
            f"<div style='color:{COLOURS['muted']}; margin:6px 0'>{html.escape(sure)}</div>"
            + format_reasons(a.reasons))


SHORT_BEHAVIOUR = {"staying near the fence": "FENCE", "running": "RUN", "crossing the fence": "CROSS"}


class MainWindow(QMainWindow):
    def __init__(self, *, demo: bool, address: str | None = None,
                 config_path: str, log_path: str, snapshot_dir: str, reviews_path: str,
                 settings_path: str | None = None, home: tuple[float, float] | None = None,
                 cache_dir: str | None = None):
        super().__init__()
        self.demo = demo
        self.log_dir = os.path.dirname(os.path.abspath(log_path))
        self.snapshot_dir = snapshot_dir
        self.settings_path = settings_path
        self.settings = settings_mod.load(settings_path)
        address = address or self.settings.address or DEFAULT_ADDRESS
        self.fixed_home = home or self.settings.home
        self.home: tuple[float, float] | None = None
        self.home_source = ""
        self.alerts: dict[str, Alert] = {}
        self.log_data = LogData()            # everything read from the log, for REPORTS
        self.link: WatchLink | None = None
        # Only read here, and only its reviews file is ever added to.
        self.behaviour = None if demo else behaviour_records.Records(
            os.path.join(self.log_dir, behaviour_records.DIRNAME), keep_days=30)
        self.reviews = Reviews(None if demo else reviews_path, self.behaviour)
        self.cleared = Cleared(None if demo or not settings_path else
                               os.path.splitext(settings_path)[0] + "_cleared.txt")
        self.tail = None if demo else LogTail(log_path)
        self.behaviour_tail = None if demo else BehaviourTail(self.behaviour.alerts_path)
        self._demo_alerts: list[Alert] = []
        self.tracks = TrackStore(None if demo else os.path.join(self.log_dir, TRACK_DIR))
        self._demo_track_t = 0.0
        self._t0 = time.monotonic()
        self._pix = None
        self._refresh_t: float | None = None      # when the running refresh began
        self._refresh_note = ""
        self._refresh_failures: int | None = None

        self.setWindowTitle("Kestrel Control" + ("  [SIMULATED DEMO]" if demo else ""))
        if os.path.exists(ICON_PATH):
            self.setWindowIcon(QIcon(ICON_PATH))
        self.resize(1480, 920)

        self.active_path = None if demo else os.path.join(self.log_dir, active_site.FILENAME)
        self._active_seen = None             # version of that file last looked at
        cfg, cfg_note = self._load_config(config_path)
        self.perimeter_source = "CONFIG FILE"
        active, problem = self._read_active_site()
        if active:
            cfg, cfg_note = active.cfg, self._active_note(active)
        elif problem:
            cfg_note += "   \u00b7   " + problem
        self.cfg = cfg

        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        if demo:
            outer.addWidget(self._sim_banner())
        outer.addWidget(self._top_bar(address))

        nav = QHBoxLayout()
        nav.setContentsMargins(28, 18, 28, 0)
        pages, self.page_buttons = _segmented([("live", "LIVE"), ("reports", "REPORTS"), ("site", "SITE")], self.set_page)
        nav.addWidget(pages)
        nav.addSpacing(18)
        self.btn_refresh = QPushButton("REFRESH")
        self.btn_refresh.setObjectName("refresh")
        self.btn_refresh.setFont(mono(9, 600, 112))
        self.btn_refresh.setCursor(Qt.PointingHandCursor)
        self.btn_refresh.setToolTip("Clear old alerts from the screen and look for the drone again (F5).\n"
                                    "Nothing is deleted: SHOW OLD brings them back.")
        self.btn_refresh.clicked.connect(self.refresh)
        nav.addWidget(self.btn_refresh)
        nav.addSpacing(14)
        self.refresh_result = _label("", mono(9, 500, 104))
        nav.addWidget(self.refresh_result)
        nav.addStretch(1)
        outer.addLayout(nav)

        live = QWidget()
        body = QHBoxLayout(live)
        body.setContentsMargins(28, 16, 28, 22)
        body.setSpacing(22)
        body.addLayout(self._map_column(), 3)
        body.addWidget(self._side_panel(), 1)
        self.reports = ReportsView(perimeter=cfg.fence or cfg.perimeter, zones=cfg.zones,
                                   find_photo=lambda a: None if a.simulated else
                                   resolve_snapshot(a, self.log_dir, self.snapshot_dir),
                                   reviews=self.reviews, export_dir=self.log_dir, demo=demo)
        self.reports.open_alert.connect(self._open_alert)
        self.reports.message.connect(lambda m: self.statusBar().showMessage(m, 15000))
        reports_page = QWidget()
        rl = QVBoxLayout(reports_page)
        rl.setContentsMargins(28, 16, 28, 22)
        rl.addWidget(self.reports)
        self.pages = QStackedWidget()
        self.pages.addWidget(live)
        self.pages.addWidget(reports_page)
        # The fence as GPS pins, saved next to the log. Editing it sends
        # nothing to the drone. The demo keeps its pins in memory only.
        self.site_page = SitePage(None if demo else os.path.join(self.log_dir, gps_site.DIRNAME),
                                  self.settings.tiles, cache_dir or default_cache_dir())
        fence_page = QWidget()
        fl = QVBoxLayout(fence_page)
        fl.setContentsMargins(28, 16, 28, 22)
        fl.addWidget(self.site_page)
        self.pages.addWidget(fence_page)
        outer.addWidget(self.pages, 1)
        self.setCentralWidget(root)
        self.page_buttons["live"].setChecked(True)

        self.map.set_site(cfg.perimeter, cfg.zones, cfg.fence)
        cache_dir = cache_dir or default_cache_dir()
        self.tiles = TileLayer(self.map.scene(), self.settings.tiles, cache_dir, self)
        self.globe.set_imagery(self.settings.tiles, cache_dir)   # same tiles, same cache
        self.tiles.offline.connect(self._tiles_offline)
        self.map.view_changed.connect(self.tiles.request_refresh)
        # Permanent, so passing status messages never hide why there's no link.
        self.link_help = _label("", mono(9, 500, 100))
        _set_colour(self.link_help, COLOURS["alert"])
        self.statusBar().addPermanentWidget(self.link_help)
        notes = [cfg_note] + self.settings.problems
        self.statusBar().showMessage("   \u00b7   ".join(notes))

        if demo:
            self.demo_drone = DemoDrone(cfg.perimeter, cfg.patrol_altitude_m)
            self.demo_alerts = DemoAlerts(cfg.perimeter)
        else:
            self._start_link()
            self._poll_log()
            if self.list.count():
                self.list.setCurrentRow(0)   # open on the newest alert

        self._show_perimeter_source()
        self._update_home()
        self.set_view("map")
        self.set_style(self.settings.map_style, remember=False)

        self._tel_timer = QTimer(self, interval=200, timeout=self._tick)
        self._tel_timer.start()
        self._past_timer = QTimer(self, interval=1000, timeout=self._poll_track)
        self._past_timer.start()
        self._log_timer = QTimer(self, interval=1000, timeout=self._poll_log)
        if not demo:
            self._log_timer.start()
            self._site_timer = QTimer(self, interval=1000, timeout=self._poll_site)
            self._site_timer.start()
        self._update_counts()
        for keys in ("F5", "Ctrl+R"):
            QShortcut(QKeySequence(keys), self, activated=self.refresh)

    # ---------- building the window ----------

    def _load_config(self, path: str) -> tuple[Config, str]:
        try:
            return load(path), f"Site: {path}"
        except FileNotFoundError:
            return Config(), f"No {path}; showing the default perimeter"
        except (ConfigError, ValueError, OSError) as e:
            return Config(), f"Could not read {path} ({e}); showing the default perimeter"

    def _read_active_site(self) -> tuple[active_site.ActiveSite | None, str]:
        """The site Kestrel is flying, if it has changed since the last look,
        and a problem worth showing. (None, "") means nothing new."""
        if not self.active_path:
            return None, ""
        try:
            st = os.stat(self.active_path)
            version = (st.st_mtime_ns, st.st_size)
            if version == self._active_seen:
                return None, ""
            active = active_site.read(self.active_path)
        except FileNotFoundError:
            return None, ""                   # Kestrel hasn't flown yet
        except OSError:
            return None, ""                   # e.g. WSL share busy: try again next time
        except (ConfigError, ValueError, TypeError) as e:
            self._active_seen = version       # say so once, not every second
            return None, f"Could not read Kestrel's perimeter ({e}); it may be out of date here"
        self._active_seen = version
        return active, ""

    def _active_note(self, active) -> str:
        self.perimeter_source = f"KESTREL {active.started[5:16]}".rstrip()
        return f"Perimeter set by Kestrel at {active.started} ({active.source})"

    def _show_perimeter_source(self) -> None:
        self.perimeter_label.setText("" if self.demo else f"PERIMETER  \u00b7  {self.perimeter_source}")

    def _poll_site(self) -> None:
        """Follow the perimeter Kestrel is flying."""
        active, problem = self._read_active_site()
        if active:
            note = self._active_note(active)
            self._show_perimeter_source()
            self._apply_site(active.cfg)
            self.statusBar().showMessage(note, 15000)
        elif problem:
            self.statusBar().showMessage(problem, 15000)

    def _apply_site(self, cfg: Config) -> None:
        same = (cfg.perimeter, cfg.fence, cfg.zones) == (self.cfg.perimeter, self.cfg.fence, self.cfg.zones)
        self.cfg = cfg
        if same:
            return                            # keep the trail and the user's zoom
        self.tiles.detach()                   # set_site empties the scene they are in
        self.map.set_site(cfg.perimeter, cfg.zones, cfg.fence)
        for a in self.alerts.values():
            self.map.add_alert(a.key, a.level, a.north_east)
        item = self.list.currentItem()
        self.map.select_alert(item.data(Qt.UserRole) if item else None)
        self._show_past()
        self.tiles.request_refresh()
        self._show_site_on_globe()
        self.reports.set_site(cfg.fence or cfg.perimeter, cfg.zones)

    def _sim_banner(self) -> QFrame:
        f = QFrame()
        f.setObjectName("simbanner")
        lay = QHBoxLayout(f)
        lay.setContentsMargins(0, 6, 0, 6)
        t = _label("SIMULATED DEMO  \u00b7  NOT A REAL DRONE  \u00b7  NO REAL ALERTS",
                   mono(8, 500, 130), "simtext")
        t.setAlignment(Qt.AlignCenter)
        lay.addWidget(t)
        return f

    def _readout(self, lay: QHBoxLayout, caption: str, min_width: int) -> QLabel:
        box = QVBoxLayout()
        box.setSpacing(4)
        cap = _label(caption, mono(7, 400, 125), "cap")
        box.addWidget(cap)
        val = _label("--", mono(15, 300, 100))
        val.caption = cap
        val.setMinimumWidth(min_width)
        box.addWidget(val)
        lay.addLayout(box)
        lay.addSpacing(34)
        return val

    def _top_bar(self, address: str) -> QFrame:
        bar = QFrame()
        bar.setObjectName("topbar")
        bar.setFixedHeight(88)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(28, 12, 28, 12)
        lay.setSpacing(0)

        logo = QLabel()
        mark = QPixmap(LOGO_PATH)
        if not mark.isNull():
            dpr = self.devicePixelRatioF()
            mark = mark.scaled(int(38 * dpr), int(38 * dpr), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            mark.setDevicePixelRatio(dpr)
            logo.setPixmap(mark)
            logo.setToolTip("Quorin Technologies")
            lay.addWidget(logo, 0, Qt.AlignVCenter)
            lay.addSpacing(16)
        brand = QVBoxLayout()
        brand.setSpacing(2)
        brand.addWidget(_label("KESTREL", sans(19, 200, 135)))
        brand.addWidget(_label("CONTROL", mono(7, 400, 160), "cap"))
        lay.addLayout(brand)
        lay.addSpacing(22)
        badge = _label("SIMULATED" if self.demo else "WATCH ONLY", mono(7, 500, 125), "badge")
        badge.setToolTip("Kestrel Control never sends flight commands.")
        lay.addWidget(badge, 0, Qt.AlignVCenter)
        lay.addSpacing(44)

        self.v_link = self._readout(lay, "LINK", 150)
        self.v_mode = self._readout(lay, "MODE", 170)
        self.v_alt = self._readout(lay, "ALTITUDE", 90)
        self.v_batt = self._readout(lay, "BATTERY", 70)
        lay.addStretch(1)

        lay.addWidget(_label("MAVLINK", mono(7, 400, 125), "cap"), 0, Qt.AlignVCenter)
        lay.addSpacing(10)
        self.btn_connect = QPushButton("Listen")
        self.address = QLineEdit("simulated" if self.demo else address)
        self.address.setFont(mono(9, 400, 100))
        self.address.setFixedWidth(220)
        self.address.setToolTip("Type a port (5770) or a full address (udp:0.0.0.0:14550), then press Enter.\n"
                                "Clear it and press Enter to go back to the usual one.")
        self.address.textChanged.connect(self._show_button)
        self.address.returnPressed.connect(self._reconnect)
        lay.addWidget(self.address, 0, Qt.AlignVCenter)
        lay.addSpacing(8)
        self.btn_connect.setFont(sans(9.5))
        self.btn_connect.setToolTip("Start or stop listening. Nothing is sent to the drone.")
        self.btn_connect.clicked.connect(self._toggle_link)
        lay.addWidget(self.btn_connect, 0, Qt.AlignVCenter)
        if self.demo:
            self.address.setEnabled(False)
            self.btn_connect.setEnabled(False)
        return bar

    def _map_column(self) -> QVBoxLayout:
        col = QVBoxLayout()
        col.setSpacing(14)
        tools = QHBoxLayout()
        tools.setSpacing(14)
        views, self.view_buttons = _segmented([("map", "2D MAP"), ("globe", "GLOBE")], self.set_view)
        styles, self.style_buttons = _segmented([("dark", "DARK"), ("satellite", "SATELLITE")],
                                                self.set_style)
        tools.addWidget(views)
        tools.addSpacing(8)
        tools.addWidget(styles)
        tools.addStretch(1)
        self.perimeter_label = _label("", mono(7, 400, 118), "cap")
        self.perimeter_label.setToolTip("Where the perimeter on the map comes from. KESTREL: the one it\n"
                                        "loaded at the start of its latest run.")
        tools.addWidget(self.perimeter_label)
        tools.addSpacing(8)
        self.site_label = _label("", mono(7, 400, 118), "cap")
        tools.addWidget(self.site_label)
        col.addLayout(tools)

        self.stack = QStackedWidget()
        self.map = SiteMap()
        self.map.alert_clicked.connect(self._select_key)
        self.globe = GlobeView()
        self.globe.fly_in_finished.connect(lambda: self.set_view("map", fit=True))
        self.stack.addWidget(self.map)
        self.stack.addWidget(self.globe)
        col.addWidget(self.stack, 1)
        self.when = WhenBar(self.tracks)
        self.when.changed.connect(self._show_past)
        self.when.b_past.clicked.connect(lambda: self.set_view("map"))   # it is drawn there
        col.addWidget(self.when)
        return col

    def _side_panel(self) -> QWidget:
        side = QWidget()
        side.setMinimumWidth(390)
        side.setMaximumWidth(470)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(18)

        card, c = _card()
        head = QHBoxLayout()
        head.addWidget(_label("ALERTS", mono(7.5, 500, 140), "cap"))
        head.addStretch(1)
        self.counts = _label("", mono(7, 400, 112), "cap")
        head.addWidget(self.counts)
        self.btn_old = QPushButton("SHOW OLD")
        self.btn_old.setObjectName("seg")
        self.btn_old.setFont(mono(7, 500, 118))
        self.btn_old.setCursor(Qt.PointingHandCursor)
        self.btn_old.setToolTip("Bring back the alerts REFRESH cleared")
        self.btn_old.clicked.connect(self._show_old)
        self.btn_old.hide()
        head.addSpacing(10)
        head.addWidget(self.btn_old)
        c.addLayout(head)
        self.list = QListWidget()
        self.list.setFont(mono(8.5, 400, 104))
        self.list.setFixedHeight(200)
        self.list.currentItemChanged.connect(self._on_list_change)
        c.addWidget(self.list)
        lay.addWidget(card)

        card, c = _card()
        self.detail_card = card
        c.setSpacing(12)
        self.d_level = _label("No alert selected", sans(24, 200, 104))
        c.addWidget(self.d_level)
        self.d_meta = _label("", mono(7.5, 400, 108), "cap")
        self.d_meta.setWordWrap(True)
        c.addWidget(self.d_meta)
        self.photo = QLabel("No photo")
        self.photo.setFont(mono(7.5, 400, 112))
        self.photo.setObjectName("photo")
        self.photo.setAlignment(Qt.AlignCenter)
        self.photo.setMinimumHeight(90)
        self.photo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        c.addWidget(self.photo, 1)
        c.addWidget(_label("REASONS", mono(7, 500, 140), "cap"))
        self.d_reasons = QLabel("")
        self.d_reasons.setFont(sans(10))
        self.d_reasons.setWordWrap(True)
        self.d_reasons.setTextFormat(Qt.RichText)
        c.addWidget(self.d_reasons)
        self.d_verdict = _label("", mono(7, 400, 118), "cap")
        self.d_verdict.setWordWrap(True)
        c.addWidget(self.d_verdict)
        who = QHBoxLayout()
        who.setSpacing(10)
        who.addWidget(_label("REVIEWED BY", mono(7, 400, 118), "cap"))
        self.reviewer = QLineEdit()
        self.reviewer.setFont(sans(10))
        self.reviewer.setMaxLength(60)
        self.reviewer.setPlaceholderText("your name")
        self.reviewer.setToolTip("Saved with each answer. Asked for again each time the app opens,\n"
                                 "so one guard's answers aren't saved under another's name.")
        who.addWidget(self.reviewer, 1)
        c.addLayout(who)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.btn_real = QPushButton("Real threat")
        self.btn_real.setObjectName("real")
        self.btn_false = QPushButton("False alarm")
        self.btn_false.setObjectName("false")
        for b, v in ((self.btn_real, "real"), (self.btn_false, "false")):
            b.setFont(sans(10, 500))
            b.setCheckable(True)
            b.setEnabled(False)
            b.setMinimumHeight(42)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, v=v: self._review(v))
            row.addWidget(b)
        c.addLayout(row)
        note = _label("Your answer is saved for review. It never commands the drone.",
                      sans(8.5), "cap")
        note.setWordWrap(True)
        c.addWidget(note)
        lay.addWidget(card, 1)
        return side

    # ---------- views and styles ----------

    def set_page(self, name: str) -> None:
        self.page_buttons[name].setChecked(True)
        self.pages.setCurrentIndex(("live", "reports", "site").index(name))

    def _open_alert(self, key: str) -> None:
        self.set_page("live")
        if key in self.cleared:                   # asked for by name: bring that one back
            self._save_cleared(self.cleared.remove, {key})
            self._reload_alerts()
        self._select_key(key)

    def set_view(self, name: str, fit: bool = False) -> None:
        self.view_buttons[name].setChecked(True)
        self.stack.setCurrentWidget(self.globe if name == "globe" else self.map)
        if name == "map" and fit:
            self.map.fit()

    def set_style(self, name: str, remember: bool = True) -> None:
        if name == "satellite" and not self.home:
            self.statusBar().showMessage("Satellite needs the site's location: connect the drone, "
                                         "or set home in kestrel_control.yaml. Showing dark.", 15000)
            name = "dark"
        self.style_buttons[name].setChecked(True)
        self.map.set_style(name, self.settings.tiles.credit)
        self.tiles.set_enabled(name == "satellite", self.map)
        self.globe.set_satellite(name == "satellite")
        if remember and not self.demo and self.settings.map_style != name:
            self.settings.map_style = name
            self._save_settings()

    def _tiles_offline(self, why: str) -> None:
        self.set_style("dark", remember=False)
        self.statusBar().showMessage(f"Satellite imagery unreachable ({why}). Showing the dark map; "
                                     "areas you viewed before still work offline.", 20000)

    # ---------- site location ----------

    def _update_home(self, tel=None) -> None:
        if self.fixed_home:
            new, source = self.fixed_home, "SET"
        elif self.demo:
            new, source = site.DEMO_HOME, "SIMULATED"
        else:
            new, source = (site.home_from_telemetry(tel) if tel else None), "DRONE"
            if new is None and self.settings.last_home:
                new, source = self.settings.last_home, "LAST KNOWN"
            if new is None:
                new, source = site.home_from_alerts(self.log_data.alerts), "FROM ALERTS"
        if new is None:
            self.site_label.setText("SITE LOCATION UNKNOWN")
            return
        moved = self.home is None or site.distance_m(self.home, new) > HOME_MOVED_M
        if moved:
            self.home = new
            self.tiles.set_home(new)
            self.site_page.set_home(new)
            self.tiles.request_refresh()
            self._show_site_on_globe()
        if source != self.home_source or moved:
            self.home_source = source
            self.site_label.setText(f"SITE  {new[0]:.5f}, {new[1]:.5f}  \u00b7  {source}")
        if source == "DRONE" and not self.demo and (
                self.settings.last_home is None
                or site.distance_m(self.settings.last_home, new) > HOME_MOVED_M):
            self.settings.last_home = new
            self._save_settings()

    def _show_site_on_globe(self) -> None:
        if not self.home:
            return
        pts = list(self.cfg.fence or self.cfg.perimeter) + [p for z in self.cfg.zones for p in z.points]
        _, _, w, h = geo.bounds(pts, margin=10)
        self.globe.set_site(self.home, "SIMULATED SITE" if self.demo else "SITE",
                            self.cfg.fence or self.cfg.perimeter, self.cfg.zones, span_m=max(w, h))

    def _save_settings(self) -> None:
        if not self.settings_path:
            return
        try:
            settings_mod.save(self.settings, self.settings_path)
        except OSError as e:
            self.statusBar().showMessage(f"Could not save settings: {e}", 10000)

    # ---------- where the drone was ----------

    def _show_past(self) -> None:
        if not self.when.past:
            self.map.clear_past()
            return
        t = self.when.time
        s = self.tracks.at(t)
        self.when.show_result(s)
        if s:
            self.map.show_past(s.north, s.east, s.heading,
                               time.strftime("%d %b %H:%M:%S", time.localtime(t)),
                               self.tracks.path(t, PAST_TRAIL_S))
        else:
            self.map.clear_past()

    def _poll_track(self) -> None:
        """Keep up with a recording that is still growing."""
        if self.when.past:
            self.when.update_range()
            self._show_past()

    # ---------- link ----------

    def _start_link(self) -> None:
        try:
            address = clean_address(self.address.text())
        except ValueError as e:
            self.statusBar().showMessage(str(e), 15000)
            return
        self._stop_link()
        self.address.setText(address)
        self.link = WatchLink(address)
        self.link.start()
        self._show_button()
        self.map.trail.clear()
        if taken_by_kestrel(address):             # not remembered, so it can't happen again unnoticed
            self.statusBar().showMessage("Careful: that is one of the simulator's own ports. Listening there can "
                                         "stop Kestrel reaching the drone. Use 5770 to watch.", 30000)

    def _stop_link(self) -> None:
        if self.link:
            self.link.stop()
            self.link = None
        self._show_button()

    def _show_button(self) -> None:
        """Stop while listening; Connect once a different address is typed."""
        if not self.link:
            self.btn_connect.setText("Listen")
        else:
            self.btn_connect.setText("Stop" if self.address.text().strip() == self.link.address else "Connect")

    def _toggle_link(self) -> None:
        if self.link and self.btn_connect.text() == "Stop":
            self._stop_link()
        else:
            self._reconnect()

    def _reconnect(self) -> None:
        """Use the address in the box, and remember it for next time."""
        self._start_link()
        used = self.link.address if self.link else None
        if used != self.address.text() or taken_by_kestrel(used):
            return                                # it wasn't an address: nothing changed
        remember = None if used == DEFAULT_ADDRESS else used
        if self.settings.address != remember:
            self.settings.address = remember
            self._save_settings()

    # ---------- periodic updates ----------

    def _tick(self) -> None:
        now = time.monotonic()
        self._check_refresh(now)
        if self.demo:
            t = now - self._t0
            tel = self.demo_drone.at(t)
            self._show_link("\u25cf SIMULATED", COLOURS["text"])
            if now - self._demo_track_t >= 1.0:
                self._demo_track_t = now
                self.tracks.add(sample_from(tel, time.time()))
            due = self.demo_alerts.due(t)
            for a in due:
                self._add_alert(a)
                self._demo_alerts.append(a)
                if not a.behaviour:               # reports cover the older scoring only
                    self.log_data.add(a)
            if due:
                self.reports.set_data(self.log_data)
        elif self.link:
            tel = self.link.telemetry()
            health = link_health(now, tel.t_heartbeat)
            colour = {"ok": COLOURS["text"], "stale": COLOURS["muted"], "lost": COLOURS["alert"]}[health]
            text = {"ok": "\u25cf LIVE", "stale": "\u25cf STALE", "lost": "\u25cf NO LINK"}[health]
            self._show_link(text, colour, self.link.status)
            self.link_help.setText(self.link.problem if health == "lost" else "")
            while self.link.messages:
                self.statusBar().showMessage("Autopilot: " + self.link.messages.popleft(), 15000)
            if health == "lost":
                self._blank_readouts()
                self.map.update_drone(0, 0, 0, visible=False)
                self.globe.set_drone(None)
                return
            self._update_home(tel)
        else:
            self._show_link("\u25cf OFF", COLOURS["muted"], "not listening")
            self.link_help.setText("")
            self._blank_readouts()
            return

        mode = tel.mode or "--"
        self.v_mode.setText(mode)
        # Armed goes in the caption so a long mode name never pushes it out of view.
        self.v_mode.caption.setText("MODE  ·  ARMED" if tel.armed else "MODE  ·  DISARMED")
        _set_colour(self.v_mode, COLOURS["text"])
        self.v_alt.setText(f"{tel.alt:.1f} m")
        _set_colour(self.v_alt, COLOURS["text"])
        if tel.battery_pct is None:
            self.v_batt.setText("--")
            _set_colour(self.v_batt, COLOURS["muted"])
        else:
            pct = tel.battery_pct
            self.v_batt.setText(f"{pct:.0f}%")
            _set_colour(self.v_batt, COLOURS["alert"] if pct <= self.cfg.battery_return_pct
                        else COLOURS["text"])
        has_pos = self.demo or tel.t_position > 0
        self.map.update_drone(tel.north, tel.east, tel.heading_deg, visible=has_pos)
        self.globe.set_drone(site.offset_to_latlon(self.home, tel.north, tel.east)
                             if has_pos and self.home else None, tel.heading_deg)

    def _show_link(self, text: str, colour: str, tip: str = "") -> None:
        self.v_link.setText(text)
        _set_colour(self.v_link, colour)
        self.v_link.setToolTip(tip)

    def _blank_readouts(self) -> None:
        self.v_mode.caption.setText("MODE")
        for v in (self.v_mode, self.v_alt, self.v_batt):
            v.setText("--")
            _set_colour(v, COLOURS["muted"])

    def _poll_log(self) -> None:
        if not self.tail:
            return
        new = self.tail.read_new_all()
        if self.tail.restarted:
            # The log got shorter (rotated or cleared elsewhere): read it afresh.
            self.log_data = LogData()
        for item in new.order:
            self.log_data.add(item)
        alerts, warnings = new.alerts, new.warnings
        for a in alerts + self.behaviour_tail.read_new_alerts():
            self._add_alert(a)
        if new.order or self.tail.restarted:
            self.reports.set_data(self.log_data)
        if alerts and not self.home:
            self._update_home()
        if warnings:
            w = warnings[-1]
            self.statusBar().showMessage(f"Kestrel {w.stamp}: {w.text}", 15000)

    # ---------- alerts ----------

    def refresh(self) -> None:
        """Clear the old alerts from the screen and, if the drone's link is down, try it again now.
        The result shows beside the button. Nothing is sent to the drone."""
        if self._refresh_t is not None:
            return                                # one already running
        self._refresh_t = time.monotonic()
        self.btn_refresh.setText("REFRESHING\u2026")
        self.btn_refresh.setEnabled(False)
        self.btn_refresh.repaint()                # show it before a slow disk read
        self._refresh_note = self._clear_alerts()
        self.refresh_result.setText(self._refresh_note)
        self._refresh_failures = None
        if self.link and link_health(self._refresh_t, self.link.telemetry().t_heartbeat) != "ok":
            self._refresh_failures = self.link.failures
            self.link.retry()
            self.refresh_result.setText(f"{self._refresh_note}  \u00b7  LOOKING FOR DRONE\u2026")

    def _check_refresh(self, now: float) -> None:
        """Finish a running refresh once the drone answers, fails or takes too long."""
        if self._refresh_t is None or now - self._refresh_t < REFRESH_MIN_S:
            return
        if self.demo:
            drone = "SIMULATED DRONE"
        elif not self.link:
            drone = "DRONE LINK IS OFF: PRESS LISTEN"
        elif link_health(now, self.link.telemetry().t_heartbeat) == "ok":
            drone = "DRONE CONNECTED"
        elif self._refresh_failures is not None and self.link.failures == self._refresh_failures \
                and now - self._refresh_t < REFRESH_MAX_S:
            return                                # still trying
        else:
            drone = "NO DRONE FOUND"
        self._refresh_t = None
        self.btn_refresh.setText("REFRESH")
        self.btn_refresh.setEnabled(True)
        self.refresh_result.setText(f"{time.strftime('%H:%M')}  \u00b7  {self._refresh_note}  \u00b7  {drone}")

    def _clear_alerts(self) -> str:
        """Take the alerts on screen off it and show only newer ones. Hides, never
        deletes: the log, photos and answers stay on disk, REPORTS still has them
        and SHOW OLD brings them back. Returns what to tell the user."""
        if self.tail and not os.path.exists(self.tail.path):
            return "ALERT LOG NOT FOUND"          # keep what is on screen
        old = set(self.alerts)
        self._save_cleared(self.cleared.add, old)
        self.map.clear_trail()
        self._reload_alerts()                     # anything not yet shown appears now
        done = f"CLEARED {len(old)} ALERT{'' if len(old) == 1 else 'S'}" if old else "NO OLD ALERTS"
        return done + (f"  \u00b7  {len(self.alerts)} NEW" if self.alerts else "")

    def _show_old(self) -> None:
        self._save_cleared(self.cleared.remove, set(self.cleared.keys))
        self._reload_alerts()

    def _save_cleared(self, change, keys) -> None:
        try:
            change(keys)
        except OSError as e:
            self.statusBar().showMessage(f"Could not save which alerts are cleared: {e}", 15000)

    def _reload_alerts(self) -> None:
        """Read the log and saved answers again and rebuild the live list."""
        self.alerts.clear()
        self.map.clear_alerts()
        self.list.blockSignals(True)
        self.list.clear()
        self.list.blockSignals(False)
        if self.demo:                             # demo alerts live only in memory
            for a in self._demo_alerts:
                self._add_alert(a)
        else:
            self.reviews = Reviews(self.reviews.path, self.behaviour)
            self.behaviour_tail = BehaviourTail(self.behaviour.alerts_path)
            self.reports.reviews = self.reviews
            self.tail = LogTail(self.tail.path)
            self.log_data = LogData()
            self._poll_log()
            self.reports.set_data(self.log_data)
        if self.list.count():
            self.list.setCurrentRow(0)
        self._show_alert(self.list.currentItem().data(Qt.UserRole) if self.list.currentItem() else None)
        self._update_counts()

    def _add_alert(self, a: Alert) -> None:
        if a.key in self.alerts or a.key in self.cleared:
            return
        self.alerts[a.key] = a
        item = QListWidgetItem()
        item.setData(Qt.UserRole, a.key)
        self._style_item(item, a)
        # Newest first. Two files feed this list, so find the place by time.
        row = 0
        while row < self.list.count() and self.alerts[self.list.item(row).data(Qt.UserRole)].stamp > a.stamp:
            row += 1
        self.list.insertItem(row, item)
        self.map.add_alert(a.key, a.level, a.north_east)
        if self.list.currentItem() is None:
            self.list.setCurrentItem(item)
        self._update_counts()

    def _style_item(self, item: QListWidgetItem, a: Alert) -> None:
        verdict = self.reviews.get(a.key)
        mark = {"real": "REAL", "false": "FALSE", None: "NEW"}[verdict]
        sim = "SIM " if a.simulated else ""
        kind = SHORT_BEHAVIOUR.get(a.behaviour, a.behaviour.upper()[:6])
        item.setText(f"{sim}{a.level:<7}#{a.person:<4}{a.stamp[5:16]}   {mark:<6}{kind}".rstrip())
        item.setForeground(QColor(LEVEL_COLOURS.get(a.level, COLOURS["text"])
                                  if verdict is None else COLOURS["faint"]))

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
            _set_colour(self.d_level, COLOURS["muted"])
            self.d_meta.setText("")
            self.d_reasons.setText("")
            self.photo.setPixmap(QPixmap())
            self.photo.setText("NO PHOTO")
            self.d_verdict.setText("")
            self._pix = None
            return
        prefix = "Simulated " if a.simulated else ""
        self.d_level.setText(f"{prefix}{a.level.title()}" + ("" if a.behaviour else " alert"))
        _set_colour(self.d_level, LEVEL_COLOURS.get(a.level, COLOURS["text"]))
        meta = f"BEHAVIOUR READER  \u00b7  {a.behaviour.upper()}<br>" if a.behaviour else ""
        meta += f"{a.stamp}  \u00b7  PERSON #{a.person}<br>{html.escape(a.where.upper())}"
        if a.notes:
            meta += "<br>" + html.escape(" \u00b7 ".join(a.notes).upper())
        self.d_meta.setText(meta)
        self.d_reasons.setText(format_behaviour(a) if a.behaviour else
                               format_reasons([r for r in a.reasons if r != "SIMULATED"]))
        self._show_photo(a)
        self._show_verdict(a)

    def _show_photo(self, a: Alert) -> None:
        path = None if a.simulated else resolve_snapshot(a, self.log_dir, self.snapshot_dir)
        pix = QPixmap(path) if path else QPixmap()
        if pix.isNull():
            self.photo.setPixmap(QPixmap())
            self.photo.setText("SIMULATED ALERT \u00b7 NO PHOTO" if a.simulated else
                               "PHOTO NOT FOUND" if a.snapshot else "NO PHOTO FOR THIS ALERT")
            self._pix = None
            return
        self._pix = pix
        self.photo.setPixmap(pix.scaled(self.photo.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.photo.setToolTip(path)

    def _show_verdict(self, a: Alert) -> None:
        v = self.reviews.get(a.key)
        self.btn_real.setChecked(v == "real")
        self.btn_false.setChecked(v == "false")
        where = "NOT SAVED (DEMO)" if self.demo else "SAVED"
        by = self.reviews.by(a.key)
        if v and by:
            where += f"  \u00b7  BY {by.upper()}"
        self.d_verdict.setText(f"ANSWER  \u00b7  {VERDICT_TEXT[v]}" + (f"  \u00b7  {where}" if v else ""))

        self._fit_details()

    def _fit_details(self) -> None:
        """Qt's own minimum height ignores how far the text wraps, which let
        the photo and the reasons overlap on a short window."""
        card = self.detail_card
        card.setMinimumHeight(max(0, card.layout().totalHeightForWidth(card.width())))

    def _review(self, verdict: str) -> None:
        item = self.list.currentItem()
        if not item:
            return
        a = self.alerts[item.data(Qt.UserRole)]
        by = self.reviewer.text().strip()
        if not by and not self.demo:
            self._show_verdict(a)                 # put the buttons back as they were
            self.reviewer.setFocus()
            self.statusBar().showMessage("Type your name next to REVIEWED BY first, then answer. "
                                         "Nothing was saved.", 15000)
            return
        try:
            self.reviews.set(a, verdict, by)
        except (OSError, ValueError) as e:
            self.statusBar().showMessage(f"Could not save your answer: {e}", 15000)
        self._style_item(item, a)
        self._show_verdict(a)
        self._update_counts()
        self.reports.refresh()        # review answers feed the REPORTS filters

    def _update_counts(self) -> None:
        self.btn_old.setVisible(bool(self.cleared.keys))
        reviewed = sum(1 for k in self.alerts if self.reviews.get(k))
        self.counts.setText(f"{len(self.alerts)} TOTAL  \u00b7  {len(self.alerts) - reviewed} TO REVIEW")

    # ---------- window events ----------

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_details()
        if self._pix is not None:
            self.photo.setPixmap(self._pix.scaled(self.photo.size(), Qt.KeepAspectRatio,
                                                  Qt.SmoothTransformation))

    def closeEvent(self, event):
        self._stop_link()
        self.tiles.set_enabled(False)
        self.site_page.tiles.set_enabled(False)
        super().closeEvent(event)

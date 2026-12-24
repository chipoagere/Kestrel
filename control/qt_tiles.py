"""Satellite tiles on the 2D map: fetched with Qt's own networking (no
browser), cached on disk, placed in the map's local-metre scene.

Offline handling: if a request fails because the network is unreachable
and the view has no tiles to show, `offline` is emitted and the window
falls back to the dark map. Cached tiles still show without a network.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QPixmap, QTransform
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QGraphicsPixmapItem

from . import tiles
from .site import LatLon

USER_AGENT = b"KestrelControl/1.0"
TILE_Z_BASE = -40          # all tiles sit under every drawn layer
MAX_ITEMS = 400
_NETWORK_DOWN = {
    QNetworkReply.NetworkError.HostNotFoundError,
    QNetworkReply.NetworkError.ConnectionRefusedError,
    QNetworkReply.NetworkError.TimeoutError,
    QNetworkReply.NetworkError.TemporaryNetworkFailureError,
    QNetworkReply.NetworkError.NetworkSessionFailedError,
    QNetworkReply.NetworkError.UnknownNetworkError,
    QNetworkReply.NetworkError.ProxyConnectionRefusedError,
    QNetworkReply.NetworkError.ProxyNotFoundError,
    QNetworkReply.NetworkError.SslHandshakeFailedError,
}


class TileLayer(QObject):
    offline = Signal(str)
    loaded = Signal(int)          # number of tiles now on the map

    def __init__(self, scene, source: tiles.TileSource, cache_dir: str, parent=None):
        super().__init__(parent)
        self.scene = scene
        self.source = source
        self.cache = tiles.TileCache(cache_dir, source)
        self.home: LatLon | None = None
        self.enabled = False
        self._net: QNetworkAccessManager | None = None
        self._items: dict[tuple[int, int, int], QGraphicsPixmapItem] = {}
        self._pending: dict[tuple[int, int, int], QNetworkReply] = {}
        self._missing: set[tuple[int, int, int]] = set()
        self._wanted: list[tuple[int, int, int]] = []
        self._offline_reported = False
        self._view = None
        self._debounce = QTimer(self, singleShot=True, interval=120, timeout=self._refresh)

    # ---------- control ----------

    def set_home(self, home: LatLon | None) -> None:
        if home != self.home:
            self.home = home
            self.clear()

    def set_enabled(self, on: bool, view=None) -> None:
        self.enabled = on
        self._view = view or self._view
        self._offline_reported = False
        for item in self._items.values():
            item.setVisible(on)
        if on:
            self.request_refresh()
        else:
            self._abort_all()

    def request_refresh(self) -> None:
        if self.enabled:
            self._debounce.start()

    def clear(self) -> None:
        self._abort_all()
        for item in self._items.values():
            self.scene.removeItem(item)
        self._items.clear()
        self._missing.clear()

    def detach(self) -> None:
        """The scene is being rebuilt: forget items without touching it."""
        self._abort_all()
        self._items.clear()

    @property
    def count(self) -> int:
        return len(self._items)

    # ---------- work ----------

    def _visible_area(self):
        v = self._view
        r = v.mapToScene(v.viewport().rect()).boundingRect()
        # scene x = east, y = -north
        return -r.bottom(), -r.top(), r.left(), r.right(), v.transform().m11()

    def _refresh(self) -> None:
        if not (self.enabled and self.home and self._view):
            return
        n0, n1, e0, e1, px_per_m = self._visible_area()
        z = tiles.zoom_for(px_per_m, self.home[0], self.source.max_zoom)
        self._wanted = tiles.tiles_for_area(self.home, n0, n1, e0, e1, z)
        wanted = set(self._wanted)
        # Tiles from far-off zooms just slow the scene down; drop them.
        for key in [k for k in self._items if abs(k[0] - z) > 2]:
            self.scene.removeItem(self._items.pop(key))
        for key in [k for k in self._pending if k not in wanted]:
            self._pending.pop(key).abort()
        for key in self._wanted:
            if key in self._items or key in self._pending or key in self._missing:
                continue
            data = self.cache.get(*key)
            if data is not None and self._add(key, data):
                continue
            self._fetch(key)
        self._trim(wanted)
        self.loaded.emit(len(self._items))

    def _fetch(self, key) -> None:
        if self._net is None:
            self._net = QNetworkAccessManager(self)
        req = QNetworkRequest(QUrl(self.source.url_for(*key)))
        req.setRawHeader(b"User-Agent", USER_AGENT)
        req.setTransferTimeout(15000)
        reply = self._net.get(req)
        self._pending[key] = reply
        reply.finished.connect(lambda key=key, reply=reply: self._done(key, reply))

    def _done(self, key, reply) -> None:
        if self._pending.get(key) is reply:
            del self._pending[key]
        err = reply.error()
        data = bytes(reply.readAll()) if err == QNetworkReply.NetworkError.NoError else b""
        reply.deleteLater()
        if err == QNetworkReply.NetworkError.OperationCanceledError or not self.enabled:
            return
        if err != QNetworkReply.NetworkError.NoError:
            if err in _NETWORK_DOWN:
                self._report_offline(reply.errorString())
            else:
                self._missing.add(key)      # e.g. 404: no imagery here at this zoom
            return
        if self._add(key, data):
            self.cache.put(*key, data)
            self.loaded.emit(len(self._items))
        else:
            self._missing.add(key)

    def _report_offline(self, why: str) -> None:
        visible = sum(1 for k in self._wanted if k in self._items)
        if visible == 0 and not self._offline_reported:
            self._offline_reported = True
            self._abort_all()
            self.offline.emit(why)

    def _add(self, key, data: bytes) -> bool:
        pix = QPixmap()
        if not pix.loadFromData(data) or pix.isNull():
            return False
        z, x, y = key
        n_top, e_left, n_bot, e_right = tiles.tile_local_rect(self.home, z, x, y)
        item = QGraphicsPixmapItem(pix)
        item.setTransformationMode(item.transformationMode().SmoothTransformation)
        item.setPos(e_left, -n_top)
        # Stretch each tile by one source pixel so neighbours overlap and
        # no hairline seam shows between them.
        item.setTransform(QTransform.fromScale((e_right - e_left) / (pix.width() - 1),
                                               (n_top - n_bot) / (pix.height() - 1)))
        item.setZValue(TILE_Z_BASE + z * 0.1)    # sharper zooms on top
        item.setVisible(self.enabled)
        self.scene.addItem(item)
        self._items[key] = item
        return True

    def _trim(self, wanted) -> None:
        if len(self._items) <= MAX_ITEMS:
            return
        for key in [k for k in self._items if k not in wanted][: len(self._items) - MAX_ITEMS]:
            self.scene.removeItem(self._items.pop(key))

    def _abort_all(self) -> None:
        for reply in list(self._pending.values()):
            reply.abort()
        self._pending.clear()

"""Smoke tests for the Kestrel Control window, run without a screen.
Skipped where PySide6 isn't installed (e.g. on the drone's computer)."""
import json
import time
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from control import qt_app  # noqa: E402
from control.link import WatchLink  # noqa: E402

LINE = ("2026-12-15 20:19:41 | ALERT HIGH | person #1 | approx 3 m N, 5 m E of home | "
        "+2 at night | snapshot snapshots/missing.jpg | For human review: Kestrel only observes and records.\n")
OLDER = LINE.replace("20:19:41", "20:10:00").replace("ALERT HIGH", "ALERT MEDIUM")


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def no_network(monkeypatch):
    started = []
    monkeypatch.setattr(WatchLink, "start", lambda self: started.append(self.address))
    monkeypatch.setattr(WatchLink, "stop", lambda self: None)
    return started


def _window(tmp_path, demo=False, config=None, home=None, settings=None):
    return qt_app.MainWindow(demo=demo, address="tcp:192.168.1.50:5763",
                             config_path=config or str(tmp_path / "none.yaml"),
                             settings_path=settings or str(tmp_path / "kestrel_control.yaml"),
                             home=home, cache_dir=str(tmp_path / "tiles"),
                             log_path=str(tmp_path / "intrusions.log"),
                             snapshot_dir=str(tmp_path / "snapshots"),
                             reviews_path=str(tmp_path / "reviews.jsonl"))


def test_live_window_reads_log_and_saves_review(app, tmp_path, no_network):
    (tmp_path / "intrusions.log").write_text(OLDER + LINE)
    w = _window(tmp_path)
    assert no_network == ["tcp:192.168.1.50:5763"]      # listens on the address given
    assert w.list.count() == 2
    assert "HIGH" in w.list.currentItem().text()          # newest first, and selected
    assert w.photo.text() == "PHOTO NOT FOUND"
    w.btn_real.click()
    rec = json.loads((tmp_path / "reviews.jsonl").read_text())
    assert rec["verdict"] == "real" and rec["level"] == "HIGH"
    assert "REAL" in w.list.currentItem().text()
    w.btn_false.click()
    assert not w.btn_real.isChecked() and w.btn_false.isChecked()
    w.close()


def test_live_window_picks_up_new_alerts(app, tmp_path, no_network):
    log = tmp_path / "intrusions.log"
    log.write_text("")
    w = _window(tmp_path)
    assert w.list.count() == 0 and not w.btn_real.isEnabled()
    with open(log, "a") as f:
        f.write(LINE)
    w._poll_log()
    assert w.list.count() == 1 and w.btn_real.isEnabled()
    w.close()


def test_demo_window_is_labelled_and_writes_nothing(app, tmp_path, no_network):
    (tmp_path / "intrusions.log").write_text(LINE)
    w = _window(tmp_path, demo=True)
    assert no_network == []                               # no MAVLink at all in demo
    assert "SIMULATED" in w.windowTitle()
    assert w.list.count() == 0                            # real log is not mixed in
    w._t0 -= 10
    w._tick()
    assert w.list.count() >= 1 and w.list.item(0).text().startswith("SIM")
    assert "SIMULATED" in w.v_link.text()
    w.list.setCurrentRow(0)
    w.btn_real.click()
    assert not (tmp_path / "reviews.jsonl").exists()
    w.close()


def test_window_has_no_flight_controls(app, tmp_path, no_network):
    w = _window(tmp_path)
    labels = {b.text().lower() for b in w.findChildren(QtWidgets.QPushButton)}
    for word in ("arm", "takeoff", "take off", "land", "rtl", "return", "goto", "mode"):
        assert not any(word in label.split() for label in labels), labels
    w.close()


# ---------- maps ----------

SIM_CONFIG = os.path.join(os.path.dirname(os.path.dirname(__file__)), "sim", "kestrel_sim.yaml")
HOME = (-35.363261, 149.165293)


def test_every_zone_in_the_config_is_drawn(app, tmp_path, no_network):
    from kestrel_core.config import load
    cfg = load(SIM_CONFIG)
    assert cfg.zones, "the sim config should have zones to check"
    w = _window(tmp_path, config=SIM_CONFIG)
    assert set(w.map.zone_items) == {z.name for z in cfg.zones}
    for z in cfg.zones:
        poly = w.map.zone_items[z.name].polygon()
        assert poly.count() == len(z.points)
    w.close()


def test_view_switch_and_globe_click_flies_into_map(app, tmp_path, no_network):
    w = _window(tmp_path, home=HOME)
    assert w.stack.currentWidget() is w.map and w.view_buttons["map"].isChecked()
    w.view_buttons["globe"].click()
    assert w.stack.currentWidget() is w.globe
    assert w.globe.site == HOME
    w.globe.fly_in()
    assert w.globe.flying
    w.globe.finish_fly()
    assert w.stack.currentWidget() is w.map and not w.globe.flying
    w.close()


def test_globe_without_site_just_opens_map(app, tmp_path, no_network):
    w = _window(tmp_path)
    assert w.home is None and "UNKNOWN" in w.site_label.text()
    w.set_view("globe")
    w.globe.fly_in()
    assert w.stack.currentWidget() is w.map
    w.close()


def test_satellite_needs_a_site_location(app, tmp_path, no_network):
    w = _window(tmp_path)
    w.style_buttons["satellite"].click()
    assert w.style_buttons["dark"].isChecked() and not w.tiles.enabled
    w.close()


def test_satellite_uses_cached_tiles_and_shows_credit(app, tmp_path, no_network, monkeypatch):
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QImage
    from control import tiles
    fetched = []
    monkeypatch.setattr("control.qt_tiles.TileLayer._fetch", lambda self, key: fetched.append(key))
    w = _window(tmp_path, home=HOME)
    w.resize(900, 700)
    # Put every tile the view needs in the cache, so nothing is fetched.
    img = QImage(256, 256, QImage.Format_RGB32)
    img.fill(0xFF445544)
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    cache = tiles.TileCache(str(tmp_path / "tiles"), tiles.TileSource())
    w.style_buttons["satellite"].click()
    w.tiles._refresh()                       # works out which tiles the view needs
    assert fetched                           # cache empty: they'd be downloaded
    for key in w.tiles._wanted:
        cache.put(*key, bytes(data))
    fetched.clear()
    w.tiles.clear()
    w.tiles._refresh()                       # now everything comes from the cache
    assert fetched == []
    assert w.tiles.enabled and w.tiles.count == len(w.tiles._wanted) > 0
    assert "Esri" in w.map.credit
    # Saved for next time
    from control import settings
    assert settings.load(str(tmp_path / "kestrel_control.yaml")).map_style == "satellite"
    w.style_buttons["dark"].click()
    assert w.map.credit == "" and not w.tiles.enabled
    w.close()


def test_offline_falls_back_to_dark(app, tmp_path, no_network, monkeypatch):
    monkeypatch.setattr("control.qt_tiles.TileLayer._fetch", lambda self, key: None)
    w = _window(tmp_path, home=HOME)
    w.style_buttons["satellite"].click()
    w.tiles._refresh()
    w.tiles._report_offline("Host not found")
    assert w.style_buttons["dark"].isChecked() and not w.tiles.enabled
    assert "unreachable" in w.statusBar().currentMessage()
    w.close()


def test_home_learned_from_alert_log(app, tmp_path, no_network):
    from control import site
    plat, plon = site.offset_to_latlon(HOME, 0.0, 5.0)
    (tmp_path / "intrusions.log").write_text(
        f"2026-12-15 20:19:41 | ALERT HIGH | person #1 | approx 0 m N, 5 m E of home "
        f"(lat {plat:.6f}, lon {plon:.6f}) | +2 at night | For human review\n")
    w = _window(tmp_path)
    assert w.home is not None and site.distance_m(w.home, HOME) < 1
    assert "FROM ALERTS" in w.site_label.text()
    w.close()


def test_format_reasons_escapes_and_scores():
    out = qt_app.format_reasons(["+4 inside <restricted> zone", "no score here"])
    assert "&lt;restricted&gt;" in out and "+4" in out and "Inside" in out and "No score here" in out


def test_globe_zoom_depends_on_satellite(app, tmp_path, no_network, monkeypatch):
    from control import globe_math as gm
    monkeypatch.setattr("control.qt_globe.GlobeTiles._fetch", lambda self, key: None)
    w = _window(tmp_path, home=HOME)
    w.resize(1200, 800)
    g = w.globe
    offline_max = g.max_zoom()
    g.zoom_by(1e9)
    assert g.zoom == offline_max and "SWITCH TO SATELLITE" in g._hint()
    w.style_buttons["satellite"].click()
    assert g.satellite and g.max_zoom() > offline_max * 1000
    g.zoom_by(1e9)
    assert gm.metres_per_pixel(g.radius()) == pytest.approx(0.25, rel=0.01)   # street level
    w.style_buttons["dark"].click()
    assert not g.satellite and g.zoom == offline_max                          # back within offline detail
    w.close()


def test_globe_zoom_keeps_point_under_cursor(app, tmp_path, no_network):
    from PySide6.QtCore import QPointF
    w = _window(tmp_path, home=HOME)
    w.resize(1200, 800)
    g = w.globe
    g.lat0, g.lon0, g.zoom = 0.0, 0.0, 1.0
    at = QPointF(g.width() / 2 + 60, g.height() / 2 - 40)
    before = g._under(at)
    g.zoom_by(1.5, at)
    after = g._under(at)
    assert after == pytest.approx(before, abs=0.005)
    w.close()


def test_globe_flies_down_to_site_scale_with_satellite(app, tmp_path, no_network, monkeypatch):
    monkeypatch.setattr("control.qt_globe.GlobeTiles._fetch", lambda self, key: None)
    w = _window(tmp_path, config=SIM_CONFIG, home=HOME)
    w.resize(1200, 800)
    w.style_buttons["satellite"].click()
    g = w.globe
    w.set_view("globe")
    g.fly_in()
    target = g._fly[3]
    # The whole site fills the view, unless that's closer than street level
    assert target == pytest.approx(min(g.site_zoom(), g.max_zoom()))
    assert target > 1000
    g.finish_fly()
    assert w.stack.currentWidget() is w.map
    assert len(g.outlines) == 4                              # 3 zones + perimeter
    w.close()


def test_demo_drone_shown_on_globe(app, tmp_path, no_network):
    from control import site
    w = _window(tmp_path, demo=True)
    w._t0 -= 5
    w._tick()
    tel = w.demo_drone.at(time.monotonic() - w._t0)
    lat, lon, _ = w.globe.drone
    assert site.distance_m((lat, lon), site.offset_to_latlon(site.DEMO_HOME, tel.north, tel.east)) < 2
    w.close()


def test_logo_and_icon_are_shown(app, tmp_path, no_network):
    assert os.path.exists(qt_app.LOGO_PATH) and os.path.exists(qt_app.ICON_PATH)
    w = _window(tmp_path)
    assert not w.windowIcon().isNull()
    logos = [lab for lab in w.findChildren(QtWidgets.QLabel) if lab.toolTip() == "Quorin Technologies"]
    assert logos and not logos[0].pixmap().isNull()
    w.close()


def test_armed_shown_in_the_mode_caption(app, tmp_path, no_network):
    w = _window(tmp_path, demo=True)
    w._tick()
    assert w.v_mode.text() == "GUIDED (SIM)"
    assert "ARMED" in w.v_mode.caption.text()
    w.close()

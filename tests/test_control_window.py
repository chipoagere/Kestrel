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


def _window(tmp_path, demo=False, config=None, home=None, settings=None, reviewer="Guard A"):
    w = qt_app.MainWindow(demo=demo, address="tcp:192.168.1.50:5763",
                             config_path=config or str(tmp_path / "none.yaml"),
                             settings_path=settings or str(tmp_path / "kestrel_control.yaml"),
                             home=home, cache_dir=str(tmp_path / "tiles"),
                             log_path=str(tmp_path / "intrusions.log"),
                             snapshot_dir=str(tmp_path / "snapshots"),
                             reviews_path=str(tmp_path / "reviews.jsonl"))
    w.reviewer.setText(reviewer)
    return w


def test_live_window_reads_log_and_saves_review(app, tmp_path, no_network):
    (tmp_path / "intrusions.log").write_text(OLDER + LINE)
    w = _window(tmp_path)
    assert no_network == ["tcp:192.168.1.50:5763"]      # listens on the address given
    assert w.list.count() == 2
    assert "HIGH" in w.list.currentItem().text()          # newest first, and selected
    assert w.photo.text() == "PHOTO NOT FOUND"
    w.btn_real.click()
    rec = json.loads((tmp_path / "reviews.jsonl").read_text())
    assert rec["verdict"] == "real" and rec["level"] == "HIGH" and rec["by"] == "Guard A"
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
    from PySide6.QtCore import QPointF, Qt
    from control import geo
    from kestrel_core.config import load
    cfg = load(SIM_CONFIG)
    assert cfg.zones, "the sim config should have zones to check"
    w = _window(tmp_path, config=SIM_CONFIG)
    assert set(w.map.zone_items) == {z.name for z in cfg.zones}
    for z in cfg.zones:
        poly = w.map.zone_items[z.name].polygon()
        assert poly.count() == len(z.points)
        # The map agrees with the zone check about which way round north and
        # east go: a spot inside this zone is drawn inside this zone only.
        north, east = (sum(p[i] for p in z.points) / len(z.points) for i in (0, 1))
        spot = QPointF(*geo.to_scene(north, east))
        assert [name for name, item in w.map.zone_items.items()
                if item.polygon().containsPoint(spot, Qt.OddEvenFill)] == [z.name]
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


# ---------- REPORTS tab ----------

def _alert_line(t, person, n, e, level="MEDIUM"):
    return (f"2026-12-24 {t} | ALERT {level} | person #{person} | approx {n} m N, {e} m E of home | "
            f"+2 at night | snapshot snapshots/{person}.jpg | For human review: Kestrel only observes and records.\n")


def test_reports_tab_updates_live_and_keeps_filters_scroll_and_selection(app, tmp_path, no_network):
    log = tmp_path / "intrusions.log"
    log.write_text("".join(_alert_line(f"10:{m:02d}:00", m, m * 20, 0, "HIGH" if m % 2 else "MEDIUM")
                           for m in range(0, 50, 3)))
    w = _window(tmp_path)
    w.resize(1500, 900)
    w.show()
    w.set_page("reports")
    app.processEvents()
    r = w.reports
    assert r.table.rowCount() == 17
    r.f_levels["MEDIUM"].click()                           # HIGH (and LOW) only
    assert r.table.rowCount() == 8
    r.select_incident(r.report.incidents[2].number)
    chosen = r.selected_id
    bar = r.scroll.verticalScrollBar()
    bar.setValue(bar.maximum() // 2)
    before = bar.value()
    assert before > 0

    with open(log, "a") as f:                               # Kestrel writes a new HIGH alert
        f.write(_alert_line("11:30:00", 99, 500, 0, "HIGH"))
    w._poll_log()
    app.processEvents()
    assert r.table.rowCount() == 9                          # it appears straight away...
    assert not r.f_levels["MEDIUM"].isChecked()             # ...the filter is kept...
    assert r.selected_id == chosen                          # ...so is the selection...
    assert bar.value() == before                            # ...and the scroll position
    assert r.d_title.text().startswith("Incident")
    w.close()


def test_reports_review_answers_feed_the_filter(app, tmp_path, no_network):
    (tmp_path / "intrusions.log").write_text(_alert_line("10:00:00", 1, 0, 0) + _alert_line("10:30:00", 2, 0, 0))
    w = _window(tmp_path)
    w.show()
    w.set_page("reports")
    r = w.reports
    r.f_reviews["not reviewed"].click()
    r.f_reviews["false"].click()                            # real threats only
    assert r.table.rowCount() == 0
    w.set_page("live")
    w.btn_real.click()                                      # newest alert marked real
    w.set_page("reports")
    app.processEvents()
    assert r.table.rowCount() == 1
    w.close()


def test_reports_open_alert_in_live_view(app, tmp_path, no_network):
    (tmp_path / "intrusions.log").write_text(_alert_line("10:00:00", 1, 0, 0) + _alert_line("10:30:00", 2, 0, 0))
    w = _window(tmp_path)
    w.show()
    w.set_page("reports")
    r = w.reports
    r.select_incident(1)
    r.d_open.click()
    assert w.pages.currentIndex() == 0
    assert "#1" in w.list.currentItem().text()
    w.close()


def test_reports_demo_is_marked_simulated(app, tmp_path, no_network):
    w = _window(tmp_path, demo=True)
    w.show()
    w._t0 -= 300                                            # five minutes of demo alerts
    w._tick()
    w.set_page("reports")
    app.processEvents()
    r = w.reports
    assert r.table.rowCount() > 0
    assert r.sim_banner.isVisible() and "SIMULATED" in r.sim_banner.text()
    assert "SIM" in r.table.item(0, 4).text()
    w.close()


def test_reports_export_never_touches_the_log(app, tmp_path, no_network):
    log = tmp_path / "intrusions.log"
    log.write_text(_alert_line("10:00:00", 1, 0, 0) + _alert_line("10:00:30", 2, 3, 0))
    before = log.read_bytes()
    w = _window(tmp_path)
    w.show()
    w.set_page("reports")
    msg = w.reports.export_to("pdf", str(tmp_path / "out.pdf"))
    assert "1 incidents" in msg and (tmp_path / "out.pdf").read_bytes()[:4] == b"%PDF"
    msg = w.reports.export_to("csv", str(tmp_path / "out.csv"))
    assert "2 rows" in msg
    assert log.read_bytes() == before
    assert w.reports.default_name("pdf").startswith(str(tmp_path))
    w.close()


def test_refresh_clears_old_alerts_but_deletes_nothing(app, tmp_path, no_network):
    log = tmp_path / "intrusions.log"
    unseen = LINE.replace("person #1", "person #2")
    older = OLDER.replace("E of home", "E of home (lat -35.363011, lon 149.165538)")
    log.write_text(older + LINE)
    w = _window(tmp_path)
    w.btn_real.click()
    answers = (tmp_path / "reviews.jsonl").read_bytes()
    log.write_text(older + LINE + unseen)                 # written, but not on screen yet
    w.btn_refresh.click()
    assert [a.person for a in w.alerts.values()] == [2]   # never clears what wasn't shown
    assert len(w.map._pins) == 1 and "CLEARED 2 ALERTS" in w.refresh_result.text()
    _finish(w, after=qt_app.REFRESH_MAX_S + 1)
    w.btn_refresh.click()
    assert w.list.count() == 0 and not w.map._pins and not w.btn_real.isEnabled()
    assert "0 TOTAL" in w.counts.text() and w.d_level.text() == "No alert selected"
    assert len(w.log_data.alerts) == 3                    # reports keep it all
    # Same second as a cleared alert, or a clock set back: still shown.
    with open(log, "a") as f:
        f.write(LINE.replace("person #1", "person #3") + LINE.replace("2026-12-15", "2020-01-01"))
    w._poll_log()
    assert w.list.count() == 2
    w.close()
    w = _window(tmp_path)                                 # still cleared after reopening
    assert w.list.count() == 2 and not w.btn_old.isHidden()
    assert w.home                                         # located from a cleared alert
    w.btn_old.click()
    assert w.list.count() == 5 and w.btn_old.isHidden()
    assert log.read_text().startswith(older + LINE + unseen)
    assert (tmp_path / "reviews.jsonl").read_bytes() == answers
    w.close()


def test_report_can_open_a_cleared_alert(app, tmp_path, no_network):
    (tmp_path / "intrusions.log").write_text(OLDER + LINE)
    w = _window(tmp_path)
    key = next(k for k, a in w.alerts.items() if a.level == "MEDIUM")
    w.refresh()
    w._open_alert(key)
    assert list(w.alerts) == [key] and w.btn_real.isEnabled()
    w.close()


def test_refresh_clears_even_if_it_cannot_save(app, tmp_path, no_network):
    (tmp_path / "intrusions.log").write_text(LINE)
    w = _window(tmp_path)
    w.cleared.path = str(tmp_path / "missing" / "cleared.txt")
    w.refresh()
    assert w.list.count() == 0 and "Could not save" in w.statusBar().currentMessage()
    w.close()


def test_refresh_in_demo_reads_nothing(app, tmp_path, no_network):
    w = _window(tmp_path, demo=True)
    w.refresh()
    assert not (tmp_path / "reviews.jsonl").exists()
    w.close()


def _finish(w, after=1.0):
    w._check_refresh(w._refresh_t + after)


def test_refresh_says_what_it_found(app, tmp_path, no_network, monkeypatch):
    log = tmp_path / "intrusions.log"
    log.write_text(OLDER)
    w = _window(tmp_path)
    retried = []
    monkeypatch.setattr(w.link, "retry", lambda: retried.append(1))
    log.write_text(OLDER + LINE)
    w.btn_refresh.click()
    assert retried == [1] and not w.btn_refresh.isEnabled()
    assert "REFRESHING" in w.btn_refresh.text()
    w.refresh()                                           # F5 while busy does nothing
    assert retried == [1]
    _finish(w)
    assert not w.btn_refresh.isEnabled()                  # still looking for the drone
    w.link.failures += 1
    _finish(w)
    assert w.btn_refresh.isEnabled() and w.btn_refresh.text() == "REFRESH"
    assert "CLEARED 1 ALERT " in w.refresh_result.text() and "1 NEW" in w.refresh_result.text() and "NO DRONE FOUND" in w.refresh_result.text()
    w.btn_refresh.click()
    _finish(w, after=qt_app.REFRESH_MAX_S + 1)   # never hangs
    assert "NO DRONE FOUND" in w.refresh_result.text() and w.btn_refresh.isEnabled()
    w.close()


def test_refresh_leaves_good_or_stopped_links_alone(app, tmp_path, no_network, monkeypatch):
    (tmp_path / "intrusions.log").write_text(LINE)
    w = _window(tmp_path)
    monkeypatch.setattr(w.link, "retry", lambda: pytest.fail("reconnected a working link"))
    w.link._tel.t_heartbeat = time.monotonic()
    w.refresh()
    _finish(w)
    assert "DRONE CONNECTED" in w.refresh_result.text()
    w._stop_link()
    w.refresh()
    _finish(w)
    assert w.link is None and "PRESS LISTEN" in w.refresh_result.text()
    w.close()


def test_refresh_keeps_alerts_when_log_is_unreachable(app, tmp_path, no_network):
    log = tmp_path / "intrusions.log"
    log.write_text(LINE)
    w = _window(tmp_path)
    log.unlink()
    w.refresh()
    assert "NOT FOUND" in w.refresh_result.text() and w.list.count() == 1
    w.close()


def test_link_retry_does_not_wait():
    tries = []

    def refuse(*a, **k):
        tries.append(time.monotonic())
        raise ConnectionError("refused")

    link = WatchLink("tcp:x:1", connect=refuse)
    link.start()
    try:
        for want in (1, 2):
            end = time.monotonic() + 1.5                  # the normal wait is 2 s
            while link.failures < want and time.monotonic() < end:
                time.sleep(0.01)
            assert link.failures == want
            time.sleep(0.05)
            link.retry()
    finally:
        link.stop()
    assert not link._thread.is_alive()


# ---------- the perimeter Kestrel is flying ----------

SQUARE = [(0.0, 0.0), (50.0, 0.0), (50.0, 50.0), (0.0, 50.0)]
TRIANGLE = [(0.0, 0.0), (80.0, 0.0), (0.0, 80.0)]


def _drawn(w):
    poly = w.map.perimeter_item.polygon()
    return [(-poly.at(i).y(), poly.at(i).x()) for i in range(poly.count())]


def test_map_follows_the_perimeter_kestrel_flies(app, tmp_path, no_network):
    from PySide6.QtWidgets import QGraphicsPixmapItem
    from kestrel_core import active_site
    from kestrel_core.config import Config
    (tmp_path / "intrusions.log").write_text(LINE)
    path = str(tmp_path / active_site.FILENAME)
    w = _window(tmp_path, home=HOME)
    assert "CONFIG FILE" in w.perimeter_label.text()

    # A satellite tile is on the map when the perimeter changes.
    tile = QGraphicsPixmapItem()
    w.map.scene().addItem(tile)
    w.tiles._items[(1, 0, 0)] = tile

    active_site.write(Config(perimeter=SQUARE), "sim/kestrel_sim.yaml", path)
    w._poll_site()
    assert _drawn(w) == SQUARE and w.reports.perimeter == SQUARE
    assert len(w.globe.outlines[-1][0]) == 4
    assert "KESTREL" in w.perimeter_label.text()
    assert w.tiles.count == 0
    assert list(w.map._pins) == list(w.alerts)            # alert pins survive the redraw
    assert w.map._pins[next(iter(w.alerts))].selected

    active_site.write(Config(perimeter=TRIANGLE), "config.yaml", path)
    w._poll_site()
    assert _drawn(w) == TRIANGLE

    with open(path, "w") as f:                            # damaged: keep the last good one
        f.write("site: {}")
    w._poll_site()
    assert _drawn(w) == TRIANGLE and "Could not read" in w.statusBar().currentMessage()
    w.close()


def test_window_opens_on_kestrels_perimeter_not_the_config_file(app, tmp_path, no_network):
    from kestrel_core import active_site
    from kestrel_core.config import Config
    active_site.write(Config(perimeter=SQUARE), "other.yaml", str(tmp_path / active_site.FILENAME))
    w = _window(tmp_path, config=SIM_CONFIG)
    assert _drawn(w) == SQUARE
    w.close()
    d = _window(tmp_path, config=SIM_CONFIG, demo=True)   # demo ignores the real drone
    assert _drawn(d) != SQUARE
    d.close()


# ---------- where the drone was ----------

def test_shows_where_the_drone_was_at_a_chosen_time(app, tmp_path, no_network):
    from datetime import datetime
    from kestrel_core import track
    t0 = datetime(2026, 12, 20, 12, 0, 0).timestamp()
    (tmp_path / "tracks").mkdir()
    (tmp_path / "tracks" / "2026-12-20.csv").write_text("".join(
        track.format_line(track.Sample(t0 + i, float(i), -4.0, 10.0, 90.0, 80.0, True, "GUIDED"))
        for i in range(61)))
    w = _window(tmp_path)
    assert not w.map._past and w.when.edit.isHidden()
    w.when.b_past.click()
    assert w.when.time == t0 + 60                         # opens on the newest record
    w.when.slider.setValue(int(t0) + 30)
    assert w.when.time == t0 + 30
    mark = w.map._past[2]
    assert (mark.pos().x(), mark.pos().y()) == (-4.0, -30.0)
    assert "30 M N, 4 M W" in w.when.result.text() and "80%" in w.when.result.text()

    w.map.set_site(SQUARE, [])                            # a redraw drops and re-adds it
    w._poll_track()
    assert len(w.map._past) == 4
    w.when.set_time(t0 + 600)
    assert not w.map._past and "12:01:00" in w.when.result.text()
    w.when.set_time(t0 + 5 * 86400)
    assert "2026-12-20" in w.when.result.text()
    w.when.b_now.click()
    assert w.when.edit.isHidden() and not w.map._past
    w.close()


def test_demo_positions_can_be_looked_back_at(app, tmp_path, no_network):
    w = _window(tmp_path, demo=True)
    w._tick()
    w.when.b_past.click()
    assert w.map._past and not (tmp_path / "tracks").exists()
    w.close()


def test_no_link_reason_is_on_screen_until_connected(app, tmp_path, no_network):
    w = _window(tmp_path)
    w.link.problem = "Simulator not running."
    w._tick()
    assert "NO LINK" in w.v_link.text() and w.link_help.text() == "Simulator not running."
    w.link._tel.t_heartbeat = time.monotonic()
    w._tick()
    assert "LIVE" in w.v_link.text() and w.link_help.text() == ""
    w.close()


# ---------- alerts from the behaviour reader ----------

def _behaviour_alert(tmp_path, **kw):
    """Written by the real recorder, so the two sides can't drift apart."""
    from kestrel_core.behaviour.records import Records
    rec = Records(str(tmp_path / "behaviour"), 30, now=lambda: kw.pop("when", 1_800_000_000.0))
    return rec, rec.alert({
        "person": 7, "level": "CHECK", "behaviour": "staying near the fence", "place": "north fence",
        "text": "CHECK: one person has stayed within 5 m of the north <fence> for 3 minutes, outside "
                "working hours. Confidence: medium (position only known to about 3 m).",
        "north": 42.0, "east": 14.0, "confidence": "medium", "doubts": ["position only known to about 3 m"],
        "why": ["+2 near the fence for 181 s", "+1 outside working hours"], "photo": None, **kw})


def test_behaviour_alert_shows_its_sentence_confidence_and_points(app, tmp_path, no_network):
    _, alert_id = _behaviour_alert(tmp_path)
    w = _window(tmp_path)
    assert w.list.count() == 1 and "CHECK" in w.list.item(0).text() and "FENCE" in w.list.item(0).text()
    shown = w.d_reasons.text()
    assert "One person has stayed within 5 m of the north &lt;fence&gt; for 3 minutes" in shown
    assert shown.count("Confidence: medium (position only known to about 3 m)") == 1
    assert "+2" in shown and "Near the fence for 181 s" in shown
    assert w.d_level.text() == "Check" and "BEHAVIOUR READER" in w.d_meta.text()
    assert alert_id in w.map._pins
    w.close()


def test_behaviour_review_is_saved_with_the_name_where_the_command_looks(app, tmp_path, no_network):
    from kestrel_core.behaviour import records
    rec, alert_id = _behaviour_alert(tmp_path)
    w = _window(tmp_path)
    w.btn_false.click()
    saved = records.read(rec.reviews_path)
    assert [(r["alert"], r["by"], r["verdict"]) for r in saved] == [(alert_id, "Guard A", "false")]
    assert not (tmp_path / "reviews.jsonl").exists()
    assert "BY GUARD A" in w.d_verdict.text()
    w.close()
    again = _window(tmp_path, reviewer="")
    assert "FALSE ALARM" in again.d_verdict.text() and "BY GUARD A" in again.d_verdict.text()
    again.close()


def test_no_answer_is_saved_without_a_name(app, tmp_path, no_network):
    (tmp_path / "intrusions.log").write_text(LINE)
    w = _window(tmp_path, reviewer="  ")
    w.btn_real.click()
    assert not (tmp_path / "reviews.jsonl").exists() and not w.btn_real.isChecked()
    assert "Type your name" in w.statusBar().currentMessage()
    w.close()


def test_both_kinds_of_alert_are_listed_by_time_and_new_ones_arrive(app, tmp_path, no_network):
    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(1_800_000_000 + 60))
    (tmp_path / "intrusions.log").write_text(LINE + LINE.replace("2026-12-15 20:19:41", stamp))
    _behaviour_alert(tmp_path)
    w = _window(tmp_path)
    words = [w.list.item(i).text().split()[0] for i in range(w.list.count())]
    assert words == ["HIGH", "CHECK", "HIGH"]               # the behaviour alert is in the middle
    _behaviour_alert(tmp_path, person=9, level="ALERT", when=1_800_000_500.0)
    w._poll_log()
    assert w.list.item(0).text().startswith("ALERT")
    w.close()


def test_refresh_clears_behaviour_alerts_and_show_old_brings_them_back(app, tmp_path, no_network):
    (tmp_path / "intrusions.log").write_text("")
    _behaviour_alert(tmp_path)
    w = _window(tmp_path)
    w._clear_alerts()
    assert w.list.count() == 0
    w._show_old()
    assert w.list.count() == 1
    w.close()


def test_damaged_behaviour_lines_are_skipped():
    from control import behaviour_log
    for line in ("", "{", "[]", "3", "null", '{"level": "CHECK"}',
                 '{"id": "1", "level": "THIEF", "text": "x", "time": "", "person": 1, "north": 0, "east": 0}'):
        assert behaviour_log.parse(line) is None


def test_demo_shows_behaviour_alerts_too(app, tmp_path, no_network):
    w = _window(tmp_path, demo=True, reviewer="")
    w._t0 -= 30
    w._tick()
    texts = [w.list.item(i).text() for i in range(w.list.count())]
    assert any("CHECK" in t for t in texts) and all(t.startswith("SIM") for t in texts)
    w.close()


def test_photo_and_reasons_do_not_overlap_on_a_short_window(app, tmp_path, no_network):
    _behaviour_alert(tmp_path)
    w = _window(tmp_path)
    w.show()
    w.btn_real.click()
    w.resize(w.minimumSizeHint())
    for _ in range(5):
        app.processEvents()
    caption = next(x for x in w.detail_card.findChildren(QtWidgets.QLabel) if x.text() == "REASONS")
    assert w.photo.geometry().bottom() < caption.geometry().top()
    assert w.d_reasons.geometry().bottom() < w.d_verdict.geometry().top()
    w.close()


# ---------- changing the address ----------

def test_address_can_be_changed_while_listening_and_is_remembered(app, tmp_path, no_network):
    w = _window(tmp_path)
    assert w.address.isEnabled() and w.btn_connect.text() == "Stop"
    w.address.setText("14550")
    assert w.btn_connect.text() == "Connect"
    w.btn_connect.click()
    assert no_network[-1] == w.link.address == w.address.text() == "tcp:127.0.0.1:14550"
    assert w.btn_connect.text() == "Stop"
    w.close()
    from control import settings
    path = str(tmp_path / "kestrel_control.yaml")
    assert settings.load(path).address == "tcp:127.0.0.1:14550"
    again = qt_app.MainWindow(demo=False, config_path="none", log_path=str(tmp_path / "i.log"),
                              snapshot_dir="", reviews_path=str(tmp_path / "r"), settings_path=path,
                              cache_dir=str(tmp_path / "tiles"))
    assert no_network[-1] == "tcp:127.0.0.1:14550"
    again.address.setText("")
    again._reconnect()                                    # cleared: back to the usual one
    assert no_network[-1] == "tcp:127.0.0.1:5770" and settings.load(path).address is None
    again.close()


def test_a_mistyped_address_keeps_the_link_that_works(app, tmp_path, no_network):
    w = _window(tmp_path)
    link = w.link
    w.address.setText("banana")
    w._reconnect()
    assert w.link is link and len(no_network) == 1
    assert "5770" in w.statusBar().currentMessage()
    w.close()


def test_kestrels_own_port_gives_a_warning_and_is_not_remembered(app, tmp_path, no_network):
    from control import settings
    w = _window(tmp_path)
    w.address.setText("5762")
    w._reconnect()
    assert "stop Kestrel reaching the drone" in w.statusBar().currentMessage()
    assert settings.load(str(tmp_path / "kestrel_control.yaml")).address is None
    w.close()


def test_site_page_opens_and_saves_next_to_the_log(app, tmp_path, no_network):
    w = _window(tmp_path)
    w.page_buttons["site"].click()
    assert w.pages.currentWidget().isAncestorOf(w.site_page)
    w.site_page.where.setText("-20.1234, 30.5678")
    w.site_page.b_add.click()
    assert (tmp_path / "sites" / "My_site.yaml").exists()
    w.page_buttons["live"].click()
    assert w.pages.currentIndex() == 0
    w.close()

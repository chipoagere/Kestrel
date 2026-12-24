"""Smoke tests for the Kestrel Control window, run without a screen.
Skipped where PySide6 isn't installed (e.g. on the drone's computer)."""
import json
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


def _window(tmp_path, demo=False):
    return qt_app.MainWindow(demo=demo, address="tcp:192.168.1.50:5763",
                             config_path=str(tmp_path / "none.yaml"),
                             log_path=str(tmp_path / "intrusions.log"),
                             snapshot_dir=str(tmp_path / "snapshots"),
                             reviews_path=str(tmp_path / "reviews.jsonl"))


def test_live_window_reads_log_and_saves_review(app, tmp_path, no_network):
    (tmp_path / "intrusions.log").write_text(OLDER + LINE)
    w = _window(tmp_path)
    assert no_network == ["tcp:192.168.1.50:5763"]      # listens on the address given
    assert w.list.count() == 2
    assert "HIGH" in w.list.currentItem().text()          # newest first, and selected
    assert w.photo.text() == "Photo not found"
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
    assert w.v_link.text() == "SIMULATED"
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

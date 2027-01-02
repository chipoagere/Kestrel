"""The SITE page, run without a screen."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from control.qt_site import SitePage  # noqa: E402
from kestrel_core import gps_site  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def page(app, tmp_path):
    return SitePage(str(tmp_path / "sites"))


def add(page, where, name=""):
    page.where.setText(where)
    page.pin_name.setText(name)
    page.b_add.click()


def names(page):
    return [page.table.item(r, 1).text() for r in range(page.table.rowCount())]


def three(page):
    for i, name in enumerate(("Gate", "Dump", "Pit")):
        add(page, f"-20.12{i}4, 30.5678", name)


def test_pins_are_listed_and_still_there_after_closing(app, page):
    assert page.status.text() == "NO SITE YET"
    three(page)
    assert names(page) == ["Gate", "Dump", "Pit"] and page.where.text() == ""
    assert "3 PINS" in page.status.text() and "CAN'T BE FLOWN" in page.status.text()
    again = SitePage(page.folder)
    assert names(again) == ["Gate", "Dump", "Pit"]


def test_a_bad_location_says_why_and_keeps_what_was_typed(page):
    add(page, "https://maps.app.goo.gl/abc", "Gate")
    assert "short link" in page.message.text()
    assert page.where.text() and page.pin_name.text() == "Gate"
    assert page.table.rowCount() == 0 and gps_site.saved_sites(page.folder) == []


def test_rename_reorder_and_delete_are_saved(page):
    three(page)
    page.table.item(1, 1).setText("Rock dump")
    page.table.setCurrentCell(2, 0)
    assert not page.b_down.isEnabled()
    page.b_up.click()
    assert [p.name for p in gps_site.load(page.path).pins] == ["Gate", "Pit", "Rock dump"]
    assert page.table.currentRow() == 1                     # still on the pin that moved
    page.b_delete.click()
    assert [p.name for p in gps_site.load(page.path).pins] == ["Gate", "Rock dump"]
    page.b_add.click()                                      # undo
    assert [p.name for p in gps_site.load(page.path).pins] == ["Gate", "Rock dump", "Pit"]


def test_a_failed_save_changes_nothing_on_screen(page, monkeypatch):
    three(page)
    def full(site, path):
        raise OSError("disk full")
    monkeypatch.setattr(gps_site, "save", full)
    add(page, "-20.5, 30.5", "Lost")
    assert "disk full" in page.message.text() and names(page) == ["Gate", "Dump", "Pit"]


def test_sites_are_separate_and_a_new_one_never_replaces_an_old_one(page):
    assert page.start_site("North Mine")
    add(page, "-20.1234, 30.5678")
    assert page.start_site("South Mine") and page.table.rowCount() == 0
    assert not page.start_site("North Mine")
    assert "already a site" in page.message.text()
    page._open(page.picker.itemData(page.picker.findText("North Mine")))
    assert page.table.rowCount() == 1


def test_a_damaged_site_is_reported_and_left_alone(page):
    three(page)
    bad = os.path.join(page.folder, "Bad.yaml")
    with open(bad, "w") as f:
        f.write("pins: [oops")
    page._open(bad)
    assert "Could not read Bad.yaml" in page.message.text()
    add(page, "-20.5555, 30.5678")
    assert open(bad).read() == "pins: [oops" and page.table.rowCount() == 4


def test_demo_saves_nothing(app, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    p = SitePage(None)
    three(p)
    assert p.table.rowCount() == 3 and "NOT SAVED" in p.status.text() and os.listdir(tmp_path) == []

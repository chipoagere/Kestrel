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
    assert "3 PINS" in page.status.text() and "CAN'T BE FLOWN UNTIL CONFIRMED" in page.status.text()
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


# ---------- the map, with a real (pretend) mouse ----------

from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

HOME = (-20.1234, 30.5678)


@pytest.fixture
def shown(page):
    page.resize(1300, 720)
    page.set_home(HOME)
    page.show()
    QTest.qWait(1)
    yield page
    page.close()


def click(page, x, y):
    QTest.mouseClick(page.map.viewport(), Qt.LeftButton, pos=QPoint(x, y))


def drag(page, a, b):
    v = page.map.viewport()
    QTest.mousePress(v, Qt.LeftButton, pos=a)
    QTest.mouseMove(v, (a + b) / 2)
    QTest.mouseMove(v, b)
    QTest.mouseRelease(v, Qt.LeftButton, pos=b)


def on_screen(page, i):
    return page.map.mapFromScene(page.map._markers[i].pos())


def square(page):
    for x, y in ((150, 150), (450, 150), (450, 450), (150, 450)):
        click(page, x, y)


def test_clicking_adds_pins_where_the_mouse_is(shown):
    square(shown)
    assert len(shown.site.pins) == 4 and len(shown.map._markers) == 4
    for i, (x, y) in enumerate(((150, 150), (450, 150), (450, 450), (150, 450))):
        assert (on_screen(shown, i) - QPoint(x, y)).manhattanLength() <= 2      # the view didn't jump
    a, b, c, _ = shown.site.pins
    assert a.lon < b.lon and b.lat > c.lat                  # right is east, down is south
    assert shown.map._fence[0].polygon().count() == 4       # a closed shape: last joins first
    assert "Fence" in shown.facts.text() and "One patrol" in shown.facts.text()
    shown.b_click.setChecked(False)
    click(shown, 300, 300)
    assert len(shown.site.pins) == 4


def test_dragging_a_pin_moves_it_and_dragging_the_background_adds_nothing(shown):
    square(shown)
    before = [(p.lat, p.lon) for p in shown.site.pins]
    drag(shown, on_screen(shown, 1), QPoint(520, 100))
    after = [(p.lat, p.lon) for p in gps_site.load(shown.path).pins]
    assert after[1][0] > before[1][0] and after[1][1] > before[1][1]            # north-east
    assert [after[i] for i in (0, 2, 3)] == [pytest.approx(before[i], abs=1e-6) for i in (0, 2, 3)]
    assert (on_screen(shown, 1) - QPoint(520, 100)).manhattanLength() <= 2
    drag(shown, QPoint(300, 300), QPoint(360, 340))
    assert len(shown.site.pins) == 4


def test_clicking_a_pin_selects_it_and_a_double_click_adds_one_pin(shown):
    square(shown)
    at = on_screen(shown, 2)
    click(shown, at.x(), at.y())
    assert shown.table.currentRow() == 2 and len(shown.site.pins) == 4
    v = shown.map.viewport()
    QTest.mouseClick(v, Qt.LeftButton, pos=QPoint(300, 200))
    QTest.mouseDClick(v, Qt.LeftButton, pos=QPoint(300, 200))
    assert len(shown.site.pins) == 5


def test_confirm_takes_two_looks_and_any_change_cancels_it(shown):
    square(shown)
    shown.b_confirm.click()
    assert not shown.site.confirmed and "YES" in shown.b_confirm.text()
    shown.b_confirm.click()
    assert gps_site.load(shown.path).confirmed and not shown.b_confirm.isEnabled()
    assert not shown.map.adding                             # a stray click can't change it
    shown.table.item(0, 1).setText("Gate")                  # a name isn't the shape
    assert gps_site.load(shown.path).confirmed
    shown.gap.setValue(20)
    assert not gps_site.load(shown.path).confirmed and "confirming again" in shown.message.text()
    shown.b_confirm.click()
    drag(shown, on_screen(shown, 0), on_screen(shown, 0) - QPoint(30, 30))
    assert "YES" not in shown.b_confirm.text()              # half-way through counts for nothing


def test_crossed_lines_cannot_be_confirmed(shown):
    for x, y in ((150, 150), (450, 450), (450, 150), (150, 450)):
        click(shown, x, y)
    assert "cross" in shown.facts.text() and not shown.b_confirm.isEnabled()


def test_pins_sit_on_the_right_spot_of_the_satellite_picture(page):
    """Even 5 km from where the map started, where two formulas for metres
    would disagree by almost 30 m."""
    from control import tiles
    page.set_home(HOME)
    lat, lon = HOME[0] + 0.045, HOME[1] + 0.045
    x, y = tiles.latlon_to_tile(lat, lon, 17)
    top, left, bottom, right = tiles.tile_local_rect(HOME, 17, int(x), int(y))
    spot = QPointF(left + (right - left) * (x % 1), -(top + (bottom - top) * (y % 1)))
    assert (page.map._to_map(lat, lon) - spot).manhattanLength() < 0.1


def test_satellite_pictures_are_only_asked_for_while_the_page_is_open(app, tmp_path):
    from control.tiles import TileSource
    p = SitePage(str(tmp_path / "s"), TileSource(), str(tmp_path / "t"))
    p.tiles._fetch = lambda key: None
    assert not p.tiles.enabled
    p.show()
    assert p.tiles.enabled
    p.hide()
    assert not p.tiles.enabled


# ---------- the checks and the file upload ----------

def small_site(page):
    for where in ("-20.5, 28.5", "-20.497, 28.5", "-20.497, 28.503", "-20.5, 28.503"):
        add(page, where)


def test_a_swapped_pin_is_explained_and_cant_be_confirmed(page):
    small_site(page)
    add(page, "28.5, -20.4985")
    assert "swapped" in page.facts.text() and not page.b_confirm.isEnabled()


def test_battery_time_is_kept_and_doesnt_undo_confirming(page):
    small_site(page)
    page.b_confirm.click()
    assert "rock dump" in page.message.text()
    page.b_confirm.click()
    assert "--site" in page.status.text()
    page.battery.setValue(4)
    site = gps_site.load(page.path)
    assert site.battery_min == 4 and site.confirmed and "sectors" in page.warnings.text()


def test_far_from_the_drone_is_pointed_out(page):
    small_site(page)
    page.set_home((-20.5, 28.501))
    assert "km from the drone" not in page.warnings.text()
    page.set_home((20.5, 28.501))
    assert "km from the drone" in page.warnings.text()


def test_upload_asks_then_makes_a_new_unconfirmed_site(page, tmp_path, monkeypatch):
    f = tmp_path / "lease.csv"
    f.write_text("lat,lon\n-20.5,28.5\n-20.497,28.5\n-20.497,28.503\n-20.5,28.503\n")
    asked, answers = [], [0]
    monkeypatch.setattr(page, "_pick", lambda title, q, options: asked.append(title) or answers.pop(0))
    monkeypatch.setattr(page, "_ask_text", lambda title, q: "Lease")
    assert page.upload(str(f)) and asked == ["Which map system?"]
    assert page.site.name == "Lease" and len(page.site.pins) == 4 and not page.site.confirmed
    assert "came from lease.csv" in page.warnings.text()
    answers.append(0)
    assert not page.upload(str(f)) and "already a site" in page.message.text()
    answers.append(None)                                        # backed out of the question
    assert not page.upload(str(f)) and len(gps_site.saved_sites(page.folder)) == 1
    answers += [2, 1]                                           # Arc 1950, then the second method
    monkeypatch.setattr(page, "_ask_text", lambda title, q: "Old survey")
    assert page.upload(str(f)) and asked[-1] == "How to convert it" and page.site.gap_m > 15

"""One person in each zone of the sim site, followed all the way through:
Kestrel's zone check -> the log line -> what Kestrel Control shows."""
import os

import pytest

from control import incidents as I
from control import report_export
from control.alerts_log import parse_all
from kestrel_core import config, geometry
from kestrel_core.alerts import Alerts
from kestrel_core.assessment import Assessor, Sighting, TrackHistory

CFG = config.load(os.path.join(os.path.dirname(os.path.dirname(__file__)), "sim", "kestrel_sim.yaml"))
ZONES = {z.name: z for z in CFG.zones}
NIGHT = 23 * 60
# (north, east). In the pit and the strip, swapping the two numbers lands
# outside every zone, so a mix-up can't pass. The fuel store is the same both
# ways round (25-38 each way), so it can't show a mix-up.
PEOPLE = {"pit": (18, 3), "fuel store": (28, 36), "north fence strip": (30, 10)}


def zones_shown(tmp_path, where, log_as=None):
    """(Kestrel's reasons, the report) for one person standing at `where`."""
    h = TrackHistory(1)
    h.add(Sighting(0.0, where))
    a = Assessor(CFG).assess(h, NIGHT)
    n, e = log_as or where
    log = tmp_path / "intrusions.log"
    Alerts(str(log), str(tmp_path), out=lambda s: None).alert(1, a, f"approx {n:.0f} m N, {e:.0f} m E of home")
    ds = I.build(parse_all(log.read_text().splitlines()), CFG.zones)
    return a.reasons, I.make_report(ds, I.Filters())


@pytest.mark.parametrize("zone", PEOPLE)
def test_one_person_in_each_zone(tmp_path, zone):
    reasons, report = zones_shown(tmp_path, PEOPLE[zone])
    assert [z for z in ZONES if any(f"'{z}'" in r for r in reasons)] == [zone]
    assert report.incidents[0].zone_label == zone


@pytest.mark.parametrize("zone", ["pit", "north fence strip"])
def test_swapping_north_and_east_would_be_noticed(tmp_path, zone):
    _, report = zones_shown(tmp_path, PEOPLE[zone][::-1])
    assert report.incidents[0].zone_label == I.NO_ZONE


@pytest.mark.parametrize("zone,where", [("north fence strip", (31.8, 15)), ("pit", (19.7, 5))])
def test_rounding_in_the_log_does_not_lose_the_zone(tmp_path, zone, where):
    """31.8 is logged as 32, which is just off the edge of the strip."""
    assert not geometry.point_in_polygon((round(where[0]), where[1]), ZONES[zone].points)
    _, report = zones_shown(tmp_path, where)
    assert report.incidents[0].zone_label == zone
    out = tmp_path / "r.csv"
    report_export.export_csv(report, str(out))
    assert zone in out.read_text().splitlines()[1].split(",")


def test_the_strip_is_on_the_inside_of_the_perimeters_north_edge():
    strip = ZONES["north fence strip"].points
    assert max(n for n, _ in strip) == max(n for n, _ in CFG.perimeter)
    assert all(geometry.inside_with_margin(p, CFG.perimeter, 0.0) for p in strip)


def test_the_north_fence_runs_along_the_strip_and_stops_at_the_fuel_store():
    a, b = (tuple(p) for p in CFG.behaviour["fences"][0]["points"])
    strip, store = ZONES["north fence strip"].points, ZONES["fuel store"].points
    assert a[0] == b[0] == max(n for n, _ in strip)
    assert a[1] <= min(e for _, e in strip) and max(e for _, e in strip) <= b[1] <= min(e for _, e in store)

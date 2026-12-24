"""Incidents, analysis and export for the REPORTS tab."""
import os
from datetime import datetime

import pytest

from control import incidents as I
from control.alerts_log import Alert, LogTail, Sighting, parse_all, parse_lines
from kestrel_core.config import Zone

NOTE = "For human review: Kestrel only observes and records."
STORE = Zone("store", "restricted", [(60, 60), (90, 60), (90, 90), (60, 90)])
PIT = Zone("pit", "work_area", [(10, 10), (40, 10), (40, 40), (10, 40)])
ZONES = [STORE, PIT]


def alert(t, person, n=None, e=None, level="MEDIUM", reasons="+2 at night", frame=None,
          snap=True, latlon=None, date="2026-12-24"):
    where = "position unknown" if n is None else f"approx {n} m N, {e} m E of home"
    if latlon:
        where += f" (lat {latlon[0]:.6f}, lon {latlon[1]:.6f})"
    parts = [f"{date} {t}", f"ALERT {level}", f"person #{person}", where, reasons]
    if frame is not None:
        parts.append(f"frame {frame}")
    if snap:
        parts.append(f"snapshot snapshots/{t.replace(':', '')}_person{person}_{level}.jpg")
    parts.append(NOTE)
    return " | ".join(parts)


def seen(t, person, n, e, date="2026-12-24"):
    return f"{date} {t} | SEEN | person #{person} | approx {n} m N, {e} m E of home"


def session(t, source="drone", date="2026-12-24"):
    return f"{date} {t} | SESSION | started | config config.yaml | source {source} | link tcp:x:1"


def build(lines, zones=ZONES, reviews=None, photos=None):
    data = parse_all(lines)
    return I.build(data, zones, reviews, (lambda a: photos.get(a.snapshot)) if photos is not None else None)


def incidents(lines, **kw):
    return build(lines, **kw).incidents


# ---------- the log lines ----------

def test_parser_reads_sessions_sightings_and_frames():
    lines = [session("10:00:00", "simulator"), alert("10:00:05", 3, 1, 2, frame=77), seen("10:00:10", 3, 2, 2)]
    d = parse_all(lines)
    assert d.sessions[0].source == "simulator" and "config config.yaml" in d.sessions[0].text
    assert d.alerts[0].frame_no == 77 and d.alerts[0].notes == []
    assert d.sightings[0].person == 3 and d.sightings[0].north_east == (2.0, 2.0)
    alerts, warnings = parse_lines(lines)           # the LIVE view's reader is unchanged
    assert len(alerts) == 1 and warnings == []


def test_tail_reads_new_kinds_and_notices_a_shorter_log(tmp_path):
    log = tmp_path / "intrusions.log"
    log.write_text(session("10:00:00") + "\n" + alert("10:00:05", 3, 1, 2) + "\n")
    tail = LogTail(str(log))
    d = tail.read_new_all()
    assert len(d.sessions) == 1 and len(d.alerts) == 1 and not tail.restarted
    log.write_text(alert("11:00:00", 4, 1, 2) + "\n")
    d = tail.read_new_all()
    assert tail.restarted and len(d.alerts) == 1


# ---------- grouping ----------

def test_alerts_close_in_place_and_time_are_one_incident():
    incs = incidents([alert("10:00:00", 1, 20, 20), alert("10:01:00", 2, 25, 22)])
    assert len(incs) == 1 and incs[0].persons == [1, 2]


def test_alerts_far_apart_are_separate():
    assert len(incidents([alert("10:00:00", 1, 20, 20), alert("10:00:30", 2, 35, 20)])) == 2   # 15 m
    assert len(incidents([alert("10:00:00", 1, 20, 20), alert("10:03:00", 2, 20, 20)])) == 2   # 3 min


def test_incidents_chain():
    incs = incidents([alert("10:00:00", 1, 20, 20), alert("10:01:40", 2, 28, 20), alert("10:03:20", 3, 36, 20)])
    assert len(incs) == 1                       # each within 10 m and 2 min of the one before


def test_two_people_in_the_same_frame_stay_separate():
    lines = [alert("10:00:00", 1, 20, 20, frame=500), alert("10:00:00", 2, 23, 20, frame=500),
             alert("10:00:30", 1, 21, 20, frame=650), alert("10:00:40", 2, 22, 20, frame=800)]
    incs = incidents(lines)
    assert sorted(i.persons for i in incs) == [[1], [2]]


def test_old_lines_without_frames_use_the_same_second():
    incs = incidents([alert("10:00:00", 1, 20, 20), alert("10:00:00", 2, 23, 20)])
    assert len(incs) == 2
    incs = incidents([alert("10:00:00", 1, 20, 20), alert("10:00:01", 2, 23, 20)])
    assert len(incs) == 1


def test_same_tracker_number_joins_even_if_it_moved_far():
    incs = incidents([alert("10:00:00", 1, 0, 0), alert("10:00:20", 1, 40, 0)])
    assert len(incs) == 1


def test_alert_without_a_position_joins_only_its_own_tracker():
    incs = incidents([alert("10:00:00", 1, 20, 20), alert("10:00:10", 1), alert("10:00:15", 9)])
    assert sorted(len(i.alerts) for i in incs) == [1, 2]


def test_sightings_join_their_incident():
    incs = incidents([alert("10:00:00", 1, 20, 20), seen("10:00:05", 1, 21, 20), seen("10:00:10", 1, 22, 20),
                      seen("10:30:00", 1, 50, 50)])       # far later: not this incident
    assert len(incs) == 1 and len(incs[0].sightings) == 2


# ---------- sessions and simulated data ----------

def test_sessions_from_session_lines_gaps_and_exiting():
    lines = [session("08:00:00", "drone"), alert("08:00:10", 1, 5, 5),
             "2026-12-24 08:20:00 | WARNING | exiting; the autopilot continues its return home by itself",
             alert("08:21:00", 2, 5, 5),                    # after exiting: new session
             alert("09:30:00", 3, 5, 5)]                    # 69 min gap: new session
    ds = build(lines)
    assert [s.number for s in ds.sessions] == [1, 2, 3]
    assert ds.sessions[0].source == "drone" and not ds.sessions[0].inferred
    assert ds.sessions[1].inferred
    assert [i.session for i in ds.incidents] == [1, 2, 3]


def test_simulated_marked_from_session_line_or_simulator_location():
    ds = build([session("08:00:00", "simulator"), alert("08:00:10", 1, 5, 5)])
    assert ds.incidents[0].simulated and "simulator" in ds.sessions[0].sim_reason
    ds = build([alert("08:00:10", 1, 5, 5, latlon=(-35.363261, 149.165340))])
    assert ds.incidents[0].simulated and "start point" in ds.sessions[0].sim_reason
    ds = build([session("08:00:00", "drone"), alert("08:00:10", 1, 5, 5, latlon=(-35.363261, 149.165340))])
    assert not ds.incidents[0].simulated            # Kestrel said it was a real drone
    ds = build([alert("08:00:10", 1, 5, 5, latlon=(-17.8, 31.05))])
    assert not ds.incidents[0].simulated


def test_demo_alerts_are_simulated():
    data = parse_all([])
    data.add(Alert("2026-12-24 08:00:00", "LOW", 1, "approx 1 m N, 1 m E of home", ["SIMULATED"],
                   north_east=(1.0, 1.0), simulated=True))
    ds = I.build(data, ZONES)
    assert ds.incidents[0].simulated and ds.sessions[0].simulated


# ---------- movement ----------

def movement(lines):
    return incidents(lines)[0].movement


def test_not_enough_data():
    m = movement([alert("10:00:00", 1, 20, 20)])
    assert m.label == "not enough data" and "1 position" in m.why
    m = movement([alert("10:00:00", 1, 20, 20), seen("10:00:05", 1, 30, 20)])
    assert m.label == "not enough data"             # only 5 s


def test_stationary():
    m = movement([alert("10:00:00", 1, 20, 50), seen("10:00:20", 1, 22, 51), seen("10:00:40", 1, 21, 50)])
    assert m.label == "stationary"


def test_loitering():
    lines = [alert("10:00:00", 1, 50, 0)] + [seen(f"10:00:{s:02d}", 1, 50 + (s % 20) / 2, (s % 15) / 2)
                                            for s in range(5, 60, 5)] + [seen("10:01:05", 1, 52, 8)]
    m = movement(lines)
    assert m.label == "loitering" and m.observed_s >= I.LOITER_S


def test_moving_and_gaps_not_counted():
    lines = [alert("10:00:00", 1, 0, 0), seen("10:00:05", 1, 10, 0), seen("10:00:10", 1, 20, 0),
             seen("10:01:30", 1, 25, 0)]           # 80 s gap: not observed in between
    m = movement(lines)
    assert m.label == "moving" and m.gaps == 1 and "not observed" in m.why
    assert m.distance_m == pytest.approx(20.0)     # the 20 -> 25 m jump is across the gap
    assert m.observed_s == pytest.approx(10.0)
    assert len(m.path) == 2


def test_restricted_zone_from_position_or_reason():
    inc = incidents([alert("10:00:00", 1, 70, 70)])[0]
    assert inc.movement.label == "entering a restricted zone" and inc.restricted == ["store"]
    assert "already inside" in inc.movement.why
    inc = incidents([alert("10:00:00", 1, reasons="+4 inside restricted zone 'fuel store'")])[0]
    assert inc.restricted == ["fuel store"]


# ---------- reviews, filters and analysis ----------

class FakeReviews(dict):
    pass


def test_review_status_of_an_incident():
    lines = [alert("10:00:00", 1, 20, 20), alert("10:00:30", 1, 21, 20, level="HIGH")]
    keys = [a.key for a in parse_all(lines).alerts]
    assert incidents(lines)[0].review == I.REVIEW_NONE
    assert incidents(lines, reviews=FakeReviews({keys[0]: "false"}))[0].review == I.REVIEW_FALSE
    assert incidents(lines, reviews=FakeReviews({keys[0]: "false", keys[1]: "real"}))[0].review == I.REVIEW_REAL


def sample():
    return build([session("08:00:00"),
                  alert("08:10:00", 1, 70, 70, level="HIGH"),           # restricted, HIGH
                  alert("08:30:00", 2, 20, 20),                         # pit, MEDIUM
                  alert("09:15:00", 3, 200, 200, level="LOW"),          # no zone, LOW
                  session("20:00:00", "simulator"),
                  alert("20:05:00", 4, 71, 71, level="HIGH")])


def test_filters():
    ds = sample()
    rep = lambda **kw: [i.persons[0] for i in I.make_report(ds, I.Filters(**kw)).incidents]
    assert rep() == [1, 2, 3, 4]
    assert rep(levels={"HIGH"}) == [1, 4]
    assert rep(zones={"pit"}) == [2]
    assert rep(zones={I.NO_ZONE}) == [3]
    assert rep(sessions={2}) == [4]
    assert rep(start=datetime(2026, 12, 24, 8, 20), end=datetime(2026, 12, 24, 10, 0)) == [2, 3]
    assert rep(reviews={I.REVIEW_REAL}) == []


def test_totals_and_summary_are_counts_from_the_log():
    r = I.make_report(sample(), I.Filters())
    assert r.by_level() == {"LOW": 1, "MEDIUM": 1, "HIGH": 2}
    assert r.by_zone() == {"store": 2, "pit": 1, I.NO_ZONE: 1}
    assert r.by_hour()[8] == 2 and r.by_hour()[20] == 1
    text = " ".join(r.summary())
    assert "4 incidents from 4 alerts across 2 patrol sessions" in text
    assert "2 HIGH, 1 MEDIUM and 1 LOW" in text
    assert "'store' (2)" in text and "1 of these incidents are SIMULATED" in text
    for word in ("intruder", "thief", "suspect", "intent", "stealing", "trying"):
        assert word not in text.lower()


def test_session_changes():
    rows = I.make_report(sample(), I.Filters()).session_changes()
    assert rows[0]["text"] == "first session in this report"
    assert rows[1]["text"].startswith("1 incident, down 2 from 3 in session 1")


def test_hotspots_and_repeat_locations():
    r = I.make_report(sample(), I.Filters())
    top = r.hotspots()[0]
    assert top["count"] == 2 and top["sessions"] == [1, 2]
    assert [c["count"] for c in r.repeat_locations()] == [2]


def test_attention_ranking_leaves_out_false_alarms():
    ds = sample()
    r = I.make_report(ds, I.Filters())
    ranked = [it["incident"].persons[0] for it in r.attention()]
    assert ranked[:2] == [4, 1] or ranked[:2] == [1, 4]
    assert 3 not in ranked                          # LOW with nothing else: score under 15
    first = r.attention()[0]
    assert "HIGH threat level" in first["evidence"] and "not reviewed yet" in first["evidence"]
    key = ds.incidents[0].alerts[0].key
    ds2 = build([session("08:00:00"), alert("08:10:00", 1, 70, 70, level="HIGH")],
                reviews=FakeReviews({key: "false"}))
    assert I.make_report(ds2, I.Filters()).attention() == []


def test_reasons_grouped_by_kind_with_ranges():
    lines = [alert("10:00:00", 1, 0, 0, reasons="+2 moving fast (~3.9 m/s); +2 outside working hours (06:00-18:00)"),
             alert("11:00:00", 2, 0, 0, reasons="+2 moving fast (~6.8 m/s); +2 outside working hours (06:00-18:00)")]
    rs = I.make_report(build(lines), I.Filters()).serious_reasons()
    assert ("moving fast (~3.9\u20136.8 m/s)", 2, 2) in rs
    assert ("outside working hours (06:00-18:00)", 2, 2) in rs


def test_missing_photos_flagged():
    lines = [alert("10:00:00", 1, 20, 20), alert("10:00:30", 1, 21, 20)]
    snaps = [a.snapshot for a in parse_all(lines).alerts]
    inc = incidents(lines, photos={snaps[0]: "/x/a.jpg"})[0]
    assert inc.missing_photos == 1
    assert "1 photo named in the log could not be found" in " ".join(
        I.make_report(build(lines, photos={snaps[0]: "/x/a.jpg"}), I.Filters()).summary())


# ---------- export ----------

qt = pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture(scope="module")
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    a = qt.QApplication.instance() or qt.QApplication([])
    from control import theme
    theme.load_fonts()
    return a


def _photo(path):
    from PySide6.QtGui import QColor, QImage
    img = QImage(64, 48, QImage.Format_RGB32)
    img.fill(QColor("#334455"))
    img.save(str(path))
    return str(path)


def test_csv_export(tmp_path, app):
    import csv
    from control import report_export
    lines = [session("08:00:00", "simulator"), alert("08:10:00", 1, 70, 70, level="HIGH", frame=9),
             seen("08:10:05", 1, 71, 70), alert("08:10:20", 1, 72, 70, level="HIGH")]
    snaps = [a.snapshot for a in parse_all(lines).alerts]
    ds = build(lines, photos={snaps[0]: _photo(tmp_path / "p.jpg")})
    n = report_export.export_csv(I.make_report(ds, I.Filters()), str(tmp_path / "r.csv"))
    rows = list(csv.DictReader(open(tmp_path / "r.csv")))
    assert n == 3 and [r["kind"] for r in rows] == ["alert", "position", "alert"]
    assert rows[0]["photo_file"] == os.path.basename(snaps[0]) and rows[0]["photo_found"] == "yes"
    assert rows[2]["photo_found"] == "MISSING"
    assert rows[0]["simulated"] == "SIMULATED" and rows[0]["zones"] == "store" and rows[0]["frame"] == "9"


def test_pdf_export(tmp_path, app):
    from PySide6.QtPdf import QPdfDocument
    from control import report_export
    lines = [session("08:00:00", "simulator"), alert("08:10:00", 1, 70, 70, level="HIGH"),
             alert("08:10:20", 1, 72, 70, level="HIGH")]
    snaps = [a.snapshot for a in parse_all(lines).alerts]
    ds = build(lines, photos={snaps[0]: _photo(tmp_path / "p.jpg")})
    r = I.make_report(ds, I.Filters(levels={"HIGH", "MEDIUM"}))
    out = tmp_path / "r.pdf"
    report_export.export_pdf(r, str(out), [(0, 0), (100, 0), (100, 100), (0, 100)], ZONES,
                             made_at=datetime(2026, 12, 24, 21, 0))
    assert out.read_bytes()[:4] == b"%PDF"
    pdf = QPdfDocument()
    pdf.load(str(out))
    text = " ".join(pdf.getAllText(p).text() for p in range(pdf.pageCount()))
    flat = text.replace(" ", "")
    assert "ALLDATAINTHISREPORTISSIMULATED" in flat.upper()
    assert "MADE24Dec202621:00" in flat
    assert "PHOTOMISSING" in flat and os.path.basename(snaps[1]) in text
    assert "HIGH,MEDIUM" in flat or "MEDIUM,HIGH" in flat        # the filters used
    assert "Incident1" in flat and "Hotspots" in flat and "Changesbetweensessions" in flat


def test_a_logged_session_is_not_split_by_a_quiet_spell():
    ds = build([session("08:00:00"), alert("08:10:00", 1, 5, 5), alert("09:30:00", 2, 5, 5)])
    assert len(ds.sessions) == 1

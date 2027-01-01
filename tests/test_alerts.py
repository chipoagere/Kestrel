"""Tests for the log lines reports rely on."""
from kestrel_core.alerts import Alerts

def test_session_and_seen_lines(tmp_path):
    out = []
    a = Alerts(str(tmp_path / "i.log"), str(tmp_path / "s"), out.append)
    a.session("config sim/kestrel_sim.yaml | source simulator | link tcp:127.0.0.1:5762")
    a.seen(5, "approx 1 m N, 2 m E of home")
    lines = (tmp_path / "i.log").read_text().splitlines()
    assert lines[0].endswith("| SESSION | started | config sim/kestrel_sim.yaml | source simulator | link tcp:127.0.0.1:5762")
    assert lines[1].endswith("| SEEN | person #5 | approx 1 m N, 2 m E of home")
    assert len(out) == 1                       # SEEN isn't printed


def test_session_note_marks_the_simulator():
    import kestrel
    class C: connection = "tcp:127.0.0.1:5762"
    assert "source simulator" in kestrel.session_note("sim/kestrel_sim.yaml", C())
    assert "source drone" in kestrel.session_note("config.yaml", C())


def test_old_positions_leave_the_log_and_nothing_else_does(tmp_path):
    from kestrel_core.alerts import delete_old_sightings
    import time
    log = tmp_path / "i.log"
    old, new = "2026-01-01 10:00:00", "2026-03-01 10:00:00"
    keep = [f"{old} | ALERT HIGH | person #1 | approx 1 m N | SEEN | why", f"{old} | WARNING | x", "odd \xe9 line",
            f"{new} | SEEN | person #1 | approx 3 m N"]
    log.write_bytes("\n".join([f"{old} | SEEN | person #1 | approx 2 m N", *keep, ""]).encode("latin-1"))
    now = time.mktime(time.strptime("2026-03-02", "%Y-%m-%d"))
    assert delete_old_sightings(str(log), 30, now) == 1
    assert log.read_bytes() == "\n".join([*keep, ""]).encode("latin-1")
    assert delete_old_sightings(str(log), 30, now) == 0
    assert delete_old_sightings(str(tmp_path / "none.log"), 30, now) == 0

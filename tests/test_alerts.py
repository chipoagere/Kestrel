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

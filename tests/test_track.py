"""Recording where the drone was, and finding it again."""
import time
from datetime import datetime

from kestrel_core import track
from kestrel_core.flight import Telemetry

T0 = datetime(2026, 12, 26, 12, 0, 0).timestamp()


def _s(dt, north=0.0, **kw):
    v = dict(t=T0 + dt, north=north, east=2.0, alt=10.0, heading=90.0, battery=80.0, armed=True, mode="GUIDED")
    v.update(kw)
    return track.Sample(**v)


def test_line_round_trip():
    for s in (_s(0, -3.25), _s(1, battery=None, armed=False, mode="")):
        assert track.parse_line(track.format_line(s)) == s
    assert track.parse_line("rubbish") is None and track.parse_line("a,b,c,d,e,f,g,h") is None


def test_recorder_once_a_second_and_only_fresh_positions(tmp_path):
    r = track.Recorder(str(tmp_path / "tracks"))
    r.record(Telemetry())                                              # no position yet
    r.record(Telemetry(t_position=time.monotonic() - 10))              # stopped updating
    store = track.TrackStore(str(tmp_path / "tracks"))
    assert store.days() == []
    for _ in range(3):
        r.record(Telemetry(north=5, t_position=time.monotonic()))
    assert len(store.days()) == 1 and len(store.day(store.days()[0])) == 1
    assert store.at(time.time()).north == 5


def test_recorder_failure_is_reported_once_and_never_raised(tmp_path):
    (tmp_path / "tracks").write_text("a file, not a folder")
    warnings = []
    r = track.Recorder(str(tmp_path / "tracks"), warn=warnings.append)
    for _ in range(2):
        r._last = 0.0
        r.record(Telemetry(t_position=time.monotonic()))
    assert len(warnings) == 1


def test_position_at_a_time_and_gaps():
    st = track.TrackStore(None)
    for dt in (0, 1, 2, 60, 61):
        st.add(_s(dt, north=dt))
    assert st.at(T0 + 1.2).north == 1
    assert st.at(T0 + 30) is None                       # not recorded: no guess
    assert st.nearest(T0 + 40).north == 60
    assert [len(r) for r in st.path(T0 + 61, 120)] == [3, 2]
    assert st.at(T0 + 86400 * 3) is None and st.nearest(T0 + 86400 * 3) is None


def test_clock_set_back_keeps_order():
    st = track.TrackStore(None)
    for dt in (10, 11, 5):
        st.add(_s(dt, north=dt))
    assert st.at(T0 + 5).north == 5 and st.at(T0 + 11).north == 11


def test_reader_follows_a_growing_file_and_waits_for_whole_lines(tmp_path):
    st = track.TrackStore(str(tmp_path))
    d = track.day_of(T0)
    p = tmp_path / f"{d}.csv"
    line = track.format_line(_s(1, north=7))
    p.write_text(track.format_line(_s(0)) + line[:12])
    assert len(st.day(d)) == 1
    with open(p, "a") as f:
        f.write(line[12:])
    assert [s.north for s in st.day(d)] == [0, 7]

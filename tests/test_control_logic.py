"""Kestrel Control logic that needs no display: log parsing, reviews,
the watch-only guard, demo data and map maths."""
import io
import os
import json

import pytest
from pymavlink import mavutil

from control import alerts_log, demo, geo, link
from control.reviews import Reviews
from kestrel_core.flight import Telemetry

HIGH = ("2026-12-15 20:19:41 | ALERT HIGH | person #1 | approx 0 m N, 5 m E of home "
        "(lat -35.363261, lon 149.165293) | +0 PPE unknown (no PPE model loaded); "
        "+2 outside working hours (06:00-18:00); +2 moving fast (~6.8 m/s) | "
        "snapshot snapshots/20261215-201941_person1_HIGH.jpg | "
        "For human review: Kestrel only observes and records.")
UNKNOWN_POS = ("2026-12-15 20:19:18 | ALERT MEDIUM | person #12 | position unknown | "
               "+2 at night | lost from view | For human review: Kestrel only observes and records.")
WARN = "2026-12-16 15:31:01 | WARNING | returning home: operator stop"


# ---------- intrusions.log ----------

def test_parse_full_alert():
    a = alerts_log.parse_line(HIGH)
    assert a.level == "HIGH" and a.person == 1
    assert a.reasons[1] == "+2 outside working hours (06:00-18:00)" and len(a.reasons) == 3
    assert a.snapshot == "snapshots/20261215-201941_person1_HIGH.jpg"
    assert a.north_east == (0.0, 5.0)
    assert a.lat_lon == (-35.363261, 149.165293)
    assert a.notes == []


def test_parse_alert_without_position_keeps_note():
    a = alerts_log.parse_line(UNKNOWN_POS)
    assert a.level == "MEDIUM" and a.person == 12
    assert a.north_east is None and a.snapshot is None
    assert a.notes == ["lost from view"]


def test_negative_positions():
    a = alerts_log.parse_line(HIGH.replace("approx 0 m N, 5 m E", "approx -12 m N, -3 m E"))
    assert a.north_east == (-12.0, -3.0)


@pytest.mark.parametrize("line", ["", "garbage", "2026 | ALERT EXTREME | person #1 | x | y",
                                  "2026 | ALERT HIGH | someone | x | y", "2026 | ALERT HIGH | person #1"])
def test_bad_lines_are_skipped(line):
    assert alerts_log.parse_line(line) is None


def test_parse_lines_splits_alerts_and_warnings():
    alerts, warnings = alerts_log.parse_lines([WARN, HIGH, "junk", UNKNOWN_POS])
    assert [a.person for a in alerts] == [1, 12]
    assert warnings[0].text == "returning home: operator stop"


def test_alert_keys_differ_by_time_and_level():
    a = alerts_log.parse_line(HIGH)
    b = alerts_log.parse_line(HIGH.replace("ALERT HIGH", "ALERT MEDIUM"))
    assert a.key != b.key


def test_log_tail_reads_only_new_and_waits_for_whole_lines(tmp_path):
    p = tmp_path / "intrusions.log"
    p.write_text(WARN + "\n" + HIGH + "\n")
    tail = alerts_log.LogTail(str(p))
    alerts, warnings = tail.read_new()
    assert len(alerts) == 1 and len(warnings) == 1
    assert tail.read_new() == ([], [])
    with open(p, "a") as f:
        f.write(UNKNOWN_POS[:40])           # Kestrel mid-write
    assert tail.read_new() == ([], [])
    with open(p, "a") as f:
        f.write(UNKNOWN_POS[40:] + "\n")
    alerts, _ = tail.read_new()
    assert [a.person for a in alerts] == [12]


def test_log_tail_restarts_when_file_shrinks(tmp_path):
    p = tmp_path / "intrusions.log"
    p.write_text(HIGH + "\n" + HIGH + "\n")
    tail = alerts_log.LogTail(str(p))
    tail.read_new()
    p.write_text(UNKNOWN_POS + "\n")
    alerts, _ = tail.read_new()
    assert [a.person for a in alerts] == [12]


def test_log_tail_missing_file(tmp_path):
    assert alerts_log.LogTail(str(tmp_path / "nope.log")).read_new() == ([], [])


def test_resolve_snapshot(tmp_path):
    a = alerts_log.parse_line(HIGH)
    snaps = tmp_path / "snapshots"
    snaps.mkdir()
    assert alerts_log.resolve_snapshot(a, str(tmp_path), str(snaps)) is None
    (snaps / "20261215-201941_person1_HIGH.jpg").write_bytes(b"x")
    assert alerts_log.resolve_snapshot(a, str(tmp_path), str(snaps)).endswith("HIGH.jpg")
    # Found by name in snapshot_dir even if Kestrel ran from another folder
    other = tmp_path / "elsewhere"
    other.mkdir()
    assert alerts_log.resolve_snapshot(a, str(other), str(snaps)) is not None


# ---------- reviews ----------

def test_reviews_save_and_reload(tmp_path):
    path = tmp_path / "reviews.jsonl"
    a = alerts_log.parse_line(HIGH)
    r = Reviews(str(path))
    r.set(a, "real")
    r.set(a, "false")                      # changed mind: latest wins, history kept
    assert len(path.read_text().splitlines()) == 2
    rec = json.loads(path.read_text().splitlines()[-1])
    assert rec["verdict"] == "false" and rec["level"] == "HIGH"
    again = Reviews(str(path))
    assert again.get(a.key) == "false"
    assert again.counts() == {"real": 0, "false": 1}


def test_reviews_skip_damaged_lines(tmp_path):
    path = tmp_path / "reviews.jsonl"
    path.write_text('{"alert": "k", "verdict": "real"}\nnot json\n{"alert": "j", "verdict": "maybe"}\n')
    r = Reviews(str(path))
    assert r.get("k") == "real" and r.get("j") is None


def test_reviews_reject_unknown_verdict(tmp_path):
    with pytest.raises(ValueError):
        Reviews(str(tmp_path / "r.jsonl")).set(alerts_log.parse_line(HIGH), "maybe")


def test_reviews_in_memory_writes_nothing(tmp_path):
    r = Reviews(None)
    r.set(alerts_log.parse_line(HIGH), "real")
    assert r.counts()["real"] == 1
    assert list(tmp_path.iterdir()) == []


# ---------- watch-only guard ----------

def _guarded_mav():
    mav = mavutil.mavlink.MAVLink(io.BytesIO(), srcSystem=254)
    link.guard_mav(mav)
    return mav


def test_guard_allows_stream_request():
    mav = _guarded_mav()
    mav.request_data_stream_send(1, 0, mavutil.mavlink.MAV_DATA_STREAM_ALL, 4, 1)
    assert mav.file.getvalue()


@pytest.mark.parametrize("send", [
    lambda m: m.command_long_send(1, 1, mavutil.mavlink.MAV_CMD_COMPONENT_ARM_DISARM, 0, 1, 0, 0, 0, 0, 0, 0),
    lambda m: m.command_long_send(1, 1, mavutil.mavlink.MAV_CMD_NAV_RETURN_TO_LAUNCH, 0, 0, 0, 0, 0, 0, 0, 0),
    lambda m: m.set_mode_send(1, 1, 4),
    lambda m: m.set_position_target_local_ned_send(0, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    lambda m: m.heartbeat_send(6, 8, 0, 0, 0),  # see link.py: heartbeats could mask the GCS failsafe
    lambda m: m.mission_count_send(1, 1, 3),
])
def test_guard_blocks_everything_else(send):
    mav = _guarded_mav()
    with pytest.raises(link.WatchOnlyViolation):
        send(mav)
    assert mav.file.getvalue() == b""      # nothing reached the wire


def test_guard_is_idempotent():
    mav = _guarded_mav()
    link.guard_mav(mav)
    with pytest.raises(link.WatchOnlyViolation):
        mav.set_mode_send(1, 1, 4)


def test_link_health():
    assert link.link_health(100.0, 0.0) == "lost"
    assert link.link_health(100.0, 99.0) == "ok"
    assert link.link_health(100.0, 95.0) == "stale"
    assert link.link_health(100.0, 80.0) == "lost"


def _msg(kind, src=1, **fields):
    m = mavutil.mavlink
    enc = m.MAVLink(io.BytesIO(), srcSystem=src)
    factory = {
        "HEARTBEAT": lambda: m.MAVLink_heartbeat_message(**fields),
        "GLOBAL_POSITION_INT": lambda: m.MAVLink_global_position_int_message(**fields),
        "LOCAL_POSITION_NED": lambda: m.MAVLink_local_position_ned_message(**fields),
        "SYS_STATUS": lambda: m.MAVLink_sys_status_message(**fields),
    }[kind]
    msg = factory()
    msg.pack(enc)
    return enc.parse_char(msg.get_msgbuf())  # round-trip so srcSystem is set


def test_apply_message_updates_telemetry():
    m = mavutil.mavlink
    t = Telemetry()
    hb = _msg("HEARTBEAT", type=m.MAV_TYPE_QUADROTOR, autopilot=m.MAV_AUTOPILOT_ARDUPILOTMEGA,
              base_mode=m.MAV_MODE_FLAG_SAFETY_ARMED | m.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED,
              custom_mode=4, system_status=4, mavlink_version=3)
    link.apply_message(t, hb, 5.0, 1)
    assert t.armed and t.mode == "GUIDED" and t.t_heartbeat == 5.0
    link.apply_message(t, _msg("GLOBAL_POSITION_INT", time_boot_ms=0, lat=-353632610, lon=1491652930,
                               alt=0, relative_alt=12500, vx=0, vy=0, vz=0, hdg=0), 5.0, 1)
    assert t.alt == 12.5 and t.lat == pytest.approx(-35.363261)
    link.apply_message(t, _msg("LOCAL_POSITION_NED", time_boot_ms=0, x=3.0, y=-4.0, z=0,
                               vx=0, vy=0, vz=0), 5.0, 1)
    assert (t.north, t.east) == (3.0, -4.0)


def test_apply_message_ignores_other_systems_and_gcs():
    m = mavutil.mavlink
    t = Telemetry()
    other = _msg("HEARTBEAT", src=2, type=m.MAV_TYPE_QUADROTOR, autopilot=m.MAV_AUTOPILOT_ARDUPILOTMEGA,
                 base_mode=m.MAV_MODE_FLAG_SAFETY_ARMED, custom_mode=4, system_status=4, mavlink_version=3)
    gcs = _msg("HEARTBEAT", src=1, type=m.MAV_TYPE_GCS, autopilot=m.MAV_AUTOPILOT_INVALID,
               base_mode=0, custom_mode=0, system_status=0, mavlink_version=3)
    link.apply_message(t, other, 1.0, 1)
    link.apply_message(t, gcs, 1.0, 1)
    assert not t.armed and t.t_heartbeat == 0.0


class _FakeConn:
    """Stands in for a pymavlink connection; records what the link sends."""
    def __init__(self, messages):
        self.mav = mavutil.mavlink.MAVLink(io.BytesIO(), srcSystem=254)
        self._messages = list(messages)
        self.closed = False

    def recv_match(self, blocking=True, timeout=0.5):
        return self._messages.pop(0) if self._messages else None

    def close(self):
        self.closed = True


def test_watch_link_connects_as_viewer_and_only_requests_streams():
    m = mavutil.mavlink
    hb = _msg("HEARTBEAT", type=m.MAV_TYPE_QUADROTOR, autopilot=m.MAV_AUTOPILOT_ARDUPILOTMEGA,
              base_mode=0, custom_mode=0, system_status=3, mavlink_version=3)
    seen = {}

    def fake_connect(address, **kw):
        seen.update(kw, address=address)
        seen["conn"] = _FakeConn([hb] * 20)
        return seen["conn"]

    wl = link.WatchLink("tcp:10.0.0.9:5763", connect=fake_connect)
    wl.start()
    import time
    for _ in range(50):
        if wl.target_system == 1:
            break
        time.sleep(0.02)
    wl.stop()
    assert seen["address"] == "tcp:10.0.0.9:5763"
    assert seen["source_system"] == link.VIEWER_SYSID != 255
    assert seen["conn"].mav._kestrel_watch_only
    assert wl.target_system == 1 and seen["conn"].closed


# ---------- demo ----------

SQUARE = [(0.0, 0.0), (30.0, 0.0), (30.0, 30.0), (0.0, 30.0)]


def test_demo_drone_follows_perimeter():
    d = demo.DemoDrone(SQUARE)
    t0 = d.at(0)
    assert (t0.north, t0.east) == (0.0, 0.0) and t0.heading_deg == 0.0
    t5 = d.at(5)                           # 15 m along the first side
    assert (t5.north, t5.east) == pytest.approx((15.0, 0.0))
    t12 = d.at(12)                         # 36 m: 6 m along the second side
    assert (t12.north, t12.east) == pytest.approx((30.0, 6.0))
    assert t12.heading_deg == pytest.approx(90.0)
    assert d.at(40).north == pytest.approx(d.at(0).north)  # 120 m = one lap
    assert "SIM" in t0.mode and d.at(300).battery_pct < t0.battery_pct


def test_demo_drone_needs_a_route():
    with pytest.raises(ValueError):
        demo.DemoDrone([(0, 0)])


def test_demo_alerts_are_marked_and_timed():
    gen = demo.DemoAlerts(SQUARE, every_s=10, seed=1)
    assert gen.due(1) == []
    first = gen.due(3)
    assert len(first) == 1
    a = first[0]
    assert a.simulated and a.reasons[0] == "SIMULATED" and a.snapshot is None
    assert a.level in ("LOW", "MEDIUM", "HIGH") and a.north_east is not None
    assert len(gen.due(25)) == 2           # 13 s and 23 s
    assert alerts_log.parse_line(a.where) is None  # never looks like a log line


# ---------- map maths ----------

def test_to_scene_north_up():
    assert geo.to_scene(10, 3) == (3, -10)


def test_bounds_include_home_and_margin():
    x, y, w, h = geo.bounds([(30, 40)], margin=5, min_size=1)
    assert (x, y, w, h) == (-5, -35, 50, 40)


def test_bounds_minimum_size():
    _, _, w, h = geo.bounds([(1, 1)], margin=0, min_size=40)
    assert w == 40 and h == 40


@pytest.mark.parametrize("span,step", [(40, 5), (100, 20), (8, 1), (900, 200)])
def test_grid_step(span, step):
    assert geo.grid_step(span) == step


def test_trail_skips_hover_and_caps_length():
    tr = geo.Trail(max_points=3, min_step_m=1.0)
    assert tr.add(0, 0) and not tr.add(0.2, 0.2)
    for i in range(1, 6):
        tr.add(i * 2, 0)
    assert len(tr.points) == 3 and tr.points[-1] == (10, 0)


def test_default_address_is_the_reconnectable_mavproxy_port():
    assert link.DEFAULT_ADDRESS == "tcp:127.0.0.1:5770"
    with open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "start_sim.sh")) as f:
        assert "--out=tcpin:0.0.0.0:5770" in f.read()      # the sim really offers it


def test_silent_connection_is_dropped_with_a_reason(monkeypatch):
    monkeypatch.setattr(link, "FIRST_HEARTBEAT_S", 0.05)
    wl = link.WatchLink("tcp:x:1", connect=lambda *a, **k: _FakeConn([]))
    conn = _FakeConn([])
    with pytest.raises(ConnectionError, match="no data"):
        wl._listen(conn)


def test_exe_finds_kestrel_inside_wsl(tmp_path, monkeypatch):
    import control.__main__ as main
    exe_dir = tmp_path / "dist"
    exe_dir.mkdir()
    kdir = tmp_path / "wsl" / "Ubuntu" / "home" / "someone" / "kestrel"
    kdir.mkdir(parents=True)
    (kdir / "intrusions.log").write_text("")
    monkeypatch.setattr(main, "FROZEN", True)
    monkeypatch.setattr(main, "BASE_DIR", str(exe_dir))
    monkeypatch.setattr(main, "WSL_ROOTS", (str(tmp_path / "wsl"),))
    assert main.find_kestrel_dir() == str(kdir)
    args = main.parse_args([], str(kdir))
    assert args.log == str(kdir / "intrusions.log") and args.snapshots == str(kdir / "snapshots")
    assert args.settings == str(exe_dir / "kestrel_control.yaml")     # settings stay per computer
    assert args.config == str(kdir / "config.yaml")
    (exe_dir / "config.yaml").write_text("")
    assert main.parse_args([], str(kdir)).config == str(exe_dir / "config.yaml")  # a local copy wins
    (exe_dir / "intrusions.log").write_text("")
    assert main.find_kestrel_dir() == str(exe_dir)                    # evidence next to the exe wins


def test_not_frozen_uses_the_repo(monkeypatch):
    import control.__main__ as main
    monkeypatch.setattr(main, "FROZEN", False)
    assert main.find_kestrel_dir() == main.BASE_DIR


def test_no_link_says_what_to_do():
    refused = ConnectionRefusedError(111, "Connection refused")
    assert "start_sim.sh" in link.explain_failure(refused, link.DEFAULT_ADDRESS)
    other = link.explain_failure(refused, "tcp:10.0.0.9:5763")
    assert "10.0.0.9" in other and "start_sim" not in other     # a real drone isn't the sim
    assert "other Kestrel Control window" in link.explain_failure(
        link.SilentConnection("no data"), link.DEFAULT_ADDRESS)


@pytest.mark.parametrize("typed,address", [
    ("", "tcp:127.0.0.1:5770"), (" 5762 ", "tcp:127.0.0.1:5762"), ("10.0.0.5:5770", "tcp:10.0.0.5:5770"),
    ("udp:0.0.0.0:14550", "udp:0.0.0.0:14550"), ("/dev/ttyUSB0,57600", "/dev/ttyUSB0,57600"), ("COM3", "COM3")])
def test_addresses_people_type(typed, address):
    from control.link import clean_address
    assert clean_address(typed) == address


@pytest.mark.parametrize("typed", ["banana", "tcp:5770", "tcp:127.0.0.1:99999", "0", "flight.log", "tcp:a b:1"])
def test_things_that_are_not_addresses(typed):
    from control.link import clean_address
    with pytest.raises(ValueError):
        clean_address(typed)


def test_drone_with_rare_heartbeats_stays_connected():
    """At 7% simulator speed heartbeats are 14 s apart but other data keeps coming."""
    from types import SimpleNamespace
    from control.link import apply_message, link_health
    from kestrel_core.flight import Telemetry
    def attitude(system):
        return SimpleNamespace(get_type=lambda: "ATTITUDE", get_srcSystem=lambda: system, yaw=0.0)
    t = Telemetry()
    apply_message(t, attitude(1), 1.0, 1)
    assert link_health(1.0, t.t_heartbeat) == "lost"       # the first heartbeat still has to come
    t.t_heartbeat = 10.0
    apply_message(t, attitude(1), 23.0, 1)
    assert link_health(24.0, t.t_heartbeat) == "ok"
    apply_message(t, attitude(255), 60.0, 1)               # somebody else's data doesn't count
    assert link_health(60.0, t.t_heartbeat) == "lost"

"""Gimbal command and pitch feedback, with a fake MAVLink link."""
import math
from types import SimpleNamespace

from pymavlink import mavutil

from kestrel_core.config import Config
from kestrel_core.flight import Flight
from kestrel_core.safety import SafetyGate

mavlink = mavutil.mavlink


class FakeMav:
    def __init__(self):
        self.sent = []

    def command_long_send(self, sysid, compid, cmd, conf, *params):
        self.sent.append((cmd, params))


class Msg(SimpleNamespace):
    def __init__(self, kind, **kw):
        super().__init__(**kw)
        self._kind = kind

    def get_type(self):
        return self._kind


def make_flight():
    logs = []
    f = Flight("tcp:x:1", SafetyGate(Config()), log=logs.append)
    f.m = SimpleNamespace(mav=FakeMav(), target_system=1, target_component=1)
    return f, logs


def quat_for_pitch(deg):
    p = math.radians(deg) / 2
    return [math.cos(p), 0.0, math.sin(p), 0.0]


def test_point_gimbal_uses_gimbal_manager_pitchyaw():
    f, _ = make_flight()
    f.point_gimbal(-45)
    cmd, params = f.m.mav.sent[-1]
    assert cmd == mavlink.MAV_CMD_DO_GIMBAL_MANAGER_PITCHYAW
    assert params[0] == -45 and params[1] == 0
    assert params[4] == 0 and params[6] == 0      # body-frame yaw, primary gimbal
    assert f.telemetry().gimbal_pitch_deg == -45


def test_falls_back_to_mount_control_if_unsupported():
    f, _ = make_flight()
    f.point_gimbal(-45)
    f._handle(Msg("COMMAND_ACK", command=mavlink.MAV_CMD_DO_GIMBAL_MANAGER_PITCHYAW,
                  result=mavlink.MAV_RESULT_UNSUPPORTED), 0.0)
    cmd, params = f.m.mav.sent[-1]
    assert cmd == mavlink.MAV_CMD_DO_MOUNT_CONTROL and params[0] == -45


def test_refused_command_makes_pitch_unknown_and_warns_once():
    f, logs = make_flight()
    f.point_gimbal(-45)
    for _ in range(2):
        f._handle(Msg("COMMAND_ACK", command=mavlink.MAV_CMD_DO_GIMBAL_MANAGER_PITCHYAW,
                      result=mavlink.MAV_RESULT_FAILED), 0.0)
    assert f.telemetry().gimbal_pitch_deg is None
    assert sum("MNT1_TYPE" in m for m in logs) == 1
    f._handle(Msg("COMMAND_ACK", command=mavlink.MAV_CMD_DO_GIMBAL_MANAGER_PITCHYAW,
                  result=mavlink.MAV_RESULT_ACCEPTED), 0.0)
    assert f.telemetry().gimbal_pitch_deg == -45


def test_reported_pitch_wins_and_includes_drone_tilt():
    import time
    f, _ = make_flight()
    f.point_gimbal(-45)
    # Drone nose down 5 deg; servo driven to -40 relative to the body.
    f._handle(Msg("ATTITUDE", yaw=0.0, pitch=math.radians(-5)), time.monotonic())
    f._handle(Msg("GIMBAL_DEVICE_ATTITUDE_STATUS", q=quat_for_pitch(-40)), time.monotonic())
    assert math.isclose(f.telemetry().gimbal_pitch_deg, -45, abs_tol=1e-6)
    # Still moving there: the estimate must use where it is, not the target.
    f._handle(Msg("ATTITUDE", yaw=0.0, pitch=0.0), time.monotonic())
    f._handle(Msg("GIMBAL_DEVICE_ATTITUDE_STATUS", q=quat_for_pitch(-10)), time.monotonic())
    assert math.isclose(f.telemetry().gimbal_pitch_deg, -10, abs_tol=1e-6)


def test_stale_report_falls_back_to_command():
    f, _ = make_flight()
    f.point_gimbal(-45)
    f._handle(Msg("GIMBAL_DEVICE_ATTITUDE_STATUS", q=quat_for_pitch(-10)), -100.0)
    assert f.telemetry().gimbal_pitch_deg == -45

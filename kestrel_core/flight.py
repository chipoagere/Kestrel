"""
Everything that talks MAVLink to the autopilot lives here.

One background thread reads every incoming message and keeps the latest
telemetry, so the mission never blocks waiting for a message. The old
patrol.py froze for 12 s during each scan because it slept instead of
reading, which also paused its battery checks.

Every position target goes through the SafetyGate first. If the gate says
no, the command is never sent.
"""
from __future__ import annotations

import copy
import math
import threading
import time
from dataclasses import dataclass

from pymavlink import mavutil

from .safety import SafetyGate

mavlink = mavutil.mavlink

# type_mask bits for SET_POSITION_TARGET_LOCAL_NED: a set bit means "ignore".
# Bits 3-8 (velocity, acceleration) are always ignored; we send positions only.
_IGNORE_VEL_ACC = 0b000111111000
_IGNORE_YAW = 1 << 10
_IGNORE_YAW_RATE = 1 << 11


@dataclass
class Telemetry:
    north: float = 0.0
    east: float = 0.0
    alt: float = 0.0                       # metres above home
    heading_deg: float = 0.0               # 0 = north, clockwise
    lat: float | None = None
    lon: float | None = None
    battery_pct: float | None = None
    armed: bool = False
    mode: str = ""
    # Camera pitch relative to the horizon (0 level, -90 straight down), or
    # None when the gimbal refused our command and isn't reporting an angle,
    # so nobody estimates ground positions from a pitch it isn't at.
    gimbal_pitch_deg: float | None = 0.0
    # Seconds on the drone's own clock. In the simulator this is simulator
    # time, which can run much slower than this computer's clock.
    t_boot: float | None = None
    t_position: float = 0.0                # monotonic time of last update
    t_battery: float = 0.0
    t_heartbeat: float = 0.0


class FlightError(RuntimeError):
    pass


class Flight:
    def __init__(self, url: str, gate: SafetyGate, log=print):
        self.url = url
        self.gate = gate
        self.log = log
        self.m = None
        self._tel = Telemetry()
        self._tel_lock = threading.Lock()
        # pymavlink isn't designed for two threads sending at once (they
        # share a packet sequence counter), so all sends take this lock.
        self._send_lock = threading.Lock()
        self._stop = threading.Event()
        self._reader: threading.Thread | None = None
        self._commanded_pitch = 0.0
        self._gimbal_ok = True            # False once the autopilot rejects a pitch command
        self._gimbal_legacy = False       # autopilot lacks the gimbal-manager command
        self._gimbal_warned = False
        self._measured_pitch: tuple[float, float] | None = None  # (pitch vs horizon, time)
        self._vehicle_pitch_deg = 0.0
        # For loading the backup fence into the autopilot:
        self._params: dict[str, tuple[float, int]] = {}     # name -> (value, type), as last reported
        self._fence_points: list[tuple[float, float]] = []
        self._fence_answer: int | None = None
        self._before: dict[str, float] = {}                 # its fence settings before we changed them

    # ---------- connection and telemetry ----------

    def connect(self, timeout: float = 60) -> None:
        # source_system 255 is the standard ground-station ID (SYSID_MYGCS),
        # so ArduPilot's GCS failsafe treats our heartbeat as "the operator
        # link is alive".
        self.m = mavutil.mavlink_connection(
            self.url, source_system=255,
            source_component=mavlink.MAV_COMP_ID_ONBOARD_COMPUTER)
        if self.m.wait_heartbeat(timeout=timeout) is None:
            raise FlightError(f"no heartbeat from the drone on {self.url} within {timeout:g} s")
        self.m.mav.request_data_stream_send(
            self.m.target_system, self.m.target_component,
            mavlink.MAV_DATA_STREAM_ALL, 10, 1)
        self._reader = threading.Thread(target=self._read_loop, name="mavlink-reader", daemon=True)
        self._reader.start()
        self.log(f"Connected to drone (system {self.m.target_system}) on {self.url}")

    def close(self) -> None:
        self._stop.set()
        if self._reader:
            self._reader.join(timeout=2)
        if self.m:
            self.m.close()

    def telemetry(self) -> Telemetry:
        with self._tel_lock:
            t = copy.copy(self._tel)
        # Prefer what the gimbal reports; fall back to what we asked for, but
        # only if the autopilot accepted it (with no mount configured it
        # refuses, and the camera stays wherever it was).
        measured = self._measured_pitch
        if measured and time.monotonic() - measured[1] < 1.0:
            t.gimbal_pitch_deg = measured[0]
        elif self._gimbal_ok:
            t.gimbal_pitch_deg = self._commanded_pitch
        else:
            t.gimbal_pitch_deg = None
        return t

    def _read_loop(self) -> None:
        last_hb = 0.0
        while not self._stop.is_set():
            now = time.monotonic()
            if now - last_hb >= 1.0:
                # Our heartbeat tells the autopilot this program is alive.
                self._send(lambda: self.m.mav.heartbeat_send(
                    mavlink.MAV_TYPE_ONBOARD_CONTROLLER, mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0))
                last_hb = now
            try:
                msg = self.m.recv_match(blocking=True, timeout=0.2)
            except Exception as e:  # a broken link must not kill the reader
                self.log(f"MAVLink read error: {e}")
                time.sleep(0.5)
                continue
            if msg is not None:
                self._handle(msg, time.monotonic())

    def _handle(self, msg, now: float) -> None:
        kind = msg.get_type()
        with self._tel_lock:
            t = self._tel
            if kind == "HEARTBEAT":
                # Only the autopilot's heartbeat, not other ground stations'.
                if msg.get_srcSystem() == self.m.target_system and msg.type != mavlink.MAV_TYPE_GCS \
                        and msg.autopilot != mavlink.MAV_AUTOPILOT_INVALID:
                    t.armed = bool(msg.base_mode & mavlink.MAV_MODE_FLAG_SAFETY_ARMED)
                    t.mode = mavutil.mode_string_v10(msg)
                    t.t_heartbeat = now
            elif kind == "LOCAL_POSITION_NED":
                t.north, t.east = msg.x, msg.y
                t.t_boot = msg.time_boot_ms / 1000
                t.t_position = now
            elif kind == "GLOBAL_POSITION_INT":
                t.alt = msg.relative_alt / 1000
                t.lat, t.lon = msg.lat / 1e7, msg.lon / 1e7
            elif kind == "ATTITUDE":
                t.heading_deg = math.degrees(msg.yaw) % 360
                self._vehicle_pitch_deg = math.degrees(msg.pitch)
            elif kind == "SYS_STATUS":
                if msg.battery_remaining != -1:
                    t.battery_pct = msg.battery_remaining
                    t.t_battery = now
            elif kind == "BATTERY_STATUS":
                # Fallback for autopilots that leave SYS_STATUS's field at -1.
                if msg.battery_remaining != -1 and now - t.t_battery > 2:
                    t.battery_pct = msg.battery_remaining
                    t.t_battery = now
            elif kind == "STATUSTEXT":
                if msg.severity <= mavlink.MAV_SEVERITY_WARNING:
                    self.log(f"Autopilot: {msg.text}")
        # Outside the telemetry lock: these only touch their own fields.
        # ArduPilot's servo mount (the SITL iris_with_gimbal) reports the
        # angle it drives the servo to, relative to the drone's body, and
        # stabilises by subtracting the drone's own tilt. Adding the drone's
        # pitch back gives the camera's pitch against the horizon, which is
        # what ground estimates need. (Gimbal yaw is held at 0, nose-forward.)
        if kind == "MOUNT_STATUS":
            self._measured_pitch = (msg.pointing_a / 100 + self._vehicle_pitch_deg, now)
        elif kind == "GIMBAL_DEVICE_ATTITUDE_STATUS":
            w, x, y, z = msg.q
            if not any(math.isnan(v) for v in msg.q):
                # Quaternion -> pitch (standard aerospace formula).
                s = max(-1.0, min(1.0, 2 * (w * y - z * x)))
                self._measured_pitch = (math.degrees(math.asin(s)) + self._vehicle_pitch_deg, now)
        elif kind == "PARAM_VALUE":
            self._params[msg.param_id] = (msg.param_value, msg.param_type)
        elif kind in ("MISSION_REQUEST", "MISSION_REQUEST_INT"):
            if msg.mission_type == mavlink.MAV_MISSION_TYPE_FENCE:
                self._send_fence_point(msg.seq)
        elif kind == "MISSION_ACK":
            if msg.mission_type == mavlink.MAV_MISSION_TYPE_FENCE:
                self._fence_answer = msg.type
        elif kind == "COMMAND_ACK" and msg.command in (
                mavlink.MAV_CMD_DO_GIMBAL_MANAGER_PITCHYAW, mavlink.MAV_CMD_DO_MOUNT_CONTROL):
            self._gimbal_ack(msg.command, msg.result)

    def _gimbal_ack(self, command: int, result: int) -> None:
        if result == mavlink.MAV_RESULT_ACCEPTED:
            if not self._gimbal_ok:
                self.log("Gimbal is accepting pitch commands again")
            self._gimbal_ok = True
            return
        if command == mavlink.MAV_CMD_DO_GIMBAL_MANAGER_PITCHYAW \
                and result == mavlink.MAV_RESULT_UNSUPPORTED and not self._gimbal_legacy:
            # Older ArduPilot (before 4.3): use the original mount command.
            self._gimbal_legacy = True
            self.point_gimbal(self._commanded_pitch)
            return
        self._gimbal_ok = False
        if not self._gimbal_warned:
            self._gimbal_warned = True
            self.log(f"WARNING: autopilot refused the gimbal pitch command (result {result}). "
                     "Is a mount configured (MNT1_TYPE)? In SITL, start ArduPilot with "
                     "ardupilot_gazebo's config/gazebo-iris-gimbal.parm. Ground positions "
                     "are skipped until the gimbal reports its angle.")

    def _send(self, fn) -> None:
        with self._send_lock:
            fn()

    def _command(self, cmd, *params) -> None:
        p = list(params) + [0] * (7 - len(params))
        self._send(lambda: self.m.mav.command_long_send(
            self.m.target_system, self.m.target_component, cmd, 0, *p))

    # ---------- the autopilot's own fence, as a backup ----------

    def _param(self, name: str, timeout: float = 10) -> tuple[float, int]:
        """Ask the autopilot for one of its settings."""
        self._params.pop(name, None)
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self._send(lambda: self.m.mav.param_request_read_send(
                self.m.target_system, self.m.target_component, name.encode(), -1))
            for _ in range(10):
                time.sleep(0.1)
                if name in self._params:
                    return self._params[name]
        raise FlightError(f"the autopilot didn't say what {name} is")

    def _set_param(self, name: str, value: float) -> None:
        """Change a setting, and read it back to be sure."""
        for _ in range(3):
            kind = self._param(name)[1]
            self._send(lambda: self.m.mav.param_set_send(
                self.m.target_system, self.m.target_component, name.encode(), value, kind))
            time.sleep(0.2)
            if self._param(name)[0] == value:
                return
        raise FlightError(f"the autopilot wouldn't set {name} to {value:g}")

    def _send_fence_point(self, i: int) -> None:
        if 0 <= i < len(self._fence_points):
            lat, lon = self._fence_points[i]
            self._send(lambda: self.m.mav.mission_item_int_send(
                self.m.target_system, self.m.target_component, i, mavlink.MAV_FRAME_GLOBAL,
                mavlink.MAV_CMD_NAV_FENCE_POLYGON_VERTEX_INCLUSION, 0, 0, len(self._fence_points), 0, 0, 0,
                round(lat * 1e7), round(lon * 1e7), 0, mavlink.MAV_MISSION_TYPE_FENCE))

    def load_fence(self, points: list[tuple[float, float]]) -> None:
        """Give the autopilot the same fence as (lat, lon) corners. If this
        program fails, the autopilot still comes home when it nears the line.
        Replaces any fence already on the drone."""
        if not self.m.mavlink20():
            # Older messages can't say "this is a fence", and would replace
            # the drone's stored mission instead.
            raise FlightError("this link is too old (MAVLink 1) to load a fence")
        for name in ("FENCE_ENABLE", "FENCE_TYPE", "FENCE_ACTION"):
            self._before.setdefault(name, self._param(name)[0])
        self._fence_points, self._fence_answer = list(points), None
        for _ in range(3):
            self._send(lambda: self.m.mav.mission_count_send(
                self.m.target_system, self.m.target_component, len(points), mavlink.MAV_MISSION_TYPE_FENCE))
            end = time.monotonic() + 10
            while self._fence_answer is None and time.monotonic() < end:
                time.sleep(0.05)
            if self._fence_answer is not None:
                break
        if self._fence_answer != mavlink.MAV_MISSION_ACCEPTED:
            raise FlightError(f"the autopilot didn't accept the fence (answer {self._fence_answer})")
        # Use the corners (4). Switch off the circle (2): a big site is wider
        # than its default. Keep a height limit (1) only if one was in use.
        height = int(self._before["FENCE_TYPE"]) & 1 if self._before["FENCE_ENABLE"] else 0
        self._set_param("FENCE_TYPE", 4 | height)
        self._set_param("FENCE_ACTION", 1)          # 1: fly home, or land if it can't
        self._set_param("FENCE_ENABLE", 1)
        self.log(f"Fence loaded into the autopilot as a backup ({len(points)} corners)")

    def put_fence_settings_back(self) -> None:
        """After landing, so the next flight somewhere else isn't refused."""
        if not self._before or self.telemetry().armed:
            return
        for name in ("FENCE_ENABLE", "FENCE_TYPE", "FENCE_ACTION"):
            if name in self._before:
                self._set_param(name, self._before[name])
        self._before = {}

    def wait_position(self, timeout: float = 120) -> Telemetry:
        """Wait until the drone knows where it is and that has settled."""
        end, last = time.monotonic() + timeout, None
        while time.monotonic() < end:
            t = self.telemetry()
            if t.t_position and t.lat and t.lon and time.monotonic() - t.t_position < 2:
                spot = (t.lat, t.lon, t.north, t.east)
                # Still for 3 seconds: within half a metre, said both ways.
                if last and math.dist(spot[2:], last[0][2:]) < 0.5 \
                        and math.dist(spot[:2], last[0][:2]) < 0.5 / 111319:
                    if time.monotonic() - last[1] >= 3:
                        return t
                else:
                    last = (spot, time.monotonic())
            time.sleep(0.2)
        raise FlightError("the drone doesn't have a steady GPS position")

    # ---------- mode, arming, take-off ----------

    def set_mode(self, name: str) -> None:
        mapping = self.m.mode_mapping()
        if name not in mapping:
            raise FlightError(f"autopilot has no {name} mode")
        self._send(lambda: self.m.set_mode(mapping[name]))

    def wait_until(self, check, timeout: float, what: str) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if check(self.telemetry()):
                return
            time.sleep(0.2)
        raise FlightError(f"timed out waiting for {what}")

    def arm(self, timeout: float = 90) -> None:
        """GUIDED lets this program, not a pilot, give the targets. Arming is
        retried because the autopilot refuses until GPS and EKF are ready."""
        end = time.monotonic() + timeout
        while True:
            t = self.telemetry()
            if t.armed:
                break
            if time.monotonic() > end:
                raise FlightError("drone would not arm; check the autopilot messages above")
            # Re-check GUIDED before every attempt: the mode can drop back
            # while the EKF is still settling, and arming in STABILIZE gives
            # a drone that ignores our take-off command.
            if t.mode != "GUIDED":
                self.set_mode("GUIDED")
            else:
                self._command(mavlink.MAV_CMD_COMPONENT_ARM_DISARM, 1)
            time.sleep(2)
        time.sleep(1)  # let a heartbeat with the post-arm mode arrive
        mode = self.telemetry().mode
        if mode != "GUIDED":
            self._command(mavlink.MAV_CMD_COMPONENT_ARM_DISARM, 0)
            raise FlightError(f"armed in {mode} instead of GUIDED; disarmed for safety, try again")
        self.log("Armed in GUIDED")

    def disarm(self) -> None:
        self._command(mavlink.MAV_CMD_COMPONENT_ARM_DISARM, 0)

    def takeoff(self, alt: float) -> bool:
        t = self.telemetry()
        # With a GPS fence, check the spot it's really standing on.
        spot = (t.north, t.east) if self.gate.ways else (0.0, 0.0)
        problems = self.gate.check_target(*spot, alt, investigating=False)
        if problems:
            self.log("REFUSED take-off: " + "; ".join(problems))
            return False
        self._command(mavlink.MAV_CMD_NAV_TAKEOFF, 0, 0, 0, 0, 0, 0, alt)
        return True

    # ---------- movement (always through the gate) ----------

    def goto(self, north: float, east: float, alt: float, *, yaw_deg: float | None = None,
             investigating: bool = False, people=()) -> bool:
        problems = self.gate.check_target(north, east, alt, investigating=investigating, people=people)
        if self.gate.ways:
            t = self.telemetry()
            problems += self.gate.check_path((t.north, t.east), (north, east))
        if problems:
            self.log(f"REFUSED move to ({north:.1f}, {east:.1f}, {alt:.1f} m): " + "; ".join(problems))
            return False
        mask = _IGNORE_VEL_ACC | _IGNORE_YAW_RATE
        if yaw_deg is None:
            mask |= _IGNORE_YAW
        yaw = math.radians(yaw_deg or 0.0)
        # LOCAL_NED: z is down, so altitude goes in negative.
        self._send(lambda: self.m.mav.set_position_target_local_ned_send(
            0, self.m.target_system, self.m.target_component, mavlink.MAV_FRAME_LOCAL_NED,
            mask, north, east, -alt, 0, 0, 0, 0, 0, 0, yaw, 0))
        return True

    def turn(self, degrees: float, rate_dps: float) -> None:
        """Turn on the spot, relative to the current heading, clockwise."""
        self._command(mavlink.MAV_CMD_CONDITION_YAW, degrees, rate_dps, 1, 1)

    def point_gimbal(self, pitch_deg: float) -> None:
        """Tilt the camera: 0 = horizon, -90 = straight down. Yaw stays 0
        (camera faces the drone's nose; the drone turns to aim)."""
        # Clamp to what the camera can usefully do (the mount allows more).
        pitch = max(-90.0, min(0.0, pitch_deg))
        self._commanded_pitch = pitch
        if self._gimbal_legacy:
            self._command(mavlink.MAV_CMD_DO_MOUNT_CONTROL, pitch, 0, 0, 0, 0, 0,
                          mavlink.MAV_MOUNT_MODE_MAVLINK_TARGETING)
        else:
            # Pitch, yaw (body frame: flags 0, no yaw lock), no rates,
            # gimbal device 0 = the primary mount. Also switches the mount to
            # MAVLink targeting, so the RC sticks don't override it.
            nan = float("nan")
            self._command(mavlink.MAV_CMD_DO_GIMBAL_MANAGER_PITCHYAW,
                          pitch, 0, nan, nan, 0, 0, 0)

    def rtl(self) -> None:
        """Return To Launch: the autopilot flies home and lands by itself,
        so it completes even if this program dies right after."""
        self.set_mode("RTL")

    def land(self) -> None:
        self.set_mode("LAND")

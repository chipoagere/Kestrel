"""
Watch-only MAVLink link: listens to a drone, never flies it.

Safety rules, enforced in code rather than by convention:
- Every outgoing message passes through a guard that only lets
  REQUEST_DATA_STREAM out (asking the autopilot to send telemetry on this
  link). Anything else (COMMAND_LONG, SET_MODE, position targets, arming,
  mission uploads) raises WatchOnlyViolation before a byte is written.
- No heartbeats are sent, and the system id is 254, not the ground-station
  id 255 that Kestrel uses. ArduPilot's GCS failsafe watches for heartbeats
  from SYSID_MYGCS (255); if this viewer sent them it could keep that
  failsafe from triggering after Kestrel itself had died.

Telemetry fields reuse kestrel_core.flight.Telemetry so both programs mean
the same thing by "alt" or "battery_pct".
"""
from __future__ import annotations

import copy
import math
import re
import threading
import time
from collections import deque

from pymavlink import mavutil

from kestrel_core.flight import Telemetry

mavlink = mavutil.mavlink

# MAVProxy's extra output from start_sim.sh. Unlike SITL's own ports
# (5760-5763), which accept one client per simulator run, it accepts a
# viewer again every time one reconnects.
DEFAULT_ADDRESS = "tcp:127.0.0.1:5770"
VIEWER_SYSID = 254
ALLOWED_OUTGOING = frozenset({"REQUEST_DATA_STREAM"})
STALE_AFTER_S = 5.0      # nothing from the drone for this long: show the link as stale
LOST_AFTER_S = 10.0      # ...and as lost after this long
FIRST_HEARTBEAT_S = 8.0  # connected but silent this long: reconnect and say why
SLOW_HEARTBEAT_S = 40.0  # ...but wait this long if other data is arriving: a simulator
                         # at 7% speed sends its once-a-second heartbeat every 14 s
KESTREL_PORTS = ("5760", "5761", "5762", "5763")    # the simulator's own, one program each
_ADDRESS_RE = re.compile(r"^(tcp|tcpin|udp|udpin|udpout|udpbcast):[^\s:]+:(\d{1,5})$")
_SERIAL_RE = re.compile(r"^(/dev/[^\s,]+|COM\d+)(,\d+)?$", re.I)


def clean_address(text: str) -> str:
    """What the user typed -> a MAVLink address. "5770" and "127.0.0.1:5770"
    are understood; nothing at all means the usual address."""
    text = text.strip()
    if not text:
        return DEFAULT_ADDRESS
    if text.isdigit():
        text = f"tcp:127.0.0.1:{text}"
    elif re.match(r"^[\w.-]+:\d+$", text) and text.split(":")[0].lower() not in ("tcp", "udp", "tcpin", "udpin", "udpout"):
        text = "tcp:" + text
    m = _ADDRESS_RE.match(text)
    if (m and 0 < int(m.group(2)) < 65536) or _SERIAL_RE.match(text):
        return text
    raise ValueError("Use a port like 5770, or a full address like tcp:127.0.0.1:5770 or udp:0.0.0.0:14550")


def taken_by_kestrel(address: str) -> bool:
    """The simulator's own ports take one program each, and Kestrel flies through one."""
    kind, _, rest = address.partition(":")
    host, _, port = rest.rpartition(":")
    return kind == "tcp" and host in ("127.0.0.1", "localhost") and port in KESTREL_PORTS


class WatchOnlyViolation(RuntimeError):
    pass


class SilentConnection(ConnectionError):
    """The port opened but no drone was heard on it."""


def explain_failure(e: Exception, address: str) -> str:
    """What to do about a failed connection, in words for the screen."""
    if isinstance(e, SilentConnection):
        return ("The port is open but silent. Close any other Kestrel Control window, "
                "or wait if the simulator is still starting.")
    if address == DEFAULT_ADDRESS and isinstance(e, (ConnectionRefusedError, TimeoutError)):
        return "Simulator not running. In Ubuntu: cd ~/kestrel && ./start_sim.sh  (this connects by itself)"
    return f"Can't reach the drone at {address}: {e}"


def guard_mav(mav) -> None:
    """Wrap a pymavlink MAVLink object's send() so only allowed messages leave.
    Every *_send helper in pymavlink goes through send(), so this covers them all."""
    if getattr(mav, "_kestrel_watch_only", False):
        return
    original = mav.send

    def guarded_send(msg, *args, **kwargs):
        kind = msg.get_type()
        if kind not in ALLOWED_OUTGOING:
            raise WatchOnlyViolation(f"blocked outgoing {kind}: Kestrel Control is watch-only")
        return original(msg, *args, **kwargs)

    mav.send = guarded_send
    mav._kestrel_watch_only = True


def link_health(now: float, t_heartbeat: float) -> str:
    """'ok', 'stale' or 'lost' from when the drone was last heard."""
    if t_heartbeat <= 0:
        return "lost"
    age = now - t_heartbeat
    if age < STALE_AFTER_S:
        return "ok"
    return "stale" if age < LOST_AFTER_S else "lost"


def apply_message(t: Telemetry, msg, now: float, target_system: int | None) -> str | None:
    """Update telemetry from one message. Returns autopilot text worth showing."""
    kind = msg.get_type()
    if t.t_heartbeat > 0 and kind != "HEARTBEAT" and msg.get_srcSystem() == target_system:
        t.t_heartbeat = now         # once it's known, anything it sends shows it's alive
    if kind == "HEARTBEAT":
        if (target_system is None or msg.get_srcSystem() == target_system) \
                and msg.type != mavlink.MAV_TYPE_GCS \
                and msg.autopilot != mavlink.MAV_AUTOPILOT_INVALID:
            t.armed = bool(msg.base_mode & mavlink.MAV_MODE_FLAG_SAFETY_ARMED)
            t.mode = mavutil.mode_string_v10(msg)
            t.t_heartbeat = now
    elif kind == "LOCAL_POSITION_NED":
        t.north, t.east = msg.x, msg.y
        t.t_position = now
    elif kind == "GLOBAL_POSITION_INT":
        t.alt = msg.relative_alt / 1000
        t.lat, t.lon = msg.lat / 1e7, msg.lon / 1e7
    elif kind == "ATTITUDE":
        t.heading_deg = math.degrees(msg.yaw) % 360
    elif kind == "SYS_STATUS":
        if msg.battery_remaining != -1:
            t.battery_pct = msg.battery_remaining
            t.t_battery = now
    elif kind == "BATTERY_STATUS":
        if msg.battery_remaining != -1 and now - t.t_battery > 2:
            t.battery_pct = msg.battery_remaining
            t.t_battery = now
    elif kind == "STATUSTEXT":
        if msg.severity <= mavlink.MAV_SEVERITY_WARNING:
            return msg.text
    return None


class WatchLink:
    """Background thread that connects, listens and reconnects. The GUI polls
    telemetry() and status; nothing here touches Qt."""

    def __init__(self, address: str = DEFAULT_ADDRESS, connect=mavutil.mavlink_connection):
        self.address = address
        self._connect = connect
        self._tel = Telemetry()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()   # set to try again now instead of waiting
        self.failures = 0                # connection attempts that came to nothing
        self._thread: threading.Thread | None = None
        self.status = "idle"
        self.problem = ""                # why there is no link and what to do; "" when fine
        self.messages: deque[str] = deque(maxlen=50)
        self.target_system: int | None = None

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="watch-link", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=3)
        self.status = "idle"

    def retry(self) -> None:
        """Connect again now. Returns at once; the thread does the work."""
        self._wake.set()

    def telemetry(self) -> Telemetry:
        with self._lock:
            return copy.copy(self._tel)

    def _run(self) -> None:
        while not self._stop.is_set():
            conn = None
            self._wake.clear()
            try:
                self.status = f"connecting to {self.address}"
                conn = self._connect(self.address, source_system=VIEWER_SYSID,
                                     source_component=mavlink.MAV_COMP_ID_MISSIONPLANNER)
                guard_mav(conn.mav)
                self._listen(conn)
            except WatchOnlyViolation:
                raise  # a bug, not a network problem: never hide it
            except Exception as e:
                self.status = f"no link: {e}"
                self.problem = explain_failure(e, self.address)
                self.failures += 1
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass
            if not self._stop.is_set():
                self._wake.wait(2.0)

    def _listen(self, conn) -> None:
        last_request = 0.0
        opened = time.monotonic()
        heard = False                     # anything at all on this connection
        with self._lock:
            self._tel.t_heartbeat = 0.0   # a fresh connection must earn "connected"
        self.target_system = None
        self._wake.clear()                # asked while connecting: this is the retry
        while not self._stop.is_set():
            if self._wake.is_set():
                return                    # retry() was called: _run reconnects
            now = time.monotonic()
            if self.target_system is not None and now - last_request > 5.0:
                # Re-ask now and then: an autopilot reboot resets stream rates.
                conn.mav.request_data_stream_send(
                    self.target_system, 0, mavlink.MAV_DATA_STREAM_ALL, 4, 1)
                last_request = now
            msg = conn.recv_match(blocking=True, timeout=0.5)
            now = time.monotonic()
            if msg is not None and msg.get_type() != "BAD_DATA":
                heard = True
                if msg.get_type() == "HEARTBEAT" and self.target_system is None \
                        and msg.type != mavlink.MAV_TYPE_GCS \
                        and msg.autopilot != mavlink.MAV_AUTOPILOT_INVALID:
                    self.target_system = msg.get_srcSystem()
                with self._lock:
                    text = apply_message(self._tel, msg, now, self.target_system)
                if text:
                    self.messages.append(text)
            with self._lock:
                health = link_health(now, self._tel.t_heartbeat)
            self.status = {"ok": "connected", "stale": "link stale",
                           "lost": "waiting for heartbeat"}[health]
            if health == "ok":
                self.problem = ""
            if health == "lost" and self._tel.t_heartbeat > 0:
                raise ConnectionError("heartbeat lost")
            if self._tel.t_heartbeat == 0 and now - opened > (SLOW_HEARTBEAT_S if heard else FIRST_HEARTBEAT_S):
                # Typical of SITL's own ports after another program has used
                # them: the connection opens but nothing ever arrives.
                raise SilentConnection("connected but no data; another program may "
                                       "be using the port")

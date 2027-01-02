#!/usr/bin/env python3
"""
Fly one lap of a GPS site in a simulator, and measure whether the drone stayed
inside the fence.

    python sim/fly_site.py "My site"              # one lap, then home
    python sim/fly_site.py "My site" --stop-at 3  # go home after the 3rd corner
    python sim/fly_site.py "My site" --where      # only print a take-off point inside it

It uses ArduPilot's own simple simulator, without Gazebo's pictures, so it is
quick. Kestrel's real flying code runs, with the camera switched off. The
drone starts inside the site. A separate recorder listens to where the
SIMULATOR says the drone truly is, not to what Kestrel believes.

It runs beside a normal simulation without disturbing it: different ports, and
its log goes to a temporary folder.
"""
from __future__ import annotations

import argparse
import math
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kestrel_core import config, gps_maths, gps_site  # noqa: E402

ARDUPILOT = os.path.expanduser("~/ardupilot")
INSTANCE = 5                        # ArduPilot adds 10 to its ports for each instance
KESTREL_PORT, WATCH_PORT = 5762 + 10 * INSTANCE, 5763 + 10 * INSTANCE


def roomiest_spot(site) -> tuple[float, float]:
    """A take-off point well inside the fence: the best of a 40 x 40 grid."""
    frame, fence = in_metres(site)
    n0, n1 = min(p[0] for p in fence), max(p[0] for p in fence)
    e0, e1 = min(p[1] for p in fence), max(p[1] for p in fence)
    spots = [(n0 + (n1 - n0) * i / 40, e0 + (e1 - e0) * j / 40) for i in range(41) for j in range(41)]
    return frame.to_latlon(*max(spots, key=lambda p: gps_maths.room(p, fence)))


def in_metres(site):
    """The exact frame, not the one the drone flies in, so this is a separate check."""
    frame = gps_maths.LocalFrame(site.pins[0].lat, site.pins[0].lon)
    return frame, [frame.to_metres(p.lat, p.lon) for p in site.pins]


class Recorder(threading.Thread):
    """Listens on its own link for the simulator's true position."""

    def __init__(self):
        super().__init__(daemon=True)
        self.track: list[tuple[float, float]] = []      # lat, lon while flying
        self.flying = self.done = False

    def run(self):
        from pymavlink import mavutil
        m = mavutil.mavlink_connection(f"tcp:127.0.0.1:{WATCH_PORT}", source_system=250, retries=60)
        m.wait_heartbeat()
        for msg in (mavutil.mavlink.MAVLINK_MSG_ID_SIMSTATE, mavutil.mavlink.MAVLINK_MSG_ID_EXTENDED_SYS_STATE,
                    mavutil.mavlink.MAVLINK_MSG_ID_GLOBAL_POSITION_INT):
            m.mav.command_long_send(m.target_system, m.target_component,
                                    mavutil.mavlink.MAV_CMD_SET_MESSAGE_INTERVAL, 0, msg, 50_000, 0, 0, 0, 0, 0)
        while not self.done:
            msg = m.recv_match(type=["SIMSTATE", "GLOBAL_POSITION_INT"], blocking=True, timeout=1)
            if msg is None:
                continue
            if msg.get_type() == "GLOBAL_POSITION_INT":
                self.flying = msg.relative_alt > 1000       # more than 1 m up
            elif self.flying:
                self.track.append((msg.lat / 1e7, msg.lng / 1e7))
        m.close()


class NoCamera:
    """Stands in for the camera and AI, which this simulator has no picture for."""
    latest_report = None

    def __init__(self, *_, **__): pass
    def start(self): pass
    def stop(self): pass
    def set_zoom(self, on): pass
    def healthy(self, now): return False


def picture(path, fence, route, track):
    import cv2
    import numpy as np
    pts = fence + track
    n0, e0 = min(p[0] for p in pts), min(p[1] for p in pts)
    scale = 800 / max(max(p[0] for p in pts) - n0, max(p[1] for p in pts) - e0)
    img = np.full((900, 900, 3), 20, np.uint8)
    def px(line):
        return [np.array([[50 + (e - e0) * scale, 850 - (n - n0) * scale] for n, e in line], np.int32)]
    cv2.polylines(img, px(fence), True, (255, 255, 255), 2, cv2.LINE_AA)
    cv2.polylines(img, px(route), True, (110, 110, 110), 1, cv2.LINE_AA)
    cv2.polylines(img, px(track), False, (78, 90, 255), 2, cv2.LINE_AA)
    cv2.circle(img, tuple(int(v) for v in px(track[:1])[0][0]), 7, (80, 220, 120), -1, cv2.LINE_AA)
    for i, (text, colour) in enumerate((("fence", (255, 255, 255)), ("planned route", (150, 150, 150)),
                                        ("where the drone really flew", (78, 90, 255)), ("take-off", (80, 220, 120)))):
        cv2.putText(img, text, ((60, 250, 440, 710)[i], 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, colour, 1, cv2.LINE_AA)
    cv2.imwrite(path, img)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("site", help="a saved site's name, or its file")
    p.add_argument("--where", action="store_true", help="print a take-off point inside the site, and stop")
    p.add_argument("--start", help="take off from LAT,LON instead")
    p.add_argument("--stop-at", type=int, default=0, help="go home after this many corners (default: a whole lap)")
    p.add_argument("--speedup", type=float, default=4, help="how many times faster than real life (default 4)")
    p.add_argument("--picture", help="where to save the map of the flight (default: beside the site file)")
    a = p.parse_args()

    import kestrel
    path = os.path.abspath(kestrel.site_from(a.site))
    try:
        site = gps_site.load(path)
        start = tuple(float(v) for v in a.start.split(",")) if a.start else roomiest_spot(site)
    except (ValueError, IndexError) as e:
        print(f"Can't use that site: {e}", file=sys.stderr)
        return 2
    if a.where:
        print(f"{start[0]:.7f},{start[1]:.7f},0,0")
        return 0

    work = tempfile.mkdtemp(prefix="kestrel_flight_")
    os.chdir(work)                          # Kestrel's log and ArduPilot's memory go here
    with open("fast.parm", "w") as f:
        # Waiting on the ground, armed, it switches off after 10 s. Time runs
        # faster here, so Kestrel's ordinary 3 s pause would be too long.
        # The simulator's own battery lasts about 7 minutes, so scale it to the
        # site's battery time, and for Kestrel's pauses, which don't speed up.
        f.write(f"DISARM_DELAY 120\nBATT_CAPACITY {3300 / 6.8 * site.battery_min * max(1, a.speedup):.0f}\n")
    sitl = subprocess.Popen(
        [f"{ARDUPILOT}/build/sitl/bin/arducopter", "--model", "+", "--speedup", str(a.speedup), f"-I{INSTANCE}",
         "--home", f"{start[0]},{start[1]},0,0", "--defaults", f"{ARDUPILOT}/Tools/autotest/default_params/copter.parm,fast.parm"],
        stdout=open("ardupilot.txt", "w"), stderr=subprocess.STDOUT)
    recorder = Recorder()
    try:
        # ArduPilot waits for someone on its first port before it starts.
        first = subprocess.Popen([sys.executable, "-c", (
            "import socket,time\n"
            "for _ in range(50):\n"
            "    try: s=socket.create_connection(('127.0.0.1',%d)); break\n"
            "    except OSError: time.sleep(.2)\n"
            "while s.recv(4096): pass") % (5760 + 10 * INSTANCE)])
        time.sleep(3)
        recorder.start()

        import kestrel_core.perception as perception
        perception.Perception = NoCamera
        seen, log = {"corners": 0, "stopped": False}, kestrel.Alerts.info

        def info(self, msg):                # watch Kestrel's own messages to know when to stop
            log(self, msg)
            seen["corners"] += msg.startswith("reached waypoint")
            if not seen["stopped"] and (seen["corners"] >= a.stop_at > 0 or msg.startswith("--- lap 2")):
                seen["stopped"] = True
                os.kill(os.getpid(), signal.SIGINT)
        kestrel.Alerts.info = info
        signal.signal(signal.SIGINT, kestrel._stop_signal)

        cfg = config.Config(connection=f"tcp:127.0.0.1:{KESTREL_PORT}", site_file=path)
        code = kestrel.fly(cfg, show_window=False, config_path="sim site flight")
    finally:
        recorder.done = True
        if recorder.is_alive():
            recorder.join(3)
        for proc in (first, sitl):
            proc.terminate()
    if code or not recorder.track:
        print("It didn't fly. ArduPilot's messages are in", os.path.join(work, "ardupilot.txt"))
        return 1

    frame, fence = in_metres(site)
    track = [frame.to_metres(*spot) for spot in recorder.track]
    outside = sum(not gps_maths.geometry.point_in_polygon(q, fence) for q in track)
    closest = min(gps_maths.geometry.distance_to_boundary(q, fence) for q in track)
    image = os.path.abspath(a.picture) if a.picture else os.path.splitext(path)[0] + "_flight.png"
    picture(image, fence, gps_maths.inset(fence, site.gap_m)[0], track)
    print(f"\n{'STAYED INSIDE' if not outside else 'WENT OUTSIDE'}: {len(track)} true positions, {outside} outside the fence.")
    print(f"Corners reached: {seen['corners']}. Closest to the fence: {closest:.1f} m (safety gap {site.gap_m:g} m).")
    print(f"Distance flown: {gps_maths.way_length(track[0], track[1:]):.0f} m. Map: {image}")
    return 1 if outside else 0


if __name__ == "__main__":
    sys.exit(main())
